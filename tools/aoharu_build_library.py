# -*- coding: utf-8 -*-
"""把 Aoharu 取回目录构建成活树索引与派生目录。

为什么不走通用 ``collector``:

1. Aoharu 的取回链路 (:mod:`tools.aoharu_fetch_cg`) 已经完成 catalog 解析、bundle
   下载、UnityPy 导出与 sidecar 续跑;通用 ``collect`` 会再次下载并解包同一批
   bundle,对约 2.3 GB 的视频素材没有收益。
2. 通用导出器的可导出角色不含 ``video``,视频只能由模块的 ``export_bundle``
   处理;而这一条链路的最终产物已经是 MP4,再走一遍包级导出属于重复劳动。
3. 本工具不改 ``core`` / ``collector`` 的跨游戏契约:库格式、校验与指针切换仍复用
   :mod:`core.library` 的既有实现,只把「落盘方式」换成硬链接。

运行::

    python -m tools.aoharu_build_library \\
        --source data/cache/aoharu/library-appv111 \\
        --library data/tmp/aoharu-library

源目录、目标库根与暂存目录必须同卷才能硬链接;跨卷或文件系统不支持时逐文件回退
复制,并在结果里报告回退数量。
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any, Mapping

from core.library import manifest, paths, schema
from core.library.locks import CollectionInProgressError, game_collection_lock
from core.library.schema import GenerationIndex, IndexEntry, LibraryFile, SourceRef
from core.library.verify import verify_generation, verify_index_tree
from core.library.writer import GenerationWriter
from games.aoharu import module as aoharu

#: 取回目录里的清单文件名。
SOURCE_MANIFEST = "manifest.json"
#: 取回目录里的 sidecar 子目录。
SIDE_CAR_DIR = ".meta"
#: 当前取回清单的 schema。
SOURCE_SCHEMA = 2
#: 库根下的暂存目录名(与 ``GenerationWriter.STAGING_DIR`` 一致)。
STAGING_DIR = ".staging"
#: 硬链接失败时的最低要求:源文件、目标库与暂存必须可读写。
CHUNK_BYTES = 1024 * 1024


class BuildError(RuntimeError):
    """取回目录或库目标不满足构建前提。"""


def _sha256_file(path: Path) -> str:
    """流式计算文件 SHA-256,避免把视频整份读进内存。

    Args:
        path: 文件路径。

    Returns:
        str: 64 位小写十六进制摘要。

    Raises:
        OSError: 文件不可读。

    复杂度:
        时间 O(文件字节数),空间 O(1)。
    """
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _read_source_manifest(source: Path) -> dict[str, Any]:
    """读取并校验取回工具的 ``manifest.json``。

    Args:
        source: 取回目录。

    Returns:
        dict[str, Any]: 清单文档。

    Raises:
        BuildError: 文件缺失、JSON 损坏、schema 或游戏 id 不匹配。

    复杂度:
        时间/空间 O(清单大小)。
    """
    path = source / SOURCE_MANIFEST
    if not path.is_file():
        raise BuildError(f"取回目录缺少 {SOURCE_MANIFEST}: {path}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BuildError(f"{path} 无法解析: {type(exc).__name__}: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("schema") != SOURCE_SCHEMA:
        raise BuildError(f"{path} 的 schema 不是 {SOURCE_SCHEMA}")
    if doc.get("game") != aoharu.GAME:
        raise BuildError(f"{path} 的游戏 id 不是 {aoharu.GAME}")
    return doc


def load_records(source: Path) -> list[dict[str, Any]]:
    """读取 sidecar 记录并核对落盘文件。

    Args:
        source: 取回目录。

    Returns:
        list[dict[str, Any]]: 按 ``(spec, id)`` 排序的记录;每条都确认目标文件存在
        且字节数与 sidecar 一致。

    Raises:
        BuildError: 没有任何记录,或存在缺失/大小不符的文件。

    复杂度:
        时间 O(记录数 + 文件 stat),空间 O(记录数)。
    """
    meta_dir = source / SIDE_CAR_DIR
    if not meta_dir.is_dir():
        raise BuildError(f"取回目录缺少 sidecar 目录: {meta_dir}")
    records: list[dict[str, Any]] = []
    missing: list[str] = []
    for path in sorted(meta_dir.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            missing.append(f"sidecar 无法解析: {path.name}")
            continue
        if not isinstance(record, dict):
            missing.append(f"sidecar 不是对象: {path.name}")
            continue
        asset = record.get("asset")
        dest = record.get("dest")
        expected = record.get("bytes")
        if not isinstance(asset, str) or not asset or not isinstance(dest, str) or not dest:
            missing.append(f"sidecar 缺少 asset/dest: {path.name}")
            continue
        target = source / dest
        if not target.is_file():
            missing.append(f"文件缺失: {dest}")
            continue
        size = target.stat().st_size
        if not isinstance(expected, int) or expected != size:
            missing.append(f"字节数不符: {dest}(清单 {expected!r},实际 {size})")
            continue
        records.append(record)
    if missing:
        detail = "\n".join(missing[:20])
        raise BuildError(f"取回目录不完整({len(missing)} 项):\n{detail}")
    if not records:
        raise BuildError("取回目录没有任何可用 sidecar 记录")
    return sorted(records, key=lambda item: (str(item.get("spec")), str(item.get("id"))))


def plan_rows(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """把 sidecar 记录映射成库条目行,并统计本期不发布的资源族。

    Args:
        records: :func:`load_records` 的输出。

    Returns:
        tuple[list[dict[str, Any]], dict[str, int]]: 可发布的条目行与按资源族统计的
        跳过数量。条目行含 ``asset / file / original_name / kind / role / group /
        section / tags / bundle / bundle_sha256``。

    Raises:
        BuildError: 分类结果不满足库格式(缺字段或角色为空)。

    复杂度:
        时间 O(记录数),空间 O(可发布记录数)。
    """
    rows: list[dict[str, Any]] = []
    skipped: dict[str, int] = {}
    for record in records:
        asset = str(record["asset"])
        classification = aoharu.MODULE.classify(asset)
        if classification is None:
            family = str(record.get("spec") or "unknown")
            skipped[family] = skipped.get(family, 0) + 1
            continue
        kind = classification["kind"]
        if kind not in schema.KINDS:
            raise BuildError(f"分类产出未知 kind: {kind!r}({asset})")
        original_name = Path(str(record["dest"])).name
        if not original_name:
            raise BuildError(f"取回记录没有文件名: {asset}")
        bundle = record.get("bundle")
        bundle_sha = record.get("bundle_sha256")
        rows.append({
            "asset": asset,
            "file": Path(str(record["dest"])),
            "original_name": original_name,
            "kind": kind,
            "role": classification["role"],
            "group": classification["group"],
            "section": classification["section"],
            "tags": list(classification["tags"]),
            "bundle": bundle if isinstance(bundle, str) else None,
            "bundle_sha256": bundle_sha if isinstance(bundle_sha, str) else None,
        })
    return rows, skipped


def _write_file(source_file: Path, target: Path, *, copy_only: bool) -> bool:
    """把源文件放进暂存目录:优先硬链接,失败回退复制。

    Args:
        source_file: 取回目录里的文件。
        target: 暂存目录内的目标路径。
        copy_only: 为真时跳过硬链接。

    Returns:
        bool: 使用硬链接为 ``True``,复制为 ``False``。

    Raises:
        OSError: 两种方式都失败。

    复杂度:
        时间 O(文件字节数)(回退复制时),空间 O(1)。
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    if not copy_only:
        try:
            os.link(source_file, target)
            return True
        except OSError:
            pass
    shutil.copyfile(source_file, target)
    return False


def _stage_entries(
    rows: list[dict[str, Any]], staging: Path, source: Path, *, copy_only: bool
) -> tuple[list[IndexEntry], dict[str, int]]:
    """把条目行写入暂存目录并组装索引条目。

    Args:
        rows: :func:`plan_rows` 的可发布行。
        staging: 暂存目录。
        source: 取回目录(行的 ``file`` 相对它)。
        copy_only: 强制复制。

    Returns:
        tuple[list[IndexEntry], dict[str, int]]: 索引条目与
        ``{linked, copied, deduplicated}`` 计数。

    Raises:
        BuildError: 目标路径冲突(同桶同名的内容不同)、重复资源键或文件为空。
        OSError: 落盘失败。

    复杂度:
        时间 O(总字节数),空间 O(条目数)。

    同一内容同名但资源键不同的记录(实测:成人库与 Normal 库共用同一段语音、
    字节完全相同)指向同一个落盘文件,与
    :meth:`core.library.writer.GenerationWriter.add_file` 的去重口径一致;只有
    内容不同才拒绝,不静默覆盖。
    """
    entries: list[IndexEntry] = []
    linked = 0
    copied = 0
    deduplicated = 0
    seen: set[str] = set()
    for row in rows:
        if row["asset"] in seen:
            raise BuildError(f"重复资源键: {row['asset']}")
        seen.add(row["asset"])
        source_file = source / row["file"]
        size = source_file.stat().st_size
        if size <= 0:
            raise BuildError(f"空文件: {row['file']}")
        digest = _sha256_file(source_file)
        relpath = paths.asset_relpath(row["kind"], digest, row["original_name"])
        target = staging / relpath
        if target.exists():
            existing = _sha256_file(target)
            if existing != digest:
                raise BuildError(
                    f"落盘路径冲突: {relpath}(已存 sha256={existing},"
                    f"新内容 sha256={digest};拒绝改名或覆盖)"
                )
            # 同内容复用已有文件:索引照常为两条记录各建一条条目。
            deduplicated += 1
        elif _write_file(source_file, target, copy_only=copy_only):
            linked += 1
        else:
            copied += 1
        file = LibraryFile(relpath, row["role"], size, digest)
        bundles: list[dict[str, str]] = []
        if row["bundle"] and row["bundle_sha256"]:
            bundles.append({"name": row["bundle"], "sha256": row["bundle_sha256"]})
        entries.append(
            IndexEntry(
                key=row["asset"],
                kind=row["kind"],
                group=row["group"],
                tags=list(row["tags"]),
                files=[file],
                source_bundles=bundles,
                depends_on=[],
                complete=True,
                ext={},
            )
        )
    return entries, {"linked": linked, "copied": copied, "deduplicated": deduplicated}


def _stage_existing_entries(
    base: GenerationIndex,
    game_root: Path,
    staging: Path,
    *,
    skip_keys: set[str],
    copy_only: bool,
) -> tuple[list[IndexEntry], int]:
    """把旧索引里未被本次覆盖的条目硬链接进暂存目录。

    轻量更新只取回少量资源,派生目录仍要看到完整场景与卡片,所以旧条目必须
    留在新一代索引里。文件按内容寻址,路径与旧索引一致;硬链接失败时回退复制。

    Args:
        base: 当前激活代际的索引。
        game_root: 游戏活树根(旧文件所在处)。
        staging: 新代际暂存目录。
        skip_keys: 本次已有新文件、应被覆盖的资源键。
        copy_only: 强制复制。

    Returns:
        tuple[list[IndexEntry], int]: 旧条目副本与硬链接计数。

    Raises:
        BuildError: 旧索引引用的文件缺失,或暂存目标内容不一致。

    复杂度:
        时间 O(旧文件数),空间 O(旧条目数)。
    """
    entries: list[IndexEntry] = []
    linked = 0
    for entry in base.entries:
        if entry.key in skip_keys:
            continue
        files: list[LibraryFile] = []
        for library_file in entry.files:
            source = game_root.joinpath(*paths.normalize_relative(library_file.path).split("/"))
            if not source.is_file() or source.is_symlink():
                raise BuildError(f"旧索引引用的文件不存在: {library_file.path}")
            target = staging.joinpath(*paths.normalize_relative(library_file.path).split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                if target.stat().st_size != library_file.bytes:
                    raise BuildError(f"暂存路径大小冲突: {library_file.path}")
            elif _write_file(source, target, copy_only=copy_only):
                linked += 1
            files.append(library_file)
        entries.append(
            IndexEntry(
                key=entry.key,
                kind=entry.kind,
                group=entry.group,
                tags=list(entry.tags),
                files=files,
                source_bundles=[dict(ref) for ref in entry.source_bundles],
                depends_on=list(entry.depends_on),
                complete=entry.complete,
                ext=dict(entry.ext),
                closure_issues=list(entry.closure_issues),
            )
        )
    return entries, linked


def _write_index(staging: Path, index: GenerationIndex) -> None:
    """把代际索引写进暂存目录。

    Args:
        staging: 暂存目录。
        index: 代际索引。

    Returns:
        None

    Raises:
        OSError: 写入失败。

    复杂度:
        时间/空间 O(索引大小)。
    """
    payload = json.dumps(index.to_dict(), ensure_ascii=False, indent=2) + "\n"
    target = staging / manifest.INDEX_NAME
    part = target.with_name(target.name + ".part")
    part.write_text(payload, encoding="utf-8")
    os.replace(part, target)


def _check_staging_files(staging: Path, index: GenerationIndex) -> None:
    """核对暂存文件集合与索引引用完全一致。

    Args:
        staging: 暂存目录。
        index: 代际索引。

    Returns:
        None

    Raises:
        BuildError: 存在未引用文件或索引引用缺失。

    复杂度:
        时间 O(文件数),空间 O(文件数)。
    """
    referenced = {file.path for entry in index.entries for file in entry.files}
    actual = {
        path.relative_to(staging).as_posix()
        for path in staging.rglob("*")
        if path.is_file()
    }
    extra = sorted(actual - referenced - {manifest.INDEX_NAME})
    missing = sorted(referenced - actual)
    if extra:
        raise BuildError(f"暂存目录存在未索引文件: {extra[:5]}")
    if missing:
        raise BuildError(f"索引引用的文件不存在: {missing[:5]}")


def _validate_derived(payloads: Any, index: GenerationIndex) -> dict[str, bytes]:
    """校验派生文件路径、字节与代际身份。

    Args:
        payloads: ``build_derived`` 的返回值。
        index: 代际索引。

    Returns:
        dict[str, bytes]: 已校验的 ``{相对路径: 字节}``。

    Raises:
        BuildError: 不是非空映射、路径不安全、内容为空或 JSON 身份不符。

    复杂度:
        时间 O(派生文件总字节数),空间同阶。
    """
    if not isinstance(payloads, Mapping) or not payloads:
        raise BuildError("派生数据必须是非空路径到 bytes 映射")
    validated: dict[str, bytes] = {}
    for raw_path, raw_bytes in payloads.items():
        if not isinstance(raw_path, str) or not isinstance(raw_bytes, bytes) or not raw_bytes:
            raise BuildError(f"派生文件无效: {raw_path!r}")
        try:
            safe = paths.normalize_relative(raw_path)
        except (TypeError, ValueError) as exc:
            raise BuildError(f"派生文件路径不安全: {raw_path!r}") from exc
        if safe != raw_path:
            raise BuildError(f"派生文件路径必须使用规范 POSIX 写法: {raw_path!r}")
        if raw_path.lower().endswith(".json"):
            try:
                document = json.loads(raw_bytes.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise BuildError(f"派生 JSON 无效: {raw_path!r}") from exc
            expected = {
                "schema": index.schema,
                "game": index.game,
                "generation": index.generation,
                "source": index.source.to_dict(),
                "source_mode": aoharu.SOURCE_MODE,
            }
            for field, value in expected.items():
                if not isinstance(document, dict) or document.get(field) != value:
                    raise BuildError(f"派生 JSON 的 {field} 与代际不一致: {raw_path!r}")
        validated[raw_path] = raw_bytes
    return validated


def _assert_safe_game_path(game_root: Path, target: Path) -> None:
    """拒绝经过符号链接或非目录父项写入活树。

    Args:
        game_root: 游戏活树根。
        target: 活树内的目标路径。

    Returns:
        None

    Raises:
        BuildError: 路径越界、包含符号链接或父路径不是目录。

    复杂度:
        时间 O(路径段数),空间 O(1)。
    """
    try:
        relative = target.relative_to(game_root)
    except ValueError as exc:
        raise BuildError(f"写入路径越出游戏活树: {target}") from exc
    cursor = game_root
    if cursor.is_symlink():
        raise BuildError(f"游戏活树根不能是符号链接: {cursor}")
    for position, part in enumerate(relative.parts):
        cursor = cursor / part
        if cursor.is_symlink():
            raise BuildError(f"活树写入路径不能经过符号链接: {cursor}")
        if position < len(relative.parts) - 1 and cursor.exists() and not cursor.is_dir():
            raise BuildError(f"活树写入路径的父项不是目录: {cursor}")


def _preflight_asset_merge(
    staging: Path, game_root: Path, index: GenerationIndex
) -> list[tuple[Path, Path, bool]]:
    """移动前检查所有资产目标,避免内容冲突发生在部分合并之后。

    Args:
        staging: 已自检的文件暂存目录。
        game_root: 游戏活树根。
        index: 已自检的版本化索引。

    Returns:
        list[tuple[Path, Path, bool]]: 按相对路径排序的源、目标与目标存在状态。

    Raises:
        BuildError: 已有目标不是普通文件、存在路径风险或完整摘要冲突。
        OSError: 文件摘要读取失败。

    复杂度:
        时间 O(索引引用数 + 已有目标的完整文件大小),空间 O(索引引用数)。
    """
    paths_to_merge: dict[str, tuple[Path, Path, bool]] = {}
    for entry in index.entries:
        for library_file in entry.files:
            relative = paths.normalize_relative(library_file.path)
            source = staging.joinpath(*relative.split("/"))
            target = game_root.joinpath(*relative.split("/"))
            _assert_safe_game_path(game_root, target)
            if not source.is_file() or source.is_symlink():
                raise BuildError(f"暂存资产缺失或不是普通文件: {relative}")
            exists = target.exists() or target.is_symlink()
            if target.is_symlink() or (exists and not target.is_file()):
                raise BuildError(f"活树目标不是普通文件: {target}")
            if exists:
                source_digest = _sha256_file(source)
                target_digest = _sha256_file(target)
                if source_digest != target_digest:
                    raise BuildError(
                        f"落盘路径冲突: {relative}(已存 sha256={target_digest},"
                        f"新内容 sha256={source_digest};拒绝覆盖)"
                    )
            previous = paths_to_merge.get(relative)
            if previous is None:
                paths_to_merge[relative] = (source, target, exists)
            elif previous[2] != exists:
                raise BuildError(f"索引对同一路径的落位状态不一致: {relative}")
    return [paths_to_merge[key] for key in sorted(paths_to_merge)]


def _merge_assets(plan: list[tuple[Path, Path, bool]]) -> None:
    """把已通过全量冲突预检的资产逐文件合并到活树。

    Args:
        plan: :func:`_preflight_asset_merge` 返回的合并计划。

    Returns:
        None

    Raises:
        OSError: 创建目标目录、移动文件或删除暂存副本失败。

    复杂度:
        时间 O(文件数),空间 O(1)。
    """
    for source, target, exists in plan:
        if exists:
            source.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)


def _check_versioned_index_target(
    staging: Path, game_root: Path, generation: str
) -> tuple[Path, bytes]:
    """预检版本化索引目标,拒绝覆盖不同字节的既有版本。

    Args:
        staging: 含 ``index.json`` 的暂存目录。
        game_root: 游戏活树根。
        generation: 目标版本号。

    Returns:
        tuple[Path, bytes]: 活树目标路径与暂存索引字节。

    Raises:
        BuildError: 目标索引已存在但摘要不同,或路径不安全。
        OSError: 文件读取失败。

    复杂度:
        时间/空间 O(索引字节数)。
    """
    source = staging / manifest.INDEX_NAME
    target = game_root / "index" / f"{generation}.json"
    _assert_safe_game_path(game_root, target)
    payload = source.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    exists = target.exists() or target.is_symlink()
    if target.is_symlink() or (exists and not target.is_file()):
        raise BuildError(f"版本化索引目标不是普通文件: {target}")
    if exists:
        if _sha256_file(target) != digest:
            raise BuildError(f"版本化索引已存在且摘要不同,拒绝覆盖: {target}")
    return target, payload


def _install_versioned_index(staging: Path, game_root: Path, generation: str) -> Path:
    """把暂存索引以临时文件和原子替换写入活树。

    Args:
        staging: 含 ``index.json`` 的暂存目录。
        game_root: 游戏活树根。
        generation: 目标版本号。

    Returns:
        Path: 活树中的版本化索引路径。

    Raises:
        BuildError: 目标索引已存在但摘要不同,或路径不安全。
        OSError: 临时文件写入或原子替换失败。

    复杂度:
        时间/空间 O(索引字节数)。
    """
    target, payload = _check_versioned_index_target(staging, game_root, generation)
    if target.exists():
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
        raise
    return target


def _stage_derived(writer: GenerationWriter, payloads: dict[str, bytes]) -> Path:
    """把派生文件交给 writer 暂存到 ``<game>/.next/derived``。

    Args:
        writer: 当前活树写入事务。
        payloads: 已校验的相对路径到文件字节映射。

    Returns:
        Path: 最终派生目录 ``<game>/derived``。

    Raises:
        OSError: 派生暂存写入失败。
        ValueError: 派生路径不安全。

    复杂度:
        时间 O(派生文件总字节数),空间 O(单个文件大小)。
    """
    for relpath, data in payloads.items():
        writer.stage_derived(f"derived/{relpath}", data)
    return writer.game_root / "derived"


def _remove_tree(path: Path | None) -> None:
    """删除本次构建创建的目录(不存在时无操作)。

    Args:
        path: 目标目录或 ``None``。

    Returns:
        None

    复杂度:
        时间 O(目录条目数)。
    """
    if path is not None and path.exists():
        shutil.rmtree(path, ignore_errors=True)


def _build_live_tree(
    source_dir: Path,
    library_dir: Path,
    rows: list[dict[str, Any]],
    skipped: dict[str, int],
    *,
    appv: str,
    catalog_hash: str,
    generation: str | None,
    copy_only: bool,
    base_index: GenerationIndex | None = None,
) -> dict[str, Any]:
    """在持有游戏锁时合并资产、提交版本化索引并物化派生文件。

    Args:
        source_dir: 取回目录。
        library_dir: 库根目录。
        rows: 已分类的可发布资源行。
        skipped: 按资源族统计的范围外条目数。
        appv: 取回目录的应用版本。
        catalog_hash: 取回目录的 catalog SHA-256。
        generation: 指定版本号;省略时由清单分配。
        copy_only: 强制复制源文件,不尝试硬链接。
        base_index: 轻量更新时合并进来的旧代际索引;``None`` 表示全新构建。

    Returns:
        dict[str, Any]: 构建摘要。

    Raises:
        BuildError: 暂存、合并、索引或派生校验失败。
        OSError: 文件系统操作失败。
        ValueError: 版本号无效。

    复杂度:
        时间 O(源文件字节数 + 已有目标字节数 + 索引与派生文档大小),空间 O(条目数 + 单文件缓冲)。
    """
    if generation is None:
        generation = manifest.generation_id_next(library_dir, aoharu.GAME)
    if not isinstance(generation, str) or re.fullmatch(r"g\d{4,}", generation) is None:
        raise BuildError(f"代际 id 不合法: {generation!r}")
    try:
        writer = GenerationWriter(library_dir, aoharu.GAME, generation)
    except ValueError as exc:
        raise BuildError(f"代际 id 不合法: {generation!r}") from exc

    game_root = writer.game_root
    staging = library_dir / STAGING_DIR / f"{aoharu.GAME}-{generation}-{uuid.uuid4().hex}"
    staging.mkdir(parents=True)
    try:
        entries, counts = _stage_entries(rows, staging, source_dir, copy_only=copy_only)
        if base_index is not None:
            new_keys = {entry.key for entry in entries}
            carried, linked_old = _stage_existing_entries(
                base_index, game_root, staging,
                skip_keys=new_keys, copy_only=copy_only,
            )
            entries = carried + entries
            counts["linked"] += linked_old
        index = GenerationIndex(
            schema.SCHEMA,
            aoharu.GAME,
            generation,
            SourceRef(appv, catalog_hash),
            entries,
        )
        _write_index(staging, index)
        _check_staging_files(staging, index)
        report = verify_index_tree(staging, aoharu.GAME, generation, check_dependencies=False)
        if not report.ok:
            raise BuildError("暂存索引校验失败: " + "; ".join(report.failures[:10]))

        payloads = _validate_derived(aoharu.MODULE.build_derived(index, staging), index)
        asset_plan = _preflight_asset_merge(staging, game_root, index)
        _check_versioned_index_target(staging, game_root, generation)

        _merge_assets(asset_plan)
        _install_versioned_index(staging, game_root, generation)
        index = writer.write_index(index.source, index.entries)
        derived_target = _stage_derived(writer, payloads)
        writer.commit(index)
        writer.materialize_derived()
    except BaseException:
        writer.abort()
        _remove_tree(staging)
        raise

    _remove_tree(staging)
    total_bytes = sum(file.bytes for entry in entries for file in entry.files)
    catalog = json.loads((derived_target / "catalog.json").read_text(encoding="utf-8"))
    return {
        "library": str(library_dir),
        "generation": generation,
        "appv": appv,
        "entries": len(entries),
        "files": sum(len(entry.files) for entry in entries),
        "bytes": total_bytes,
        "hardlinked": counts["linked"],
        "copied": counts["copied"],
        "deduplicated": counts["deduplicated"],
        "skipped": skipped,
        "derived": {
            "path": str(derived_target),
            "bytes": sum(len(data) for data in payloads.values()),
            "totals": catalog.get("totals", {}),
        },
    }


def _active_index(library_dir: Path) -> GenerationIndex:
    """读取当前激活代际的索引(轻量更新合并的基底)。

    Args:
        library_dir: 库根目录。

    Returns:
        GenerationIndex: 已激活的索引。

    Raises:
        BuildError: 清单或索引不可读、身份不符。

    复杂度:
        时间/空间 O(索引大小)。
    """
    from core.library.layout import active_index_path

    path = active_index_path(library_dir, aoharu.GAME)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BuildError(f"读取当前索引失败: {exc}") from None
    try:
        index = GenerationIndex.from_dict(document)
    except (TypeError, ValueError, KeyError) as exc:
        raise BuildError(f"当前索引格式无效: {exc}") from None
    if index.game != aoharu.GAME:
        raise BuildError(f"当前索引属于 {index.game},不是 {aoharu.GAME}")
    return index


def build_library(
    source: str | Path,
    library: str | Path,
    *,
    generation: str | None = None,
    copy_only: bool = False,
    merge: bool = False,
    skip_if_unchanged: bool = False,
) -> dict[str, Any]:
    """构建并发布一个 Aoharu 活树版本。

    Args:
        source: 取回目录(``tools.aoharu_fetch_cg`` 的 ``--out``)。
        library: 库根目录。
        generation: 目标代际 id;省略时取下一号。
        copy_only: 强制复制,不建硬链接。
        merge: ``True`` 时把当前激活代际的条目合并进新代际;轻量更新只取回
            少量资源时用它保留完整场景与卡片。
        skip_if_unchanged: ``True`` 时，若取回源的 appv 与 catalog 摘要都与当前
            激活索引一致，且快速校验（存在与字节数）通过，直接返回现有代际，
            不重建资产与派生文档；校验失败或读不到现有索引时照常建库。

    Returns:
        dict[str, Any]: 构建摘要(代际、条目数、字节数、链接计数、派生总量、跳过族)。

    Raises:
        BuildError: 前提不满足或校验失败。
        CollectionInProgressError: 同一游戏已有采集或写入任务。
        OSError: 落盘失败。

    复杂度:
        时间 O(源文件总字节数 + 索引与派生文档大小),空间 O(条目数 + 单文件缓冲)。
    """
    source_dir = Path(source)
    library_dir = Path(library)
    source_manifest = _read_source_manifest(source_dir)
    appv = source_manifest.get("appv")
    catalog_hash = source_manifest.get("catalog_sha256")
    if not isinstance(appv, str) or not appv:
        raise BuildError("取回清单缺少 appv")
    if not isinstance(catalog_hash, str) or re.fullmatch(r"[a-f0-9]{64}", catalog_hash) is None:
        raise BuildError("取回清单缺少合法的 catalog_sha256")

    records = load_records(source_dir)
    rows, skipped = plan_rows(records)
    scenes = [row for row in rows if row["kind"] == "anim" and row["role"] == "video"]
    if not scenes and not merge:
        raise BuildError("取回目录没有场景片段;场景档案至少需要一段视频")
    library_dir.mkdir(parents=True, exist_ok=True)
    with game_collection_lock(library_dir, aoharu.GAME):
        base_index = _active_index(library_dir) if merge else None
        if skip_if_unchanged and base_index is None:
            try:
                base_index = _active_index(library_dir)
            except (BuildError, OSError, ValueError):
                base_index = None
        if (
            skip_if_unchanged
            and base_index is not None
            and base_index.source.asset_version == appv
            and base_index.source.catalog_hash == catalog_hash
            and verify_generation(
                library_dir,
                aoharu.GAME,
                base_index.generation,
                full=False,
                index=base_index,
            ).ok
        ):
            return {
                "library": str(library_dir),
                "generation": base_index.generation,
                "appv": appv,
                "entries": len(base_index.entries),
                "files": sum(len(entry.files) for entry in base_index.entries),
                "bytes": sum(file.bytes for entry in base_index.entries for file in entry.files),
                "hardlinked": 0,
                "copied": 0,
                "deduplicated": 0,
                "skipped": skipped,
                "unchanged": True,
                "derived": {
                    "path": str(library_dir / aoharu.GAME / "derived"),
                    "bytes": 0,
                    "totals": {},
                },
            }

        return _build_live_tree(
            source_dir,
            library_dir,
            rows,
            skipped,
            appv=appv,
            catalog_hash=catalog_hash,
            generation=generation,
            copy_only=copy_only,
            base_index=base_index if merge else None,
        )


def main(argv: list[str] | None = None) -> int:
    """命令行入口。

    Args:
        argv: 参数列表;``None`` 时读取 ``sys.argv[1:]``。

    Returns:
        int: 0 成功,1 前提或校验失败,2 参数错误。

    复杂度:
        时间 O(源文件总字节数),空间 O(条目数)。
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path,
                        default=Path("data/cache/aoharu/library-appv111"))
    parser.add_argument("--library", type=Path,
                        default=Path("data/tmp/aoharu-library"))
    parser.add_argument("--generation", help="目标代际 id(默认 g0001 起的下一号)")
    parser.add_argument("--copy", action="store_true", help="强制复制,不建硬链接")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划,不落盘")
    args = parser.parse_args(argv)

    try:
        if args.dry_run:
            source_dir = args.source
            source_manifest = _read_source_manifest(source_dir)
            records = load_records(source_dir)
            rows, skipped = plan_rows(records)
            print(json.dumps({
                "appv": source_manifest.get("appv"),
                "records": len(records),
                "publishable": len(rows),
                "scenes": len({row["group"] for row in rows if row["role"] == "video"}),
                "segments": sum(1 for row in rows if row["role"] == "video"),
                "bytes": sum((source_dir / row["file"]).stat().st_size for row in rows),
                "skipped": skipped,
            }, ensure_ascii=False, indent=2))
            return 0
        summary = build_library(
            args.source, args.library, generation=args.generation, copy_only=args.copy
        )
    except (BuildError, CollectionInProgressError, FileExistsError, OSError) as exc:
        print(f"构建失败: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
