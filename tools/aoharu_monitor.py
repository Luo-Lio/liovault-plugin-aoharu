"""Aoharu Addressables 清单与 CG 资源可达性监测器。

此工具只读官方 catalog/hash 文档，并可对 catalog 列出的 Adult bundle 发 HEAD。
它不带账号 Cookie/Bearer token，不调用玩家 API，也不下载媒体或 UnityFS bundle。
HEAD 只能证明 URL 可达并记录更新元数据，不能替代 GET/解包/播放验证。

运行: ``python -m tools.aoharu_monitor --output snapshot.json --head-all``
"""
from __future__ import annotations

import argparse
import concurrent.futures
import copy
import datetime as dt
import hashlib
import json
import pathlib
import re
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from typing import Any

from collector.fetch import no_proxy_opener
from core.catalog.addressables import Catalog

DEFAULT_APPV = "appv107"
ASSET_ROOT = "https://asset.ao-kano.com/addressable-assets"
ADULT_PREFIX = "Assets/Hal.Unity/AA/Adult/"
DEFAULT_WORKERS = 4
MAX_WORKERS = 8
TIMEOUT_SECONDS = 30
USER_AGENT = "dmm-story-vault Aoharu read-only catalog monitor"


def _headers(response) -> dict[str, str]:
    """提取可用于版本对比的有限响应头。"""
    source = getattr(response, "headers", {}) or {}
    return {
        key: str(source.get(key, "") or "")
        for key in ("ETag", "Last-Modified", "Content-Length")
    }


def _request(opener, url: str, method: str = "GET") -> tuple[bytes, dict[str, str]]:
    """发起不携带凭据的 catalog/HEAD 请求。"""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/plain, */*"},
        method=method,
    )
    with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
        body = b"" if method == "HEAD" else response.read()
        return body, _headers(response)


def _hash_url(appv: str, section: str) -> str:
    filename = f"catalog_{appv}.hash"
    return f"{ASSET_ROOT}/{appv}/{section}/WebGL/{filename}"


def _catalog_url(appv: str) -> str:
    return f"{ASSET_ROOT}/{appv}/ContentAssets/WebGL/catalog_{appv}.json"


def _category(path: str) -> str:
    """按官方 Adult 内部资源路径给资源分组，不根据内容猜测用途。"""
    relative = path[len(ADULT_PREFIX):]
    first = relative.split("/", 1)[0]
    if first == "NSFW_Anime":
        parts = relative.split("/")
        return "/".join(parts[:2]) if len(parts) > 1 else first
    return first


def inventory_from_catalog(raw_json: bytes, cdn_base: str) -> dict[str, Any]:
    """将 Adult 资源 entry 经 dependencyKey 映射到唯一 bundle。"""
    catalog = Catalog(raw_json, "aoharu-content")
    grouped: dict[str, dict[str, set[str]]] = {}
    category_assets: dict[str, set[str]] = defaultdict(set)
    category_bundles: dict[str, set[str]] = defaultdict(set)
    unresolved: list[dict[str, Any]] = []
    adult_asset_rows = 0

    for entry_id in range(catalog.entry_count):
        row = catalog.entry(entry_id)
        if row[1] != catalog.asset_provider:
            continue
        internal_index = row[0]
        if not 0 <= internal_index < len(catalog.internal_ids):
            continue
        asset_path = catalog.internal_ids[internal_index]
        if not isinstance(asset_path, str) or not asset_path.startswith(ADULT_PREFIX):
            continue
        adult_asset_rows += 1
        category = _category(asset_path)
        bundle = catalog.bundle_of_ordinal(row[2])
        if not bundle or not bundle.endswith(".bundle") or "/" in bundle or "\\" in bundle:
            unresolved.append({"asset": asset_path, "dependency_ordinal": row[2]})
            continue
        record = grouped.setdefault(bundle, {"categories": set(), "assets": set()})
        record["categories"].add(category)
        record["assets"].add(asset_path)
        category_assets[category].add(asset_path)
        category_bundles[category].add(bundle)

    resources = []
    for bundle, record in sorted(grouped.items()):
        resources.append({
            "bundle": bundle,
            "url": f"{cdn_base.rstrip('/')}/{bundle}",
            "categories": sorted(record["categories"]),
            "assets": sorted(record["assets"]),
        })
    counts = {
        category: {
            "assets": len(category_assets[category]),
            "bundles": len(category_bundles[category]),
        }
        for category in sorted(category_assets)
    }
    return {
        "asset_rows": adult_asset_rows,
        "bundle_count": len(resources),
        "mapped_asset_count": sum(len(v) for v in category_assets.values()),
        "unresolved_count": len(unresolved),
        "unresolved_sample": unresolved[:20],
        "by_category": counts,
        "resources": resources,
    }


def _read_hash(opener, appv: str, section: str) -> dict[str, str]:
    url = _hash_url(appv, section)
    body, headers = _request(opener, url)
    try:
        value = body.decode("ascii").strip()
    except UnicodeDecodeError as exc:
        raise ValueError(f"官方 hash 文件不是 ASCII: {url}") from exc
    if not value:
        raise ValueError(f"官方 hash 文件为空: {url}")
    return {"url": url, "value": value, **headers}


def _probe_one(opener, resource: dict[str, Any]) -> dict[str, str | int]:
    """用 HEAD 读取单个 bundle 的可达状态及更新元数据，不读取正文。"""
    try:
        _body, headers = _request(opener, resource["url"], method="HEAD")
        return {"status": 200, **headers}
    except urllib.error.HTTPError as exc:
        return {"status": int(exc.code), "error": f"HTTP {exc.code}"}
    except (OSError, urllib.error.URLError, TimeoutError, ValueError) as exc:
        return {"status": 0, "error": type(exc).__name__}


def probe_resources(resources: list[dict[str, Any]], opener, workers: int = DEFAULT_WORKERS) -> None:
    """为 inventory 中的所有唯一 bundle 并发记录 HEAD 响应。"""
    if not 1 <= workers <= MAX_WORKERS:
        raise ValueError(f"workers 必须在 1..{MAX_WORKERS} 之间")
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results = pool.map(lambda item: _probe_one(opener, item), resources)
        for resource, result in zip(resources, results):
            resource["probe"] = result


def capture_snapshot(appv: str = DEFAULT_APPV, *, opener=None, head_all: bool = False,
                     workers: int = DEFAULT_WORKERS,
                     previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """获取官方版本指纹，版本未变时复用清单，并可选 HEAD 检查 bundle。"""
    if not re.fullmatch(r"appv[0-9]+", appv):
        raise ValueError("appv 格式应为 appv 加数字")
    opener = opener or no_proxy_opener()
    app_hash = _read_hash(opener, appv, "ApplicationAssets")
    content_hash = _read_hash(opener, appv, "ContentAssets")
    catalog_url = _catalog_url(appv)
    old_content = (previous or {}).get("content_catalog", {})
    can_reuse = (
        (previous or {}).get("appv") == appv
        and old_content.get("value") == content_hash["value"]
        and isinstance(old_content.get("resources"), list)
    )

    if can_reuse:
        content = copy.deepcopy(old_content)
        content.update(content_hash)
        for resource in content["resources"]:
            resource.pop("probe", None)
        catalog_fetched = False
    else:
        raw, catalog_headers = _request(opener, catalog_url)
        doc = json.loads(raw.decode("utf-8"))
        cdn_base = catalog_url.rsplit("/", 1)[0]
        inventory = inventory_from_catalog(raw, cdn_base)
        content = {
            **content_hash,
            "catalog_url": catalog_url,
            "catalog_headers": catalog_headers,
            "build_result_hash": str(doc.get("m_BuildResultHash", "")),
            "catalog_sha256": hashlib.sha256(raw).hexdigest(),
            "catalog_bytes": len(raw),
            **inventory,
        }
        catalog_fetched = True

    if head_all:
        probe_resources(content["resources"], opener, workers)
    return {
        "schema": 1,
        "game": "aoharu",
        "captured_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "appv": appv,
        "application_catalog": app_hash,
        "content_catalog": content,
        "catalog_fetched": catalog_fetched,
        "probe_mode": "HEAD-only" if head_all else "not-probed",
    }


def compare_snapshots(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """比较官方 catalog 指纹、bundle 集合与可选 HEAD 元数据。"""
    old_catalog = previous.get("content_catalog", {})
    new_catalog = current.get("content_catalog", {})
    old_resources = {r["bundle"]: r for r in old_catalog.get("resources", [])}
    new_resources = {r["bundle"]: r for r in new_catalog.get("resources", [])}
    common = old_resources.keys() & new_resources.keys()
    changed_headers = []
    for bundle in sorted(common):
        before = old_resources[bundle].get("probe")
        after = new_resources[bundle].get("probe")
        if before and after and any(before.get(k) != after.get(k)
                                    for k in ("ETag", "Content-Length", "Last-Modified", "status")):
            changed_headers.append(bundle)
    return {
        "application_hash_changed": previous.get("application_catalog", {}).get("value")
                                   != current.get("application_catalog", {}).get("value"),
        "content_hash_changed": old_catalog.get("value") != new_catalog.get("value"),
        "catalog_build_hash_changed": old_catalog.get("build_result_hash")
                                      != new_catalog.get("build_result_hash"),
        "added_bundles": sorted(new_resources.keys() - old_resources.keys()),
        "removed_bundles": sorted(old_resources.keys() - new_resources.keys()),
        "changed_bundle_headers": changed_headers,
    }


def _summary(snapshot: dict[str, Any], comparison: dict[str, Any] | None) -> dict[str, Any]:
    content = snapshot["content_catalog"]
    probe_counts: dict[str, int] = {}
    for resource in content["resources"]:
        probe = resource.get("probe")
        if probe:
            status = str(probe["status"])
            probe_counts[status] = probe_counts.get(status, 0) + 1
    return {
        "game": snapshot["game"],
        "captured_at": snapshot["captured_at"],
        "appv": snapshot["appv"],
        "catalog_fetched": snapshot["catalog_fetched"],
        "application_hash": snapshot["application_catalog"]["value"],
        "content_hash": content["value"],
        "content_build_hash": content["build_result_hash"],
        "catalog_etag": content["catalog_headers"].get("ETag", ""),
        "catalog_last_modified": content["catalog_headers"].get("Last-Modified", ""),
        "catalog_bytes": content["catalog_bytes"],
        "adult_asset_rows": content["asset_rows"],
        "unique_bundles": content["bundle_count"],
        "unresolved_assets": content["unresolved_count"],
        "by_category": content["by_category"],
        "head_status_counts": probe_counts,
        "comparison": comparison,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--appv", default=DEFAULT_APPV, help="Addressables 根版本，默认 appv107")
    parser.add_argument("--output", type=pathlib.Path, help="将完整元数据快照写入此 JSON 文件")
    parser.add_argument("--compare", type=pathlib.Path, help="与上次 JSON 快照比较")
    parser.add_argument("--head-all", action="store_true", help="对每个唯一 Adult bundle 发 HEAD，不下载正文")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help=f"HEAD 并发数(1..{MAX_WORKERS})")
    args = parser.parse_args(argv)
    try:
        previous = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None
        snapshot = capture_snapshot(
            args.appv, head_all=args.head_all, workers=args.workers, previous=previous,
        )
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        comparison = compare_snapshots(previous, snapshot) if previous is not None else None
        print(json.dumps(_summary(snapshot, comparison), ensure_ascii=False, indent=2))
        failed = _summary(snapshot, None)["head_status_counts"]
        if args.head_all and any(status != "200" for status in failed):
            return 2
        if snapshot["content_catalog"]["unresolved_count"]:
            return 3
        return 0
    except (OSError, ValueError, urllib.error.URLError) as exc:
        print(f"Aoharu catalog monitor failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
