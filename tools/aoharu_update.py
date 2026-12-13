# -*- coding: utf-8 -*-
"""Aoharu 增量更新:探测最新 ``appv``,复用未变资源,只取回新增或换包条目。

链路:读取已安装代际 → 探测官方最新 ``appv`` → 拉两份 catalog → 对比资源键与
bundle 名 → 新缓存硬链接未变文件 → 下载增量 → 重建派生并发布新代际。

边界:

- 旧缓存默认保留;只有显式 ``--prune-old`` 才删除同目录下的旧 ``library-appv*``。
- 任一取回或导出失败都停止,不发布半成品;新缓存留在原处供下次续跑。
- 未变判定按 bundle 名:bundle 名带内容哈希,同名即视为同一份字节。
- 角色前缀与 ``h_episode.csv`` 的角色键必须已在模块映射里;未知就报错,不静默
  把原始键当角色名发布。

运行::

    python -m collector.cli update --game aoharu --library data/library-root
    python -m collector.cli update --game aoharu --check
    python -m collector.cli update --game aoharu --prune-old
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import json
import os
import re
import shutil
import sys
import time
import urllib.error
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from collector.fetch import no_proxy_opener
from core.paths import (
    default_catalog_cache_root,
    default_update_manifest_path,
)
from core.fsutil import atomic_write_json
from core.catalog.addressables import Catalog
from core.library import manifest as library_manifest
from core.library.layout import active_game_root, active_index_path
from core.library.locks import CollectionInProgressError
from games.aoharu import module as aoharu_module
from games.aoharu import update as aoharu_update
from tools import aoharu_build_library as builder
from tools import aoharu_fetch_cg as fetch

#: 游戏 id。
GAME = aoharu_module.GAME
#: 缓存目录里的取回目录前缀与文件名正则。
SOURCE_PREFIX = "library-"
SOURCE_RE = re.compile(r"library-appv([0-9]+)\Z")
#: Aoharu 的网络并发默认值。
DEFAULT_WORKERS = 6


@dataclass(frozen=True)
class Installed:
    """当前已安装的 Aoharu 代际。

    Attributes:
        generation: 代际 id,如 ``g0004``。
        appv: 该代际的资源版本,如 ``appv111``。
        game_root: 游戏目录(活树根)。
        index: 代际索引文档。
    """

    generation: str
    appv: str
    game_root: Path
    index: Mapping[str, Any]


def load_installed(library_root: Path) -> Installed:
    """读取当前激活的 Aoharu 代际。

    Args:
        library_root: 库根目录。

    Returns:
        Installed: 已激活代际的信息。

    Raises:
        UpdateError: 库清单里没有 Aoharu 代际,或索引缺少合法 ``appv``。

    复杂度:
        时间 O(索引大小),空间 O(索引条目数)。
    """
    document = library_manifest.read_manifest(library_root)
    row = next((item for item in (document.games if document else []) if item.id == GAME), None)
    if row is None or not row.generation:
        raise aoharu_update.UpdateError(
            "库中没有已激活的 aoharu 代际;先完成一次取回与建库"
        )
    index_path = active_index_path(library_root, GAME, manifest=document)
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise aoharu_update.UpdateError(f"无法读取当前索引 {index_path}: {exc}") from exc
    if not isinstance(index, dict):
        raise aoharu_update.UpdateError(f"当前索引不是对象: {index_path}")
    source = index.get("source")
    appv = source.get("asset_version") if isinstance(source, dict) else None
    if not isinstance(appv, str):
        raise aoharu_update.UpdateError(f"当前索引缺少 source.asset_version: {index_path}")
    aoharu_update.parse_appv(appv)
    return Installed(
        generation=str(row.generation),
        appv=appv,
        game_root=active_game_root(library_root, GAME, manifest=document),
        index=index,
    )


def _appv_exists(opener, appv: str, timeout: float | None = None) -> bool:
    """判断官方是否已发布某个 ``appv``。

    ``catalog_<appv>.hash`` 是版本指纹:200 表示存在,403/404 表示尚未发布。
    其它 HTTP 错误与网络错误向上抛,由调用方按「无法判定」处理。

    Args:
        opener: 直连 opener。
        appv: 版本目录名。

    Returns:
        bool: 指纹可读时为 ``True``。

    Raises:
        urllib.error.HTTPError: 非 403/404 的 HTTP 错误。
        urllib.error.URLError: 网络不可达。

    复杂度:
        时间 O(单次 HTTP 请求)。
    """
    try:
        if timeout is None:
            fetch.read_hash(opener, appv, "ContentAssets")
        else:
            fetch.read_hash(opener, appv, "ContentAssets", timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404):
            return False
        raise
    return True


def latest_appv(current: str, opener, timeout: float | None = None) -> str:
    """从当前版本向上探测官方最新 ``appv``。

    Args:
        current: 当前已安装的版本。
        opener: 直连 opener。

    Returns:
        str: 最新存在的版本;没有更新时等于 ``current``。

    Raises:
        UpdateError: 当前版本不合法。
        urllib.error.URLError: 网络不可达。

    复杂度:
        时间 O(探测次数 × 单次请求)。
    """
    def exists(appv: str) -> bool:
        if timeout is None:
            return _appv_exists(opener, appv)
        return _appv_exists(opener, appv, timeout=timeout)

    return aoharu_update.probe_latest(current, exists)


def _sidecar_records(root: Path) -> list[dict[str, Any]]:
    """读取取回目录下的全部 sidecar;损坏或缺少 ``asset`` 的记录跳过。

    Args:
        root: 取回目录。

    Returns:
        list[dict]: sidecar 记录。

    复杂度:
        时间 O(sidecar 数),空间 O(sidecar 数)。
    """
    records: list[dict[str, Any]] = []
    meta = root / builder.SIDE_CAR_DIR
    if not meta.is_dir():
        return records
    for path in sorted(meta.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and isinstance(record.get("asset"), str) and record["asset"]:
            records.append(record)
    return records


def _size_matches(path: Path, expected: Any) -> bool:
    """判断文件是否存在且大小与记录一致。"""
    try:
        size = path.stat().st_size
    except OSError:
        return False
    return not isinstance(expected, int) or expected == size


def _record_from_entry(
    asset: str,
    entry: Mapping[str, Any],
    item: Mapping[str, Any] | None,
    game_root: Path,
) -> dict[str, Any] | None:
    """把旧索引条目还原成可复用的 sidecar 形状。

    旧取回目录被删时,库内文件仍在;索引里的 ``files[0]`` 与
    ``source_bundles[0]`` 足以判断能否硬链接复用。宽高与时长没有记录,
    留 ``None``;建库不需要这些字段。

    Args:
        asset: 资源键。
        entry: 旧索引条目。
        item: 新计划条目;``None`` 表示这是已移除资源,只用于统计。
        game_root: 旧代际的游戏目录。

    Returns:
        dict | None: 合成记录;索引条目缺少文件或 bundle 时返回 ``None``。

    复杂度:
        时间 O(1),空间 O(1)。
    """
    files = entry.get("files")
    bundles = entry.get("source_bundles")
    file = files[0] if isinstance(files, list) and files and isinstance(files[0], dict) else None
    bundle = (bundles[0] if isinstance(bundles, list) and bundles
              and isinstance(bundles[0], dict) else None)
    if file is None:
        return None
    relative = file.get("path")
    path = game_root / str(relative) if isinstance(relative, str) and relative else None
    available = bool(path is not None and path.is_file()
                     and _size_matches(path, file.get("bytes")))
    record: dict[str, Any] = {
        "asset": asset,
        "dest": str(item["dest"]) if item is not None else "",
        "id": item.get("id") if item is not None else None,
        "spec": item.get("spec") if item is not None else None,
        "kind": item.get("kind") if item is not None else entry.get("kind"),
        "source": item.get("source") if item is not None else None,
        "scene_id": item.get("scene_id") if item is not None else None,
        "segment": item.get("segment") if item is not None else None,
        "bundle": bundle.get("name") if bundle is not None else None,
        "bundle_sha256": bundle.get("sha256") if bundle is not None else None,
        "bytes": file.get("bytes"),
        "sha256": file.get("sha256"),
        "width": None,
        "height": None,
        "bundle_bytes": None,
        "_available": available,
        "_source": str(path) if available else "",
    }
    return record


def _previous_records(
    items: Iterable[Mapping[str, Any]],
    *,
    old_source: Path | None,
    game_root: Path,
    entries: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """汇总旧取回目录与旧索引,给每个旧资源一条可复用记录。

    优先用 sidecar(它带宽高与时长);文件缺失时退回旧索引里的库内文件;
    两边都没有的旧资源仍保留一条记录,用于统计「已移除」。

    Args:
        items: 新计划条目。
        old_source: 旧取回目录;``None`` 表示旧缓存已删。
        game_root: 旧代际的游戏目录。
        entries: 旧索引条目。

    Returns:
        list[dict]: 旧记录。

    复杂度:
        时间 O(旧条目数 + 新条目数),空间 O(旧条目数)。
    """
    by_asset = {str(item["asset"]): item for item in items}
    entry_by_key = {
        str(entry["key"]): entry
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("key"), str)
    }
    result: dict[str, dict[str, Any]] = {}
    if old_source is not None:
        for record in _sidecar_records(old_source):
            asset = str(record["asset"])
            path = old_source / str(record.get("dest") or "")
            available = path.is_file() and _size_matches(path, record.get("bytes"))
            result[asset] = {
                **record,
                "_available": available,
                "_source": str(path) if available else "",
            }
    for asset, item in by_asset.items():
        existing = result.get(asset)
        if existing is not None and existing.get("_available"):
            continue
        entry = entry_by_key.get(asset)
        if entry is None:
            continue
        synthesized = _record_from_entry(asset, entry, item, game_root)
        if synthesized is not None:
            result[asset] = synthesized
    for asset, entry in entry_by_key.items():
        if asset in result:
            continue
        synthesized = _record_from_entry(asset, entry, None, game_root)
        if synthesized is not None:
            result[asset] = synthesized
    return list(result.values())


def prepare_source(
    target_dir: Path,
    items: Iterable[Mapping[str, Any]],
    *,
    remove_all: bool = False,
) -> dict[str, int]:
    """清理新缓存目录里不属于本次计划的 sidecar 与孤儿文件。

    只动目标 ``library-appv*`` 目录,不碰旧缓存。上一次中断留下的同计划
    sidecar 保留,交给 :func:`fetch_item` 按 bundle 名续跑。

    Args:
        target_dir: 新取回目录。
        items: 本次计划条目。
        remove_all: 为真时清掉全部 sidecar(``--download all``)。

    Returns:
        dict[str, int]: ``sidecars`` 与 ``files`` 的删除数量。

    复杂度:
        时间 O(目录内文件数),空间 O(计划条目数)。
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    planned = {str(item["asset"]): item for item in items}
    planned_dests = {str(item["dest"]) for item in items}
    meta = target_dir / builder.SIDE_CAR_DIR
    removed_sidecars = 0
    if meta.is_dir():
        for path in sorted(meta.glob("*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                record = None
            asset = record.get("asset") if isinstance(record, dict) else None
            item = planned.get(str(asset)) if isinstance(asset, str) else None
            stale = (
                remove_all
                or item is None
                or record.get("dest") != item["dest"]
                or record.get("bundle") != item["bundle"]
            )
            if stale:
                path.unlink(missing_ok=True)
                removed_sidecars += 1

    referenced: set[str] = set()
    if meta.is_dir():
        for path in meta.glob("*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(record, dict) and isinstance(record.get("dest"), str):
                referenced.add(record["dest"])

    removed_files = 0
    for path in target_dir.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(target_dir).as_posix()
        if (relative in {"manifest.json", "gallery-data.js"}
                or relative.startswith(builder.SIDE_CAR_DIR + "/")
                or relative.startswith(".cache/")):
            continue
        if relative in referenced or relative in planned_dests:
            continue
        path.unlink()
        removed_files += 1
    return {"sidecars": removed_sidecars, "files": removed_files}


def reuse_item(
    item: Mapping[str, Any],
    record: Mapping[str, Any],
    target_dir: Path,
) -> bool:
    """把旧文件硬链接到新缓存,并写回 sidecar。

    Args:
        item: 新计划条目。
        record: :func:`_previous_records` 产出的可复用记录。
        target_dir: 新取回目录。

    Returns:
        bool: 使用硬链接为 ``True``,跨卷回退复制为 ``False``。

    Raises:
        OSError: 源文件不可读或目标不可写。
        UpdateError: 记录缺少可复用源路径。

    复杂度:
        时间 O(1)(硬链接)或 O(文件字节数)(复制)。
    """
    source = record.get("_source")
    if not isinstance(source, str) or not source:
        raise aoharu_update.UpdateError(f"复用记录缺少源文件: {item['asset']}")
    source_path = Path(source)
    dest = target_dir / str(item["dest"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    linked = False
    if source_path.resolve() != dest.resolve():
        tmp = dest.with_name(dest.name + ".link")
        tmp.unlink(missing_ok=True)
        try:
            os.link(source_path, tmp)
            os.replace(tmp, dest)
            linked = True
        except OSError:
            tmp.unlink(missing_ok=True)
            shutil.copyfile(source_path, dest)
    sidecar = {key: value for key, value in record.items() if not key.startswith("_")}
    for field in ("asset", "id", "dest", "kind", "spec", "source", "scene_id",
                  "segment", "bundle"):
        if field in item:
            sidecar[field] = item[field]
    fetch.write_sidecar(target_dir, str(item["asset"]), sidecar)
    return linked


def _fetch_one(
    item: Mapping[str, Any],
    target_dir: Path,
    opener,
    force: bool,
) -> dict[str, Any]:
    """取回单个条目;参数由 :func:`download_items` 统一准备。"""
    return fetch.fetch_item(
        dict(item), target_dir, target_dir / ".cache", str(item["cdn"]), opener,
        force=force,
    )


def download_items(
    items: list[Mapping[str, Any]],
    target_dir: Path,
    opener,
    *,
    workers: int,
    force: bool,
    on_progress: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """并发取回计划内条目,单条失败只记录不中断整批。

    Args:
        items: 需要下载的条目。
        target_dir: 新取回目录。
        opener: 直连 opener。
        workers: 并发数。
        force: 为真时忽略 sidecar,重新解包。
        on_progress: 可选进度回调 ``(done, total)``;每完成一条调用一次。
        should_cancel: 可选取消谓词;命中后抛 :class:`Cancelled`。

    Returns:
        tuple: ``(成功记录, 失败列表)``。

    Raises:
        Cancelled: 取消谓词命中。

    复杂度:
        时间 O(总下载字节数 / 并发),空间 O(单条导出大小)。
    """
    from collector.pipeline import Cancelled

    records: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    if not items:
        return records, failures
    done = 0
    started = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {}
        for item in items:
            if should_cancel is not None and should_cancel():
                raise Cancelled()
            futures[pool.submit(_fetch_one, item, target_dir, opener, force)] = item
        for future in concurrent.futures.as_completed(futures):
            if should_cancel is not None and should_cancel():
                raise Cancelled()
            item = futures[future]
            done += 1
            try:
                records.append(future.result())
            except Exception as exc:  # 单条失败不终止整批;汇总后统一报告
                failures.append({
                    "asset": item["asset"],
                    "error": f"{type(exc).__name__}: {exc}",
                })
            if on_progress is not None:
                on_progress(done, len(items))
            if done % 50 == 0 or done == len(items):
                print(f"progress {done}/{len(items)} failures={len(failures)} "
                      f"elapsed={time.time() - started:.0f}s", flush=True)
    return records, failures


def validate_text(target_dir: Path, items: Iterable[Mapping[str, Any]]) -> list[str]:
    """校验 ``h_episode.csv`` 的角色键,并返回没有显示名的键。

    官方新增角色会先出现在 ``h_episode.csv`` 与 ``fixed_talk.csv``。固定台词
    表能给出显示名时不算未知;两边都没有的键只记录,不再拒绝整次更新。

    Args:
        target_dir: 新取回目录。
        items: 本次计划条目。

    Returns:
        list[str]: 没有显示名的角色键;空列表表示全部可解析。

    Raises:
        UpdateError: 没有 ``h_episode.csv`` 或文件未取回。

    复杂度:
        时间 O(CSV 字节数),空间 O(有效行数)。
    """
    master = next(
        (
            item for item in items
            if item.get("spec") == "text-master"
            and str(item.get("dest", "")).endswith("h_episode.csv")
        ),
        None,
    )
    if master is None:
        raise aoharu_update.UpdateError("catalog 里没有 h_episode.csv;无法生成场景设定")
    path = target_dir / str(master["dest"])
    if not path.is_file():
        raise aoharu_update.UpdateError(f"h_episode.csv 未取回: {path}")
    names: dict[str, str] = {}
    talk = next(
        (
            item for item in items
            if item.get("spec") == "text-master"
            and str(item.get("dest", "")).endswith("fixed_talk.csv")
        ),
        None,
    )
    if talk is not None:
        talk_path = target_dir / str(talk["dest"])
        if talk_path.is_file():
            names = aoharu_update.parse_text.parse_character_names(
                talk_path.read_text(encoding="utf-8-sig")
            )
    return aoharu_update.validate_text_characters(
        path.read_text(encoding="utf-8-sig"), names=names
    )


def prune_old_caches(cache_root: Path, keep: Path) -> list[dict[str, Any]]:
    """删除同目录下除 ``keep`` 以外的 ``library-appv*`` 缓存。

    链接目录一律跳过,避免顺着 junction 删到库外;返回实际删除的目录与体积。

    Args:
        cache_root: 缓存根。
        keep: 本次新建的取回目录。

    Returns:
        list[dict]: 已删除目录的 ``path / files / bytes``。

    复杂度:
        时间 O(旧缓存文件数),空间 O(旧缓存目录数)。
    """
    removed: list[dict[str, Any]] = []
    if not cache_root.is_dir():
        return removed
    for path in sorted(cache_root.iterdir()):
        if path == keep or not path.is_dir() or SOURCE_RE.fullmatch(path.name) is None:
            continue
        if path.is_symlink() or os.path.isjunction(path):
            print(f"跳过链接目录,未删除: {path}", file=sys.stderr)
            continue
        files = [entry for entry in path.rglob("*") if entry.is_file()]
        removed.append({
            "path": str(path),
            "files": len(files),
            "bytes": sum(entry.stat().st_size for entry in files),
        })
        shutil.rmtree(path)
    return removed


def _check(installed: Installed, *, appv: str | None, opener) -> int:
    """执行 ``--check``:只比较版本,不下载 catalog。

    Returns:
        int: 0=最新,1=有更新,2=无法判定。
    """
    try:
        target = (aoharu_update.format_appv(aoharu_update.parse_appv(appv))
                  if appv else latest_appv(installed.appv, opener))
        if aoharu_update.parse_appv(target) < aoharu_update.parse_appv(installed.appv):
            print(f"指定的 {target} 低于当前 {installed.appv}", file=sys.stderr)
            return 2
    except (aoharu_update.UpdateError, urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"无法判定 Aoharu 最新版本: {exc}", file=sys.stderr)
        return 2
    if target == installed.appv:
        print(f"Aoharu 已是最新: {installed.appv}({installed.generation})")
        return 0
    print(f"Aoharu 有更新: {installed.appv} → {target}")
    return 1


def run_update(
    *,
    library_root: Path,
    cache_root: Path | None = None,
    appv: str | None = None,
    reuse_from: Path | None = None,
    download: str = "changed",
    workers: int = DEFAULT_WORKERS,
    check: bool = False,
    prune_old: bool = False,
    out: Path | None = None,
    opener=None,
) -> int:
    """执行 Aoharu 更新。

    Args:
        library_root: 库根目录。
        cache_root: catalog 缓存与取回目录的根;缺省为 ``data/cache/aoharu``。
        appv: 目标版本;缺省自动探测最新。
        reuse_from: 旧取回目录;缺省用 ``library-<当前 appv>``,再退回旧索引。
        download: ``none`` 只对比,``changed`` 复用未变项,``all`` 全部重下。
        workers: 下载并发数。
        check: 只比较版本,不下载 catalog、不建库。
        prune_old: 建库成功后删除其它 ``library-appv*`` 缓存。
        out: 更新报告路径;缺省为 ``data/reports/aoharu/update-manifest.json``。
        opener: 直连 opener;测试注入用。

    Returns:
        int: 0=成功或无更新,1=有变更未应用/取回或建库失败,2=无法判定。

    Raises:
        UpdateError: 参数或库状态不满足更新前提。

    复杂度:
        时间 O(新增或换包资源的下载字节数 + 条目数),空间 O(单条导出大小)。
    """
    library = Path(library_root)
    cache_dir = Path(cache_root) if cache_root is not None else default_catalog_cache_root(GAME)
    installed = load_installed(library)
    client = opener or no_proxy_opener()

    if check:
        return _check(installed, appv=appv, opener=client)

    if appv:
        target = aoharu_update.format_appv(aoharu_update.parse_appv(appv))
    else:
        try:
            target = latest_appv(installed.appv, client)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"无法判定 Aoharu 最新版本: {exc}", file=sys.stderr)
            return 2
    current_number = aoharu_update.parse_appv(installed.appv)
    target_number = aoharu_update.parse_appv(target)
    if target_number < current_number:
        raise aoharu_update.UpdateError(
            f"不能把 Aoharu 从 {installed.appv} 回退到 {target}"
        )
    if target == installed.appv:
        print(f"Aoharu 已是最新: {installed.appv}({installed.generation})")
        return 0
    if download not in {"none", "changed", "all"}:
        raise ValueError("Aoharu 的 download 只支持 none / changed / all")
    if not 1 <= workers <= 12:
        raise ValueError("workers 必须在 1..12 之间")

    old_source: Path | None = None
    if reuse_from is not None:
        old_source = Path(reuse_from)
        if not old_source.is_dir():
            raise aoharu_update.UpdateError(f"--reuse-from 不是目录: {old_source}")
    else:
        candidate = cache_dir / f"{SOURCE_PREFIX}{installed.appv}"
        if candidate.is_dir():
            old_source = candidate

    try:
        raw_content, content_hashes = fetch.load_catalog(target, cache_dir, client)
        raw_app, app_hashes = fetch.load_application_catalog(target, cache_dir, client)
        content_keys = Catalog(raw_content, f"{GAME}-content").key_to_bundle()
        app_keys = Catalog(raw_app, f"{GAME}-application").key_to_bundle()
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError,
            ValueError) as exc:
        print(f"无法读取 {target} 的 catalog: {exc}", file=sys.stderr)
        return 2

    specs = fetch.family_specs(fetch.FAMILY_KEYS)
    content_specs = [spec for spec in specs if spec.source == "content"]
    app_specs = [spec for spec in specs if spec.source == "application"]
    items = (fetch.plan_items(content_keys, content_specs)
             + fetch.plan_items(app_keys, app_specs))
    for item in items:
        item["cdn"] = fetch.cdn_base(target, str(item["source"]))

    previous = _previous_records(
        items,
        old_source=old_source,
        game_root=installed.game_root,
        entries=installed.index.get("entries") or [],
    )
    published = {
        str(entry["key"])
        for entry in installed.index.get("entries") or []
        if isinstance(entry, dict) and isinstance(entry.get("key"), str)
    }
    plan = aoharu_update.plan_update(
        items, previous,
        available=lambda record: bool(record.get("_available")),
        published=published,
    )
    if download == "all":
        plan = aoharu_update.UpdatePlan(
            (),
            tuple(aoharu_update.Decision(item, "download", "forced") for item in items),
            plan.removed,
        )
    stats = plan.stats

    if download == "none":
        print(json.dumps({
            "from": installed.appv,
            "to": target,
            "plan": stats,
            "reuse_from": str(old_source) if old_source else None,
            "removed": list(plan.removed[:50]),
        }, ensure_ascii=False, indent=2))
        print("只对比,未下载也未建库。")
        return 1 if plan.download or plan.removed else 0

    target_dir = cache_dir / f"{SOURCE_PREFIX}{target}"
    if target_dir.is_dir():
        manifest_path = target_dir / builder.SOURCE_MANIFEST
        if manifest_path.is_file():
            try:
                existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                existing = None
            if isinstance(existing, dict) and existing.get("appv") not in (None, target):
                raise aoharu_update.UpdateError(
                    f"缓存目录 {target_dir} 属于 {existing.get('appv')},不是 {target}"
                )

    removed = prepare_source(target_dir, items, remove_all=download == "all")
    linked = copied = 0
    for decision in plan.reuse:
        assert decision.previous is not None
        if reuse_item(decision.item, decision.previous, target_dir):
            linked += 1
        else:
            copied += 1

    force = download == "all"
    fetched, failures = download_items(
        [decision.item for decision in plan.download],
        target_dir,
        client,
        workers=workers,
        force=force,
    )
    if failures:
        print(
            f"取回失败 {len(failures)} 条,未发布新代际;"
            f"新缓存保留在 {target_dir},可重跑续传。",
            file=sys.stderr,
        )
        for failure in failures[:20]:
            print(f"  {failure['asset']}: {failure['error']}", file=sys.stderr)
        return 1

    try:
        records = builder.load_records(target_dir)
        expected = {str(item["asset"]) for item in items}
        actual = {str(record["asset"]) for record in records}
        if expected != actual:
            missing = sorted(expected - actual)[:10]
            extra = sorted(actual - expected)[:10]
            raise aoharu_update.UpdateError(
                f"新缓存条目与计划不一致;缺 {missing},多 {extra}"
            )
        unknown = validate_text(target_dir, items)
        if unknown:
            print(
                f"{len(unknown)} 个新角色没有显示名,先按原始键展示: "
                + ", ".join(unknown[:5]),
                file=sys.stderr,
            )
        fetch.finalize_output(
            target_dir,
            appv=target,
            content_catalog=raw_content,
            content_hashes=content_hashes,
            application_catalog=raw_app,
            application_hashes=app_hashes,
            records=fetched,
            failures=[],
        )
        summary = builder.build_library(target_dir, library)
    except (aoharu_update.UpdateError, builder.BuildError, CollectionInProgressError,
            FileExistsError, OSError, ValueError) as exc:
        print(f"建库失败,未发布新代际: {exc}", file=sys.stderr)
        return 1

    pruned: list[dict[str, Any]] = []
    if prune_old:
        pruned = prune_old_caches(cache_dir, target_dir)

    out_path = Path(out) if out is not None else default_update_manifest_path(GAME)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": 1,
        "game": GAME,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "from": installed.appv,
        "to": target,
        "generation": summary.get("generation"),
        "plan": stats,
        "cleanup": removed,
        "reuse": {"linked": linked, "copied": copied},
        "downloaded": len(fetched),
        "removed": list(plan.removed),
        "build": summary,
        "pruned": pruned,
        "reuse_from": str(old_source) if old_source else None,
    }
    atomic_write_json(out_path, report)
    print(json.dumps({
        "appv": target,
        "from": installed.appv,
        "generation": summary.get("generation"),
        "plan": stats,
        "reuse_linked": linked,
        "reuse_copied": copied,
        "downloaded": len(fetched),
        "pruned": len(pruned),
        "report": str(out_path),
    }, ensure_ascii=False, indent=2))
    return 0
