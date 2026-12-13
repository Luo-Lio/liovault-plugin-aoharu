"""Aoharu 公开 catalog 批量取回 CG / 场景 / 卡片。

链路:catalog -> 资源键 -> bundle -> UnityFS -> PNG / MP4 -> manifest.json。
只读公开 CDN,不带 Cookie、Authorization 或玩家 API 凭据,也不修改游戏客户端。

运行::

    python -m tools.aoharu_fetch_cg --appv appv111 \
        --out data/cache/aoharu/library-appv111 --workers 6

输出目录结构见 :data:`SPECS`;每项完成后写 ``.meta/<hash>.json``,
再次运行会按 sidecar 续跑,不会重复下载。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import hashlib
import io
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Iterable

import UnityPy

from collector.fetch import check_bundle, no_proxy_opener
from core.catalog.addressables import Catalog
from games.aoharu.classify import is_character_thumb_key
from games.aoharu.parse import CHARACTER_NAMES, CHARACTER_ORDER, VOICE_CHARACTER_PREFIX

ASSET_ROOT = "https://asset.ao-kano.com/addressable-assets"
DEFAULT_APPV = "appv111"
USER_AGENT = "dmm-story-vault aoharu batch fetch"
TIMEOUT_SECONDS = 120
BACKOFF_BASE = 1.0
BAD_SUFFIX = ".bad"
AA_NORMAL = "Assets/Hal.Unity/AA/Normal/"
AA_ADULT = "Assets/Hal.Unity/AA/Adult/"


@dataclass(frozen=True)
class Spec:
    """一个资源族的取回规则。

    Attributes:
        key: 命令行与 manifest 使用的族名。
        prefix: catalog 内部资源路径前缀。
        kind: ``"image"`` 导出 PNG,``"video"`` 导出 MP4,
            ``"audio"`` 导出 M4A,``"text"`` 导出 CSV。
        dest: 相对输出根的目标目录。
        source: ``"content"`` 使用 ContentAssets catalog,
            ``"application"`` 使用 ApplicationAssets catalog。
    """

    key: str
    prefix: str
    kind: str
    dest: str
    source: str = "content"


#: 顺序决定页面的默认分组顺序。
SPECS: tuple[Spec, ...] = (
    Spec("photo-full", AA_NORMAL + "Photo/FullScreen/", "image", "photo/full"),
    Spec("photo-thumb", AA_NORMAL + "Photo/Thumbnail/", "image", "photo/thumb"),
    Spec("card-full", AA_NORMAL + "Card/FullScreen/", "image", "card/full"),
    Spec("card-thumb", AA_NORMAL + "Card/Thumbnail/", "image", "card/thumb"),
    Spec("adult-thumb", AA_ADULT + "NSFW_Anime/Thumbnail/", "image", "adult/thumb"),
    Spec("adult-icon", AA_ADULT + "NSFW_Anime/Icon/", "image", "adult/icon"),
    Spec("scene", AA_ADULT + "SceneAnimationBytes/", "video", "scene"),
    Spec("voice-normal", AA_NORMAL + "Sound/Remote/Voice/", "audio", "voice/normal"),
    Spec("voice-adult", AA_ADULT + "Sound/Remote/Voice/", "audio", "voice/adult"),
)

#: ApplicationAssets 中的静态文本。文本包很小,一次取回便于页面离线使用。
APP_SPECS: tuple[Spec, ...] = (
    Spec("text-master", "Assets/Hal.Unity/AA/Prompt/master/", "text", "text/master", "application"),
    Spec("text-gametext-ja", "Assets/Goat.Unity/AA/GameText/JA/GameText.csv", "text",
         "text/gametext", "application"),
)
FAMILY_KEYS = ("photo", "card", "adult", "scene", "voice", "text")


def family_specs(families: Iterable[str]) -> list[Spec]:
    """把 ``photo,card`` 这样的族名展开成具体资源规则。"""
    chosen: list[Spec] = []
    all_specs = SPECS + APP_SPECS
    for family in families:
        prefix = family + "-"
        matches = [spec for spec in all_specs if spec.key == family or spec.key.startswith(prefix)]
        if not matches:
            raise ValueError(f"未知资源族: {family}")
        chosen.extend(spec for spec in matches if spec not in chosen)
    return chosen


#: 兼容既有调用;新代码用 :func:`family_specs`。
_family_specs = family_specs


def _hash_url(appv: str, section: str) -> str:
    """返回某个 section 的 catalog 指纹 URL。"""
    return f"{ASSET_ROOT}/{appv}/{section}/WebGL/catalog_{appv}.hash"


def _catalog_url(appv: str) -> str:
    """返回 catalog JSON 的公开 URL。"""
    return f"{ASSET_ROOT}/{appv}/ContentAssets/WebGL/catalog_{appv}.json"


def _cdn_base(appv: str) -> str:
    """返回 ContentAssets bundle 目录,末尾带斜杠以便直接拼 bundle 名。"""
    return f"{ASSET_ROOT}/{appv}/ContentAssets/WebGL/"


def _app_catalog_url(appv: str) -> str:
    """返回 ApplicationAssets catalog JSON 的公开 URL。"""
    return f"{ASSET_ROOT}/{appv}/ApplicationAssets/WebGL/catalog_{appv}.json"


def _app_cdn_base(appv: str) -> str:
    """返回 ApplicationAssets bundle 目录(静态文本包在这里)。"""
    return f"{ASSET_ROOT}/{appv}/ApplicationAssets/WebGL/"


def cdn_base(appv: str, source: str = "content") -> str:
    """返回指定 catalog 的 bundle 目录。

    Args:
        appv: 资源版本目录。
        source: ``content`` 或 ``application``。

    Returns:
        str: 以 ``/`` 结尾的 bundle 目录 URL。

    Raises:
        ValueError: ``source`` 不是已知来源。

    复杂度:
        时间/空间 O(1)。
    """
    if source == "content":
        return _cdn_base(appv)
    if source == "application":
        return _app_cdn_base(appv)
    raise ValueError(f"未知资源来源: {source}")


def _read(opener, url: str, timeout: float | None = None) -> bytes:
    """用给定 opener 读一个 URL,只带工具 User-Agent。"""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    request_timeout = TIMEOUT_SECONDS if timeout is None else timeout
    with opener.open(request, timeout=request_timeout) as response:
        return response.read()


def read_hash(opener, appv: str, section: str, timeout: float | None = None) -> str:
    """读取官方版本指纹文件,用于判断 catalog 是否换版。

    Args:
        opener: 直连 opener。
        appv: 资源版本目录,如 ``appv110``。
        section: ``ContentAssets`` 或 ``ApplicationAssets``。

    Returns:
        str: 去掉首尾空白的指纹文本。
    """
    if timeout is None:
        body = _read(opener, _hash_url(appv, section))
    else:
        body = _read(opener, _hash_url(appv, section), timeout=timeout)
    value = body.decode("ascii", "strict").strip()
    if not value:
        raise ValueError(f"hash 文件为空: {_hash_url(appv, section)}")
    return value


def load_catalog(appv: str, cache_dir: pathlib.Path, opener, refresh: bool = False) -> tuple[bytes, dict[str, str]]:
    """取回 catalog 原始字节;缓存仍在同一内容指纹下时复用。

    官方会在同一 ``appv`` 下重发 catalog(见 ``collector/fetch.py`` 的缓存说明),
    所以只判断文件存在不够;缓存旁保存内容 hash,变了就重新下载。

    Returns:
        tuple[bytes, dict]: ``(catalog 原始 JSON 字节, {"content": ..., "application": ...})``。
    """
    if not re.fullmatch(r"appv[0-9]+", appv):
        raise ValueError("appv 格式应为 appv 加数字")
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"catalog_{appv}.json"
    stamp = cache_dir / f"catalog_{appv}.stamp.json"
    hashes = {
        "content": read_hash(opener, appv, "ContentAssets"),
        "application": read_hash(opener, appv, "ApplicationAssets"),
    }
    if path.exists() and not refresh:
        try:
            cached = json.loads(stamp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cached = {}
        if cached.get("content") == hashes["content"]:
            return path.read_bytes(), hashes
    raw = _read(opener, _catalog_url(appv))
    if not raw.lstrip().startswith(b"{"):
        raise ValueError("catalog 不是 JSON")
    tmp = path.with_suffix(".json.part")
    tmp.write_bytes(raw)
    os.replace(tmp, path)
    stamp.write_text(json.dumps(hashes, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return raw, hashes


def load_application_catalog(appv: str, cache_dir: pathlib.Path, opener,
                             refresh: bool = False) -> tuple[bytes, dict[str, str]]:
    """取回 ApplicationAssets catalog;静态文本资源映射在这里。

    与 :func:`load_catalog` 分开缓存,因为 ContentAssets 与 ApplicationAssets
    是两份独立发布的 catalog,换版节奏不一定一致。

    Returns:
        tuple[bytes, dict]: ``(catalog 原始 JSON 字节, {"application": ...})``。
    """
    if not re.fullmatch(r"appv[0-9]+", appv):
        raise ValueError("appv 格式应为 appv 加数字")
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"catalog_{appv}.application.json"
    stamp = cache_dir / f"catalog_{appv}.application.stamp.json"
    app_hash = read_hash(opener, appv, "ApplicationAssets")
    if path.exists() and not refresh:
        try:
            cached = json.loads(stamp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cached = {}
        if cached.get("application") == app_hash:
            return path.read_bytes(), {"application": app_hash}
    raw = _read(opener, _app_catalog_url(appv))
    if not raw.lstrip().startswith(b"{"):
        raise ValueError("application catalog 不是 JSON")
    tmp = path.with_suffix(".json.part")
    tmp.write_bytes(raw)
    os.replace(tmp, path)
    stamp.write_text(json.dumps({"application": app_hash}, ensure_ascii=False, indent=1) + "\n",
                     encoding="utf-8")
    return raw, {"application": app_hash}


def _asset_name(asset: str) -> str:
    """``Assets/.../100110010001.png`` -> ``100110010001``。"""
    return asset.rsplit("/", 1)[-1].rsplit(".", 1)[0]


def plan_items(key_to_bundle: dict[str, str], specs: Iterable[Spec],
               limit: int | None = None, only: str | None = None) -> list[dict[str, Any]]:
    """把 ``资源键 -> bundle`` 映射展开成待取回条目。

    Args:
        key_to_bundle: ``Catalog.key_to_bundle()`` 的结果。
        specs: 需要展开的资源规则。
        limit: 每个规则最多取多少条,仅用于试跑。
        only: 可选的资源键正则;命中才取。用于按角色取回一个子集做端到端验证,
            例如 ``--only "(10011|300141)"`` 只取场景、封面与这组语音。

    Returns:
        list[dict]: 每项含 ``asset / id / bundle / kind / dest / spec``。

    Raises:
        ValueError: ``limit`` 为负,或 ``only`` 不是合法正则。
    """
    if limit is not None and limit < 0:
        raise ValueError("limit 不能为负")
    pattern = None
    if only is not None:
        try:
            pattern = re.compile(only)
        except re.error as exc:
            raise ValueError(f"--only 不是合法正则: {only!r}({exc})") from exc
    items: list[dict[str, Any]] = []
    for spec in specs:
        assets = sorted(asset for asset in key_to_bundle if asset.startswith(spec.prefix))
        if spec.key == "adult-thumb":
            # 角色前缀命名的封面缩略图(3001.png 一类)不在发布范围,不要进
            # 取回计划,否则首次安装会在更新校验里整批被拒。
            assets = [asset for asset in assets if not is_character_thumb_key(asset)]
        if pattern is not None:
            assets = [asset for asset in assets if pattern.search(asset)]
        if limit is not None:
            assets = assets[:limit]
        for asset in assets:
            name = _asset_name(asset)
            scene_id, segment = None, None
            if spec.kind == "video":
                if len(name) < 2:
                    continue
                scene_id, segment = name[:-1], name[-1]
                dest = f"{spec.dest}/{scene_id}/{segment}.mp4"
            elif spec.kind == "audio":
                # catalog 键写的是 .wav,但 AudioClip 里实际是 AAC/M4A 采样。
                dest = f"{spec.dest}/{name}.m4a"
            elif spec.kind == "text":
                filename = asset.rsplit("/", 1)[-1]
                if "." not in filename:
                    filename += ".csv"
                dest = f"{spec.dest}/{filename}"
            else:
                dest = f"{spec.dest}/{name}.png"
            items.append({
                "asset": asset,
                "id": name,
                "bundle": key_to_bundle[asset],
                "kind": spec.kind,
                "dest": dest,
                "spec": spec.key,
                "source": spec.source,
                "scene_id": scene_id,
                "segment": segment,
            })
    return items


def _sidecar_path(out_dir: pathlib.Path, asset: str) -> pathlib.Path:
    """按资源键生成 sidecar 路径,避免长 bundle 名超过 Windows 路径限制。"""
    digest = hashlib.sha1(asset.encode("utf-8")).hexdigest()[:24]
    return out_dir / ".meta" / f"{digest}.json"


def read_sidecar(out_dir: pathlib.Path, asset: str) -> dict[str, Any] | None:
    """读回一个资源的 sidecar;不存在或损坏时返回 ``None``。"""
    path = _sidecar_path(out_dir, asset)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def write_sidecar(out_dir: pathlib.Path, asset: str, record: dict[str, Any]) -> None:
    """原子写入一个资源的 sidecar,供下次续跑与 manifest 汇总。"""
    path = _sidecar_path(out_dir, asset)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.part")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def download_bundle(cdn: str, bundle: str, cache_dir: pathlib.Path, opener,
                    attempts: int = 3) -> bytes:
    """下载一个 bundle,校验 UnityFS 头;失败按 ``429/5xx/网络错误`` 退避重试。

    Args:
        cdn: 以 ``/`` 结尾的 bundle 目录。
        bundle: bundle 文件名。
        cache_dir: bundle 缓存目录,文件名取 bundle 的 SHA-1 前 24 位以避开 Windows 路径长度限制。
        opener: 直连 opener。
        attempts: 最多尝试次数。

    Returns:
        bytes: 通过 :func:`collector.fetch.check_bundle` 的包字节。
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(bundle.encode("utf-8")).hexdigest()[:24]
    cache_path = cache_dir / f"{key}.bundle"
    if cache_path.exists():
        raw = cache_path.read_bytes()
        ok, _why = check_bundle(raw)
        if ok:
            return raw
        os.replace(cache_path, cache_path.with_suffix(BAD_SUFFIX))
    url = cdn + bundle
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                raw = response.read()
            ok, why = check_bundle(raw)
            if not ok:
                raise ValueError(f"bundle 校验失败({why}): {url}")
            tmp = cache_path.with_suffix(".part")
            tmp.write_bytes(raw)
            os.replace(tmp, cache_path)
            return raw
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in (408, 429) and exc.code < 500:
                raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last = exc
        if attempt < attempts:
            time.sleep(BACKOFF_BASE * 2 ** (attempt - 1))
    raise RuntimeError(f"下载失败: {url} ({last})")


def export_bundle(raw: bytes, item: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    """把 bundle 里的 Texture2D 导出成 PNG,或取出 TextAsset 里的 MP4 字节。

    Args:
        raw: 已通过 UnityFS 校验的包字节。
        item: :func:`plan_items` 产出的条目。

    Returns:
        tuple[bytes, dict]: ``(落盘字节, {"bytes","sha256","width","height"})``;
        视频没有宽高。

    Raises:
        ValueError: 包里没有目标类型,或视频字节不是 MP4 容器。
    """
    env = UnityPy.load(io.BytesIO(raw))
    if item["kind"] == "image":
        for obj in env.objects:
            if obj.type.name != "Texture2D":
                continue
            texture = obj.read()
            image = texture.image
            if image is None:
                continue
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", compress_level=6)
            data = buffer.getvalue()
            return data, {
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "width": int(texture.m_Width),
                "height": int(texture.m_Height),
            }
        raise ValueError("bundle 里没有可导出的 Texture2D")

    if item["kind"] == "audio":
        for obj in env.objects:
            if obj.type.name != "AudioClip":
                continue
            clip = obj.read()
            samples = getattr(clip, "samples", None) or {}
            if not samples:
                continue
            sample_name = next((name for name in samples if name.lower().endswith(".m4a")),
                               next(iter(samples)))
            data = samples[sample_name]
            return data, {
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "width": None,
                "height": None,
                "duration": round(float(clip.m_Length), 3) if clip.m_Length is not None else None,
                "sample_rate": int(clip.m_Frequency) if clip.m_Frequency else None,
                "channels": int(clip.m_Channels) if clip.m_Channels else None,
                "sample_name": sample_name,
            }
        raise ValueError("bundle 里没有可导出的 AudioClip")

    if item["kind"] == "text":
        texts: list[bytes] = []
        for obj in env.objects:
            if obj.type.name != "TextAsset":
                continue
            script = obj.read().m_Script
            # UnityPy 把二进制 TextAsset 读成带 surrogateescape 的 str;按同一口径编回原始字节。
            texts.append(script.encode("utf-8", "surrogateescape")
                         if isinstance(script, str) else bytes(script))
        if not texts:
            raise ValueError("bundle 里没有 TextAsset")
        if len(texts) > 1 and "/JA/" in item["asset"]:
            # gametext 包里 EN/JA 两个 TextAsset 同名,用非 ASCII 字节数区分。
            data = max(texts, key=lambda body: sum(byte >= 0x80 for byte in body))
        elif len(texts) > 1 and "/EN/" in item["asset"]:
            data = min(texts, key=lambda body: sum(byte >= 0x80 for byte in body))
        else:
            data = texts[0]
        return data, {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                      "width": None, "height": None}

    for obj in env.objects:
        if obj.type.name != "TextAsset":
            continue
        script = obj.read().m_Script
        data = (script.encode("utf-8", "surrogateescape")
                if isinstance(script, str) else bytes(script))
        if len(data) >= 8 and data[4:8] == b"ftyp":
            return data, {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                          "width": None, "height": None}
    raise ValueError("TextAsset 不是 MP4 容器")


def fetch_item(item: dict[str, Any], out_dir: pathlib.Path, cache_dir: pathlib.Path,
               cdn: str, opener, *, force: bool = False) -> dict[str, Any]:
    """取回并导出单个条目;已有 sidecar 且输出完整时直接复用。

    Args:
        item: :func:`plan_items` 产出的条目。
        out_dir: 输出根目录。
        cache_dir: bundle 缓存目录。
        cdn: bundle 目录 URL。
        opener: 直连 opener。
        force: 为真时忽略 sidecar,重新解包。

    Returns:
        dict: 条目记录,含输出与 bundle 的字节数、SHA-256、图片尺寸。
    """
    dest = out_dir / item["dest"]
    previous = read_sidecar(out_dir, item["asset"])
    if (not force and previous and previous.get("bundle") == item["bundle"]
            and dest.exists() and dest.stat().st_size == previous.get("bytes")):
        return previous
    raw = download_bundle(cdn, item["bundle"], cache_dir, opener)
    payload, exported = export_bundle(raw, item)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(payload)
    os.replace(tmp, dest)
    record = {
        **item,
        **exported,
        "bundle_bytes": len(raw),
        "bundle_sha256": hashlib.sha256(raw).hexdigest(),
    }
    write_sidecar(out_dir, item["asset"], record)
    return record


def _sort_key(value: str) -> tuple[int, str]:
    """资源 ID 按长度再按字典序排序,避免字符串序把 100 排在 20 前面。"""
    return (len(value), value) if value.isdigit() else (10 ** 6, value)


def _cell(row: list[str], index: int) -> str:
    """安全取 CSV 单元格;缺列时返回空串。"""
    return row[index].strip() if 0 <= index < len(row) else ""


def _tag(prompt: str, name: str) -> str | None:
    """取 ``[NAME:value]`` 标签,找不到返回 ``None``。"""
    match = re.search(rf"\[{re.escape(name)}:([^\]]+)\]", prompt)
    return match.group(1).strip() if match else None


def _prompt_line(prompt: str, label: str) -> str | None:
    """取 ``label：值`` 或 ``【标签】值`` 形式的一行。"""
    match = re.search(rf"^{re.escape(label)}[：:]?\s*(.+)$", prompt, re.MULTILINE)
    return match.group(1).strip() if match else None


def parse_fixed_talk(text: str) -> list[dict[str, Any]]:
    """解析 ``fixed_talk.csv``:固定台词、角色、动作与固定语音 ID。

    Args:
        text: CSV 文本(UTF-8,可带 BOM)。

    Returns:
        list[dict]: 每行含 ``id / character / character_key / category / motion /
        text / voice / voice_ids``。
    """
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        return []
    result: list[dict[str, Any]] = []
    for index, row in enumerate(rows[1:], start=1):
        if not any(cell.strip() for cell in row):
            continue
        # 首段七行填了「キャラキー」,后续行只填 episode;两者都指向同一角色键。
        character_key = _cell(row, 16) or _cell(row, 1)
        character = _cell(row, 5) or CHARACTER_NAMES.get(character_key, character_key)
        voice = _cell(row, 7)
        voice_ids = [part for part in re.split(r"[,/]", voice) if part]
        line = _cell(row, 8)
        if not line:
            # 备用:从带标签的 text 列里剥掉 [NAME] / [MOTION] / [VOICE] 标记。
            tagged = _cell(row, 2)
            line = re.sub(r"\[[^\]]+\]", "", tagged).strip()
        result.append({
            "id": f"talk-{index:03d}",
            "character": character,
            "character_key": character_key,
            "category": _cell(row, 4) or _cell(row, 0),
            "category_id": _cell(row, 13),
            "motion": _cell(row, 6),
            "text": line,
            "voice": voice_ids[0] if voice_ids else None,
            "voice_ids": voice_ids,
        })
    return result


def parse_h_episode(text: str) -> dict[str, dict[str, Any]]:
    """解析 ``h_episode.csv`` 的静态场景设定,按 ``HMOVIE`` 建索引。

    这个文件是场景提示词,不是游戏内台词;页面只展示其中的场景/行为/固定语音 ID,
    不把提示词当作 AI 台词。

    Args:
        text: CSV 文本(UTF-8,可带 BOM)。

    Returns:
        dict: ``movie_id -> {chapter, character, title, situation, logline,
        act, finish, voice1, voice2}``。
    """
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for row in rows[1:]:
        if len(row) < 2:
            continue
        chapter = _cell(row, 0)
        prompt = _cell(row, 1)
        movie = _tag(prompt, "HMOVIE")
        if not movie:
            continue
        costume = _tag(prompt, "COSTUME") or ""
        character = costume.split("|", 1)[0].strip()
        situation = _prompt_line(prompt, "シチュエーション")
        logline = _prompt_line(prompt, "ログライン")
        act = _prompt_line(prompt, "【性行為】")
        finish = _prompt_line(prompt, "【絶頂】")
        title = situation or movie
        if situation:
            parts = [part for part in situation.split("・") if part]
            title = "・".join(parts[:2])
        result[movie] = {
            "chapter": chapter,
            "character": character,
            "title": title,
            "situation": situation,
            "logline": logline,
            "act": act,
            "finish": finish,
            "voice1": _tag(prompt, "VOICE1"),
            "voice2": _tag(prompt, "VOICE2"),
        }
    return result


def parse_titles(text: str) -> list[dict[str, str]]:
    """解析 ``story_episode.csv`` / ``date_episode.csv`` 的章节与固定标题。"""
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        return []
    result: list[dict[str, str]] = []
    for row in rows[1:]:
        if len(row) < 3:
            continue
        result.append({"chapter": _cell(row, 0), "title": _cell(row, 2)})
    return result


def load_text_data(out_dir: pathlib.Path) -> dict[str, Any]:
    """读回已导出的静态文本,供 :func:`build_gallery_data` 使用。

    Args:
        out_dir: 输出根目录。

    Returns:
        dict: 含 ``fixed_talk / h_scenes / story_episodes / date_episodes`` 的可用子集;
        文件不存在时对应键省略。
    """
    root = out_dir / "text" / "master"
    data: dict[str, Any] = {}
    fixed = root / "fixed_talk.csv"
    if fixed.exists():
        data["fixed_talk"] = parse_fixed_talk(fixed.read_text(encoding="utf-8-sig"))
    h_episode = root / "h_episode.csv"
    if h_episode.exists():
        data["h_scenes"] = parse_h_episode(h_episode.read_text(encoding="utf-8-sig"))
    story = root / "story_episode.csv"
    if story.exists():
        data["story_episodes"] = parse_titles(story.read_text(encoding="utf-8-sig"))
    date = root / "date_episode.csv"
    if date.exists():
        data["date_episodes"] = parse_titles(date.read_text(encoding="utf-8-sig"))
    return data


def build_gallery_data(records: list[dict[str, Any]], appv: str, catalog_sha256: str,
                       build_hash: str, fetched_at: str,
                       text_data: dict[str, Any] | None = None) -> dict[str, Any]:
    """把 sidecar 记录整理成页面直接消费的结构。

    Args:
        records: 每个资源一条的 sidecar 记录。
        appv: 资源版本目录。
        catalog_sha256: catalog 文件 SHA-256。
        build_hash: catalog 内的构建哈希。
        fetched_at: 本次汇总时间(ISO 8601)。

    Returns:
        dict: ``scenes / photos / photo_sets / cards / fixed_talk / voices /
        characters / totals``。
    """
    text_data = text_data or {}
    photos = []
    cards = []
    adult = {}
    scenes: dict[str, dict[str, Any]] = {}
    voices: list[dict[str, Any]] = []
    for record in records:
        spec = record["spec"]
        path = record["dest"]
        if spec == "photo-full":
            photos.append({
                "id": record["id"], "set": record["id"][:9], "full": path,
                "width": record["width"], "height": record["height"],
                "bytes": record["bytes"],
            })
        elif spec == "card-full":
            cards.append({
                "id": record["id"], "full": path,
                "width": record["width"], "height": record["height"],
                "bytes": record["bytes"],
            })
        elif spec in ("adult-thumb", "adult-icon"):
            entry = adult.setdefault(record["id"], {})
            entry["thumb" if spec == "adult-thumb" else "icon"] = path
        elif spec == "scene":
            scene = scenes.setdefault(record["scene_id"], {"id": record["scene_id"], "segments": []})
            scene["segments"].append({
                "n": int(record["segment"]), "file": path, "bytes": record["bytes"],
            })
        elif spec in ("voice-normal", "voice-adult"):
            family = "normal" if spec == "voice-normal" else "adult"
            character_key = VOICE_CHARACTER_PREFIX.get(record["id"][:4])
            voices.append({
                "id": record["id"],
                "family": family,
                "character_key": character_key,
                "character": CHARACTER_NAMES.get(character_key or "", ""),
                "file": path,
                "bytes": record["bytes"],
                "duration": record.get("duration"),
            })

    # photo-thumb 可能先于 photo-full 读到,这里按 id 再挂一次,顺序无关。
    thumbs = {r["id"]: r["dest"] for r in records if r["spec"] == "photo-thumb"}
    card_thumbs = {r["id"]: r["dest"] for r in records if r["spec"] == "card-thumb"}
    for photo in photos:
        photo.setdefault("thumb", thumbs.get(photo["id"]))
    for card in cards:
        card.setdefault("thumb", card_thumbs.get(card["id"]))

    for scene_id, scene in scenes.items():
        scene["segments"].sort(key=lambda seg: seg["n"])
        cover = adult.get(scene_id, {})
        scene["thumb"] = cover.get("thumb")
        scene["icon"] = cover.get("icon")
    scene_list = sorted(scenes.values(), key=lambda scene: _sort_key(scene["id"]))
    photo_list = sorted(photos, key=lambda photo: _sort_key(photo["id"]))
    card_list = sorted(cards, key=lambda card: _sort_key(card["id"]))

    character_names = dict(CHARACTER_NAMES)
    for line in text_data.get("fixed_talk", []):
        key = line.get("character_key")
        if key and line.get("character"):
            character_names[key] = line["character"]
    character_keys = list(CHARACTER_ORDER)
    for key in sorted(character_names):
        if key and key not in character_keys:
            character_keys.append(key)
    characters = [
        {"key": key, "name": character_names.get(key, key), "order": index}
        for index, key in enumerate(character_keys)
    ]
    character_order = {entry["key"]: entry["order"] for entry in characters}

    h_scenes = text_data.get("h_scenes", {})
    for scene in scene_list:
        meta = h_scenes.get(scene["id"])
        if not meta:
            continue
        key = meta.get("character")
        scene.update({
            "chapter": meta.get("chapter"),
            "character": key,
            "character_name": character_names.get(key, key),
            "character_order": character_order.get(key, 99),
            "title": meta.get("title"),
            "situation": meta.get("situation"),
            "logline": meta.get("logline"),
            "act": meta.get("act"),
            "finish": meta.get("finish"),
            "voice1": meta.get("voice1"),
            "voice2": meta.get("voice2"),
        })

    voices.sort(key=lambda voice: (
        character_order.get(voice.get("character_key") or "", 99),
        voice["family"],
        _sort_key(voice["id"]),
    ))
    voice_map = {voice["id"]: voice for voice in voices}
    for scene in scene_list:
        for tag in ("voice1", "voice2"):
            voice = voice_map.get(scene.get(tag) or "")
            scene[tag + "_file"] = voice["file"] if voice else None
            scene[tag + "_duration"] = voice["duration"] if voice else None

    fixed_talk: list[dict[str, Any]] = []
    for line in text_data.get("fixed_talk", []):
        entry = dict(line)
        voice = voice_map.get(entry.get("voice") or "")
        entry["voice_file"] = voice["file"] if voice else None
        entry["voice_duration"] = voice["duration"] if voice else None
        fixed_talk.append(entry)
    fixed_talk.sort(key=lambda line: (
        character_order.get(line.get("character_key") or "", 99),
        _sort_key(line.get("voice") or ""),
        line["id"],
    ))

    sets: dict[str, int] = {}
    for photo in photo_list:
        sets[photo["set"]] = sets.get(photo["set"], 0) + 1
    photo_sets = [{"id": key, "count": sets[key]} for key in sorted(sets, key=_sort_key)]
    total_bytes = sum(record["bytes"] for record in records)
    text_bytes = sum(record["bytes"] for record in records if record["spec"].startswith("text-"))
    voice_bytes = sum(voice["bytes"] for voice in voices)
    return {
        "schema": 2,
        "game": "aoharu",
        "appv": appv,
        "catalog_sha256": catalog_sha256,
        "build_hash": build_hash,
        "fetched_at": fetched_at,
        "totals": {
            "scenes": len(scene_list),
            "segments": sum(len(scene["segments"]) for scene in scene_list),
            "photos": len(photo_list),
            "photo_sets": len(photo_sets),
            "cards": len(card_list),
            "fixed_talk": len(fixed_talk),
            "voices": len(voices),
            "voice_bytes": voice_bytes,
            "text_bytes": text_bytes,
            "bytes": total_bytes,
        },
        "characters": characters,
        "scenes": scene_list,
        "photos": photo_list,
        "photo_sets": photo_sets,
        "cards": card_list,
        "fixed_talk": fixed_talk,
        "voices": voices,
        "story_episodes": text_data.get("story_episodes", []),
        "date_episodes": text_data.get("date_episodes", []),
    }


def write_gallery_data(out_dir: pathlib.Path, data: dict[str, Any]) -> pathlib.Path:
    """写 ``gallery-data.js``;页面用 ``<script src>`` 读它,file:// 下也不会触发 CORS。

    Args:
        out_dir: 输出根目录。
        data: :func:`build_gallery_data` 的结果。

    Returns:
        pathlib.Path: 写出的 JS 文件路径。
    """
    path = out_dir / "gallery-data.js"
    text = "window.AOHARU_GALLERY = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n"
    tmp = path.with_suffix(".js.part")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def load_existing_records(out_dir: pathlib.Path) -> list[dict[str, Any]]:
    """汇总 ``.meta`` 下所有仍完整的 sidecar。

    分族续跑时,本次只取 ``text,voice`` 不会把上一轮的 scene/photo 记录挤出
    ``gallery-data.js``;文件被删或大小不符的记录会被跳过。

    Args:
        out_dir: 输出根目录。

    Returns:
        list[dict]: 可直接交给 :func:`build_gallery_data` 的记录。
    """
    records: list[dict[str, Any]] = []
    meta_dir = out_dir / ".meta"
    if not meta_dir.exists():
        return records
    for path in sorted(meta_dir.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict) or "asset" not in record or "spec" not in record:
            continue
        dest = out_dir / str(record.get("dest", ""))
        if not dest.exists() or dest.stat().st_size != record.get("bytes"):
            continue
        records.append(record)
    return records


def _summary(records: list[dict[str, Any]], failures: list[dict[str, Any]]) -> dict[str, Any]:
    """汇总成功条数、各族条数、输出字节与前 20 条失败。"""
    by_spec: dict[str, int] = {}
    for record in records:
        by_spec[record["spec"]] = by_spec.get(record["spec"], 0) + 1
    return {
        "records": len(records),
        "by_spec": by_spec,
        "output_bytes": sum(record["bytes"] for record in records),
        "failures": failures[:20],
        "failure_count": len(failures),
    }


def finalize_output(
    out_dir: pathlib.Path,
    *,
    appv: str,
    content_catalog: bytes | None,
    content_hashes: dict[str, str] | None,
    application_catalog: bytes | None,
    application_hashes: dict[str, str] | None,
    records: list[dict[str, Any]] | None = None,
    failures: list[dict[str, Any]] | None = None,
    fetched_at: str | None = None,
) -> dict[str, Any]:
    """写 ``manifest.json`` 与 ``gallery-data.js``。

    取回工具与增量更新共用这一段:两者都会把 sidecar 留在输出目录,汇总时
    统一读回,避免更新路径漏掉旧记录或重复实现清单格式。

    Args:
        out_dir: 输出根目录。
        appv: 资源版本目录。
        content_catalog: ContentAssets catalog 原始字节;没有取回时为 ``None``。
        content_hashes: ContentAssets 指纹。
        application_catalog: ApplicationAssets catalog 原始字节。
        application_hashes: ApplicationAssets 指纹。
        records: 本次新取回的记录;只用于汇总计数。
        failures: 本次失败条目。
        fetched_at: 汇总时间;缺省取当前 UTC 时间。

    Returns:
        dict[str, Any]: 写出的 manifest 文档。

    Raises:
        OSError: 落盘失败。
        ValueError: catalog 字节不是 JSON 对象。

    复杂度:
        时间 O(sidecar 数 + 输出文档大小),空间 O(记录数)。
    """
    failure_list = list(failures or [])
    fetched = list(records or [])
    timestamp = fetched_at or dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    text_data = load_text_data(out_dir)
    archive_records = load_existing_records(out_dir)
    primary_raw = content_catalog if content_catalog is not None else (application_catalog or b"{}")
    build_hash = ""
    if primary_raw.lstrip().startswith(b"{"):
        build_hash = str(json.loads(primary_raw).get("m_BuildResultHash", ""))
    else:
        raise ValueError("catalog 不是 JSON")
    gallery = build_gallery_data(
        archive_records, appv, hashlib.sha256(primary_raw).hexdigest(),
        build_hash, timestamp, text_data,
    )
    manifest = {
        **gallery,
        "catalog": ({"url": _catalog_url(appv), "bytes": len(content_catalog),
                     "hashes": dict(content_hashes or {})}
                    if content_catalog is not None else None),
        "application_catalog": ({"url": _app_catalog_url(appv), "bytes": len(application_catalog),
                                 "hashes": dict(application_hashes or {})}
                                if application_catalog is not None else None),
        "summary": _summary(fetched, failure_list),
        "records": sorted(archive_records,
                          key=lambda record: (record["spec"], _sort_key(record["id"]))),
        "failures": failure_list,
    }
    manifest["summary"]["archive_records"] = len(archive_records)
    manifest_path = out_dir / "manifest.json"
    tmp = manifest_path.with_suffix(".json.part")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, manifest_path)
    write_gallery_data(out_dir, gallery)
    return manifest


def main(argv: list[str] | None = None) -> int:
    """命令行入口:解析参数、取回并导出,最后写 manifest 与页面数据。

    Returns:
        int: 0 表示全部成功,2 表示有单条失败,1 表示初始化或目录级错误。
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--appv", default=DEFAULT_APPV)
    parser.add_argument("--out", type=pathlib.Path,
                        default=pathlib.Path("data/cache/aoharu/library-appv111"))
    parser.add_argument("--families", default=",".join(FAMILY_KEYS),
                        help="photo,card,adult,scene,voice,text 的逗号组合")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, help="每个资源规则最多取几条,仅用于试跑")
    parser.add_argument("--only", metavar="REGEX",
                        help="只取资源键匹配该正则的条目(按角色试跑用);"
                             "文本规则不受此过滤,场景设定与固定台词始终取回")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--refresh-catalog", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    families = [part.strip() for part in args.families.split(",") if part.strip()]
    try:
        specs = family_specs(families)
        if not 1 <= args.workers <= 12:
            raise ValueError("workers 必须在 1..12 之间")
        out_dir = args.out
        out_dir.mkdir(parents=True, exist_ok=True)
        cache_dir = out_dir / ".cache"
        opener = no_proxy_opener()

        content_specs = [spec for spec in specs if spec.source == "content"]
        app_specs = [spec for spec in specs if spec.source == "application"]
        raw_content: bytes | None = None
        hashes: dict[str, str] = {}
        content_keys: dict[str, str] = {}
        if content_specs:
            raw_content, hashes = load_catalog(args.appv, cache_dir, opener, args.refresh_catalog)
            content_keys = Catalog(raw_content, "aoharu-content").key_to_bundle()
        raw_app: bytes | None = None
        app_hashes: dict[str, str] = {}
        app_keys: dict[str, str] = {}
        if app_specs:
            raw_app, app_hashes = load_application_catalog(args.appv, cache_dir, opener,
                                                           args.refresh_catalog)
            app_keys = Catalog(raw_app, "aoharu-application").key_to_bundle()

        content_items = (plan_items(content_keys, content_specs, args.limit, args.only)
                         if content_specs else [])
        # 文本规则不参与 --only:它们是小体积元数据,缺了就无法解释场景,试跑子集
        # 也需要一份完整场景设定。
        app_items = plan_items(app_keys, app_specs, args.limit) if app_specs else []
        content_cdn = _cdn_base(args.appv)
        app_cdn = _app_cdn_base(args.appv)
        for item in content_items:
            item["cdn"] = content_cdn
        for item in app_items:
            item["cdn"] = app_cdn
        items = content_items + app_items
        print(json.dumps({
            "appv": args.appv,
            "catalog_bytes": len(raw_content) if raw_content is not None else None,
            "mapped_keys": len(content_keys),
            "application_catalog_bytes": len(raw_app) if raw_app is not None else None,
            "application_mapped_keys": len(app_keys),
            "planned": len(items),
            "planned_by_source": {
                "content": len(content_items),
                "application": len(app_items),
            },
            "bytes": None if args.dry_run else 0,
        }, ensure_ascii=False, indent=2), flush=True)
        if args.dry_run:
            return 0

        records: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        done = 0
        started = time.time()
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {
                pool.submit(fetch_item, item, out_dir, cache_dir, item["cdn"], opener,
                            force=args.force): item
                for item in items
            }
            for future in concurrent.futures.as_completed(futures):
                item = futures[future]
                done += 1
                try:
                    records.append(future.result())
                except Exception as exc:  # 单条失败不终止整批;汇总后统一报告
                    failures.append({"asset": item["asset"], "error": f"{type(exc).__name__}: {exc}"})
                if done % 50 == 0 or done == len(items):
                    print(f"progress {done}/{len(items)} failures={len(failures)} "
                          f"elapsed={time.time() - started:.0f}s", flush=True)

        fetched_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        manifest = finalize_output(
            out_dir,
            appv=args.appv,
            content_catalog=raw_content,
            content_hashes=hashes,
            application_catalog=raw_app,
            application_hashes=app_hashes,
            records=records,
            failures=failures,
            fetched_at=fetched_at,
        )
        print(json.dumps({**manifest["totals"], **manifest["summary"]}, ensure_ascii=False, indent=2))
        return 0 if not failures else 2
    except (OSError, ValueError, RuntimeError, urllib.error.URLError) as exc:
        print(f"aoharu batch fetch failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
