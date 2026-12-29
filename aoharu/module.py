# -*- coding: utf-8 -*-
"""Aoharu 的 :class:`~core.module.GameModule` 实现。

本期正式观看层包含「场景档案」、「卡片画廊」与「スチル」:每段场景由按序号排列的
若干 MP4 片段(常见三段,新场景可到四段)、两个固定语音、一个缩略图与图标,以及
``h_episode.csv`` 里的场景设定组成;
卡片与スチル各自是原图加缩略图。模块因此声明
``scene / scene-thumb / scene-icon / card / card-thumb / photo / photo-thumb /
voice-adult / voice-normal / text-master / text-gametext`` 十一类资源。

实现边界:

- ``convert`` / ``build_story`` / ``native_ui`` 显式抛 ``NotImplementedError``;
  Aoharu 的 bundle 导出由 :meth:`export_bundle` 完成(视频角色不在通用导出器的
  白名单里),不伪装成已接入通用转换协议。
- ``build_derived`` 只从代际索引与代际内文件生成目录文档;它不下载、不访问网络。
- 独立构建入口 ``tools/aoharu_build_library.py`` 复用本模块的 ``classify`` /
  ``build_derived``,把取回工具的输出硬链接成正式代际。
"""

from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

from core.catalog.addressables import Catalog
from core.jsonutil import compact_json_bytes
from core.module import BundleRef, Ctx, DownloadPlan, PlanEntry

from . import classify as classify_keys
from . import parse as parse_text

#: 游戏 id;观看层、代际目录与派生目录都使用它。
GAME = "aoharu"
#: 派生目录的来源模式;与 ``collector.pipeline`` 的严格身份口径一致。
SOURCE_MODE = "offline_snapshot"
#: 默认资源版本目录。
DEFAULT_APPV = "appv111"
#: 官方 ContentAssets catalog 的公开地址(只读,不带凭据)。
CONTENT_CATALOG_URL = (
    "https://asset.ao-kano.com/addressable-assets/{appv}/ContentAssets/WebGL/"
    "catalog_{appv}.json"
)
#: 一段场景至少应有的片段数;用于在派生目录里报告缺段,实际段数超过它时按最大序号顺延。
SEGMENTS_PER_SCENE = 3

#: 代际索引里 ``h_episode.csv`` 的文件名。
H_EPISODE_NAME = "h_episode.csv"
#: 固定台词表:官方新增角色的显示名来源。
FIXED_TALK_NAME = "fixed_talk.csv"

_SCENE_ORDER_RE = re.compile(r"\d+")


def _generation_identity(index: Any, source_mode: str) -> dict[str, Any]:
    """从代际索引取出派生文档需要的身份字段并校验。

    Args:
        index: ``core.library.schema.GenerationIndex``(或同形对象)。
        source_mode: 来源模式。

    Returns:
        dict[str, Any]: ``{schema, game, generation, source, source_mode}``。

    Raises:
        ValueError: 身份字段缺失或来源摘要不合法。

    复杂度:
        时间/空间 O(1)。
    """
    schema = getattr(index, "schema", None)
    game = getattr(index, "game", None)
    generation = getattr(index, "generation", None)
    source = getattr(index, "source", None)
    source_doc = source.to_dict() if callable(getattr(source, "to_dict", None)) else source
    if game != GAME or schema != 1 or not isinstance(generation, str) or not generation:
        raise ValueError("Aoharu 派生数据缺少有效的 generation 身份")
    if not isinstance(source_doc, Mapping):
        raise ValueError("Aoharu 派生数据缺少 source 身份")
    asset_version = source_doc.get("asset_version")
    catalog_hash = source_doc.get("catalog_hash")
    if not isinstance(asset_version, str) or not asset_version:
        raise ValueError("Aoharu 派生数据缺少 source.asset_version")
    if not isinstance(catalog_hash, str) or re.fullmatch(r"[a-f0-9]{64}", catalog_hash) is None:
        raise ValueError("Aoharu 派生数据 source.catalog_hash 必须是 64 位小写 SHA-256")
    return {
        "schema": schema,
        "game": game,
        "generation": generation,
        "source": {"asset_version": asset_version, "catalog_hash": catalog_hash},
        "source_mode": source_mode,
    }


def _entry_files(entry: Any) -> list[Any]:
    """取条目文件列表;没有文件时返回空列表。

    Args:
        entry: 索引条目。

    Returns:
        list: 文件记录列表。

    复杂度:
        时间/空间 O(文件数)。
    """
    files = getattr(entry, "files", None) or []
    return list(files)


def _sort_key(value: str) -> tuple[int, str]:
    """按「长度、字典序」排序场景、语音或卡片 ID,避免字符串序错位。

    Args:
        value: 场景、语音或卡片 ID。

    Returns:
        tuple[int, str]: 排序键。

    复杂度:
        时间/空间 O(len(value))。
    """
    return (len(value), value) if _SCENE_ORDER_RE.fullmatch(value) else (10 ** 6, value)


def _json_bytes(value: Any) -> bytes:
    """把派生对象编码成紧凑 UTF-8 JSON(与 DOTABYSS 派生文档同口径)。

    Args:
        value: 可序列化对象。

    Returns:
        bytes: 末尾带换行的 UTF-8 字节。

    复杂度:
        时间/空间 O(序列化大小)。
    """
    return compact_json_bytes(value)


class AoharuModule:
    """面向采集器与观看层的 Aoharu 离线模块。"""

    game_id = GAME
    source_mode = SOURCE_MODE

    def __init__(
        self,
        *,
        catalog_bytes: bytes | None = None,
        asset_version: str = DEFAULT_APPV,
        cdn_base: str = "",
    ) -> None:
        """保存 catalog 快照身份与可选 CDN 根。

        Args:
            catalog_bytes: ContentAssets catalog 的原始 JSON 字节;未加载为 ``None``。
            asset_version: 资源版本目录(如 ``appv111``)。
            cdn_base: bundle 目录 URL;空串表示离线快照,不生成可下载地址。

        复杂度:
            时间/空间 O(1)。
        """
        self.catalog_bytes = catalog_bytes
        self.asset_version = asset_version
        self.cdn_base = cdn_base.rstrip("/") + "/" if cdn_base else ""
        self._parsed_catalog: Catalog | None = None

    @staticmethod
    def validate_update_selection(raw: Any) -> dict[str, list[str]]:
        """校验批量更新的角色与分类选择。

        与任务执行阶段按当前目录核对角色是否存在分开：这里只校验结构、去重与
        分类白名单，目录相关的拒绝留给 ``run_update_task``。

        Args:
            raw: 原始 ``selection``，必须是 ``{characters, categories}``。

        Returns:
            dict[str, list[str]]: 去重并保持首次出现顺序的选择。

        Raises:
            ValueError: 结构、角色 id 或分类不合法。
        """
        if not isinstance(raw, dict):
            raise ValueError("batch 更新必须提供 selection 对象")
        if set(raw) != {"characters", "categories"}:
            raise ValueError("selection 的键必须正好是 characters 和 categories")
        characters = AoharuModule._unique_nonempty_strings(
            raw["characters"], "selection.characters"
        )
        categories = AoharuModule._unique_nonempty_strings(
            raw["categories"], "selection.categories"
        )
        invalid = [item for item in categories if item not in {"story", "card", "photo"}]
        if invalid:
            raise ValueError("selection.categories 只能包含 story/card/photo")
        return {"characters": characters, "categories": categories}

    @staticmethod
    def _unique_nonempty_strings(value: Any, label: str) -> list[str]:
        """校验非空字符串数组并按首次出现去重。"""
        if not isinstance(value, list) or not value:
            raise ValueError(f"{label} 必须是非空字符串列表")
        if any(not isinstance(item, str) or not item for item in value):
            raise ValueError(f"{label} 必须是非空字符串列表")
        return list(dict.fromkeys(value))

    @staticmethod
    def validate_delete_selection(
        delete_characters: Any, delete_stories: Any
    ) -> dict[str, list[str]]:
        """校验资源删除的角色键与场景 ID 选择。

        Args:
            delete_characters: 角色 slug 列表；可以为空。
            delete_stories: 10 位场景 ID 列表；可以为空。

        Returns:
            dict[str, list[str]]: ``{characters, stories}``，已去重。

        Raises:
            ValueError: 两边都为空、元素不是非空字符串、按 ``unassigned``
                删除，或场景 ID 不是 10 位数字。
        """
        from .deletion import validate_delete_selection

        return validate_delete_selection(delete_characters, delete_stories)

    def plan_delete(
        self,
        delete_characters: Any,
        delete_stories: Any,
        index: Any,
        catalog: Any,
        overlay: Any,
        *,
        generation_root: str | Path | None = None,
    ) -> dict[str, list[str]]:
        """把角色与场景选择展开成索引 key 与派生目录过滤计划。

        Args:
            delete_characters: 角色 slug 列表。
            delete_stories: 10 位场景 ID 列表。
            index: 当前代际索引。
            catalog: 当前 ``derived/catalog.json`` 内容。
            overlay: 当前增量观看清单；没有时为 ``None``。
            generation_root: 代际根目录；计划不使用盘上文件，仅为契约对齐保留。

        Returns:
            dict[str, list[str]]: ``{keys, story_keys, character_ids, art_ids}``。

        Raises:
            ValueError: 选择不合法、没有匹配到内容，或该选择会删空全部角色。
        """
        from .deletion import plan_delete

        return plan_delete(
            delete_characters,
            delete_stories,
            index,
            catalog,
            overlay,
            generation_root=generation_root,
        )

    @staticmethod
    def filter_delete_artifacts(payloads: Any, plan: Any) -> dict[str, bytes]:
        """按删除计划摘掉 ``catalog.json`` 里的行并重算统计。

        Args:
            payloads: 重建派生目录得到的 ``{相对路径: bytes}`` 映射。
            plan: :meth:`plan_delete` 的返回值。

        Returns:
            dict[str, bytes]: 至少含 ``catalog.json`` 的非空映射。

        Raises:
            ValueError: 映射、``catalog.json`` 或计划字段无效。
        """
        from .deletion import filter_delete_artifacts

        return filter_delete_artifacts(payloads, plan)

    @staticmethod
    def filter_delete_overlay(document: Any, plan: Any) -> Any:
        """按删除计划过滤增量观看清单的条目。

        Args:
            document: 当前 ``derived/view/overlay.json`` 内容。
            plan: :meth:`plan_delete` 的返回值。

        Returns:
            dict[str, Any] | None: 过滤后的文档；条目全空为 ``None``；文档结构
            不符时原样返回。
        """
        from .deletion import filter_delete_overlay

        return filter_delete_overlay(document, plan)

    @staticmethod
    def import_profile() -> Any:
        """返回 Aoharu 的资源包导入契约。"""
        from core.library.import_profile import ImportProfile

        from .import_package import CATEGORIES, GAME

        return ImportProfile(
            game=GAME,
            categories=CATEGORIES,
            story_groups=(),
            supports_ui=False,
            package_files=(("catalog", "derived/catalog.json"),),
            view_shards=False,
        )

    @staticmethod
    def import_load(reader: Any, index: Any, catalog: Any) -> Any:
        """校验包内 Aoharu 目录。"""
        from .import_package import load

        return load(reader, index, catalog)

    @staticmethod
    def import_scan(reader: Any, index: Any, docs: Any) -> dict[str, Any]:
        """扫描包内角色与三类资源数量。"""
        from .import_package import scan

        return scan(index, docs["catalog"])

    @staticmethod
    def import_select(
        reader: Any,
        index: Any,
        docs: Any,
        selection: Any,
        story_groups: Any,
        ui: bool,
    ) -> Any:
        """按角色与分类展开 Aoharu 索引条目。"""
        from .import_package import select

        return select(reader, index, docs, selection, story_groups)

    @staticmethod
    def import_derive(
        final_index: Any,
        docs: Any,
        local_index: Any,
        local_docs: Any,
        selection: Any,
        staged_paths: Any,
        library_root: Path,
        generation: str,
        source: Any,
    ) -> dict[str, bytes]:
        """按最终索引重建 Aoharu catalog。"""
        from .import_package import derived

        return derived(
            final_index,
            docs,
            local_docs,
            selection,
            staged_paths,
            library_root,
            generation,
            source,
        )

    @classmethod
    def load_snapshot(
        cls, catalog_path: str | Path, asset_version: str = DEFAULT_APPV, cdn_base: str = ""
    ) -> "AoharuModule":
        """从本机 catalog 文件建立快照模块。

        Args:
            catalog_path: ``catalog_<appv>.json`` 的路径。
            asset_version: 资源版本目录。
            cdn_base: 可选 bundle 目录 URL。

        Returns:
            AoharuModule: 已加载 catalog 字节的模块。

        Raises:
            OSError: 文件不可读。

        复杂度:
            时间/空间 O(catalog 字节数)。
        """
        raw = Path(catalog_path).read_bytes()
        return cls(catalog_bytes=raw, asset_version=asset_version, cdn_base=cdn_base)

    def discover(self, ctx: Ctx) -> dict[str, str]:
        """返回资源版本与只读 catalog 地址。

        Args:
            ctx: 采集上下文;``main_bytes`` 提供时优先使用它。

        Returns:
            dict[str, str]: ``{asset_version, catalog_url}``。

        Raises:
            RuntimeError: 既没有上下文清单,也没有已加载的 catalog 快照。

        复杂度:
            时间/空间 O(catalog 字节数)(仅在需要计算摘要时)。
        """
        raw = ctx.main_bytes if ctx.main_bytes is not None else self.catalog_bytes
        if raw is None:
            raise RuntimeError("Aoharu 未加载 catalog;请提供 ContentAssets catalog 快照")
        digest = hashlib.sha256(raw).hexdigest()
        if self.cdn_base:
            url = CONTENT_CATALOG_URL.format(appv=self.asset_version)
        else:
            url = f"offline-snapshot://{self.asset_version}/{digest}"
        return {"asset_version": self.asset_version, "catalog_url": url}

    @staticmethod
    def parse_catalog(raw: bytes) -> Catalog:
        """解析 Addressables catalog 字节。

        Args:
            raw: catalog JSON 原始字节。

        Returns:
            Catalog: 已解析清单。

        Raises:
            ValueError: 清单结构不合法。

        复杂度:
            时间/空间 O(catalog 字节数)。
        """
        return Catalog(raw, f"{GAME}-content")

    def classify(self, key: str) -> dict[str, Any] | None:
        """按资源键给出库分类;不认识的键返回 ``None``。

        Args:
            key: Addressables location key。

        Returns:
            dict[str, Any] | None: 分类结果。

        复杂度:
            时间 O(len(key))。
        """
        return classify_keys.classify(key)

    def known_sections(self) -> set[str]:
        """返回本模块明确处理的资源段名。

        Returns:
            set[str]: 段名集合。

        复杂度:
            时间/空间 O(1)。
        """
        return {"scene", "scene-thumb", "scene-icon", "card", "card-thumb",
                "photo", "photo-thumb",
                "voice-adult", "voice-normal", "text-master", "text-gametext"}

    def _catalog(self, catalog: Any = None) -> Catalog:
        """取传入清单或已加载快照。

        Args:
            catalog: 调用方传入的清单;``None`` 时回退到快照。

        Returns:
            Catalog: 清单对象。

        Raises:
            ValueError: 两次都没有可用清单。

        复杂度:
            时间/空间 O(1)。
        """
        if catalog is not None:
            return catalog
        if self._parsed_catalog is None:
            if self.catalog_bytes is None:
                raise ValueError("Aoharu catalog 尚未加载")
            self._parsed_catalog = self.parse_catalog(self.catalog_bytes)
        return self._parsed_catalog

    def plan_dependencies(self, catalog: Any = None) -> DownloadPlan:
        """为已分类资源建立下载计划。

        一个 catalog 实例只对应一套 bundle 目录;ContentAssets 与
        ApplicationAssets 必须分别调用。未分类键不进入计划。

        Args:
            catalog: 已解析清单;省略时使用快照。

        Returns:
            DownloadPlan: 计划条目列表。

        Raises:
            ValueError: 没有可用清单。

        复杂度:
            时间 O(资源键数),空间 O(计划条目数)。
        """
        current = self._catalog(catalog)
        entries: list[PlanEntry] = []
        for key, bundle in sorted(current.key_to_bundle().items()):
            classification = self.classify(key)
            if classification is None:
                continue
            reference = BundleRef(
                name=bundle,
                url=self.cdn_base + bundle if self.cdn_base else "",
                bytes=0,
                sha256="",
            )
            entries.append(
                PlanEntry(
                    key=key,
                    kind=classification["kind"],
                    section=classification["section"],
                    group=classification["group"],
                    role=classification["role"],
                    tags=list(classification["tags"]),
                    bundle_refs=[reference],
                    depends_on=[],
                    closure_issues=[],
                )
            )
        return DownloadPlan(entries)

    def export_bundle(self, raw: bytes, entries: list[dict[str, Any]]) -> Any:
        """按 Aoharu 的资源形态导出 bundle 字节。

        通用导出器只认 texture / atlas / skel / audio / text;场景角色是
        ``video``(MP4 存在 TextAsset 里),必须在这里单独取。其余角色交给
        :func:`collector.unity.export_entries`。

        Args:
            raw: 已校验的 bundle 字节。
            entries: 该 bundle 的条目,每项至少含 ``key`` 与 ``role``。

        Returns:
            collector.unity.ExportResult: 与通用导出器同结构的结果。

        Raises:
            RuntimeError: bundle 里的 MP4 数量与视频条目数不一致。

        复杂度:
            时间 O(bundle 字节数),空间 O(单个导出文件大小)。
        """
        from collector.unity import EXPORTABLE_ROLES, ExportResult, export_entries

        videos = [entry for entry in entries if entry.get("role") == "video"]
        others = [entry for entry in entries if entry.get("role") in EXPORTABLE_ROLES]
        result = export_entries(raw, others) if others else ExportResult()
        result.not_exportable.extend(
            str(entry.get("key"))
            for entry in entries
            if entry.get("role") not in EXPORTABLE_ROLES and entry.get("role") != "video"
        )
        if not videos:
            return result

        try:
            blobs = self._mp4_blobs(raw)
        except Exception as exc:  # noqa: BLE001 - 整包读取失败要按条目报告
            result.failures.extend(f"{entry['key']}: 读取失败:{exc!r}" for entry in videos)
            return result
        if len(blobs) != len(videos):
            result.failures.extend(
                f"{entry['key']}: 期望 1 个 MP4,包里找到 {len(blobs)} 个"
                for entry in videos
            )
            return result
        for entry, blob in zip(videos, blobs):
            stem = str(entry["key"]).rsplit("/", 1)[-1].split(".", 1)[0]
            result.files.append((str(entry["key"]), "video", stem + ".mp4", blob))
        return result

    @staticmethod
    def _mp4_blobs(raw: bytes) -> list[bytes]:
        """从 bundle 的 TextAsset 里取出所有 MP4 容器字节。

        Args:
            raw: bundle 字节。

        Returns:
            list[bytes]: 以 ``ftyp`` 为容器标识的 TextAsset 内容。

        Raises:
            RuntimeError: UnityPy 解析失败。

        复杂度:
            时间 O(bundle 字节数),空间 O(视频字节数)。
        """
        import UnityPy

        blobs: list[bytes] = []
        try:
            environment = UnityPy.load(io.BytesIO(raw))
        except Exception as exc:  # noqa: BLE001 - 统一转成 RuntimeError 供上层记账
            raise RuntimeError(f"UnityPy 解析失败:{exc!r}") from exc
        for obj in environment.objects:
            if obj.type.name != "TextAsset":
                continue
            script = obj.read().m_Script
            data = script.encode("utf-8", "surrogateescape") if isinstance(script, str) else bytes(script)
            if len(data) >= 8 and data[4:8] == b"ftyp":
                blobs.append(data)
        return blobs

    def convert(self, bundle_ref: BundleRef, out: Path) -> list[Any]:
        """显式标记通用转换协议未接入。

        Args:
            bundle_ref: 包引用(未使用)。
            out: 导出目录(未使用)。

        Raises:
            NotImplementedError: 恒抛出;bundle 导出请用 :meth:`export_bundle`。
        """
        del bundle_ref, out
        raise NotImplementedError("Aoharu convert 未接入 collector 的通用导出协议;请使用 export_bundle")

    def build_story(self, script_asset: Any) -> Any:
        """显式标记通用剧情协议未接入。

        Args:
            script_asset: 剧情脚本(未使用)。

        Raises:
            NotImplementedError: 恒抛出;Aoharu 没有可编译的剧情脚本。
        """
        del script_asset
        raise NotImplementedError("Aoharu build_story 未接入;本模块只导出场景档案")

    def native_ui(self) -> Any:
        """显式标记原生 UI 规格未实现。

        Raises:
            NotImplementedError: 恒抛出;Aoharu 不声明游戏内原生 UI。
        """
        raise NotImplementedError("Aoharu 原生 UI 尚未实现")

    def build_derived(self, index: Any, generation_root: str | Path) -> dict[str, bytes]:
        """从代际索引生成场景档案与卡片目录 ``catalog.json``。

        只读取索引与代际内文件,不访问网络、不修改素材。``h_episode.csv`` 必须
        在本代际里,否则整份派生数据拒绝生成 —— 没有场景设定的画廊会把 ID
        当作标题,不如直接报缺件。

        Args:
            index: 代际索引。
            generation_root: 代际根目录(暂存或已发布)。

        Returns:
            dict[str, bytes]: ``{"catalog.json": 字节}``。

        Raises:
            ValueError: 身份字段不合法、缺 ``h_episode.csv``、同组封面或卡片重复、
                或片段序号重复。

        复杂度:
            时间 O(条目数 + CSV 字节 + 输出大小),空间同阶。
        """
        identity = _generation_identity(index, self.source_mode)
        root = Path(generation_root)
        entries = list(getattr(index, "entries", []))
        segments: dict[str, dict[int, str]] = {}
        thumbs: dict[str, str] = {}
        icons: dict[str, str] = {}
        cards: dict[str, dict[str, Any]] = {}
        seen_card_sections: set[tuple[str, str]] = set()
        photos: dict[str, dict[str, Any]] = {}
        seen_photo_sections: set[tuple[str, str]] = set()
        voices: list[dict[str, Any]] = []
        episode_text: str | None = None
        fixed_talk_text: str | None = None

        for entry in entries:
            classification = self.classify(entry.key)
            if classification is None:
                continue
            files = _entry_files(entry)
            section = classification["section"]
            if section in {"card", "card-thumb"}:
                identifier = classification["group"]
                if (identifier, section) in seen_card_sections:
                    label = "卡片原图" if section == "card" else "卡片缩略图"
                    raise ValueError(f"{label}重复: {identifier}")
                seen_card_sections.add((identifier, section))
                card = cards.setdefault(identifier, {
                    "full": None,
                    "thumb": None,
                    "bytes": None,
                    "thumb_bytes": None,
                })
                if files:
                    file = files[0]
                    path_field = "full" if section == "card" else "thumb"
                    bytes_field = "bytes" if section == "card" else "thumb_bytes"
                    card[path_field] = getattr(file, "path", None)
                    card[bytes_field] = getattr(file, "bytes", None)
                continue
            if section in {"photo", "photo-thumb"}:
                identifier = entry.key.rsplit("/", 1)[-1].split(".", 1)[0]
                if (identifier, section) in seen_photo_sections:
                    label = "スチル原图" if section == "photo" else "スチル缩略图"
                    raise ValueError(f"{label}重复: {identifier}")
                seen_photo_sections.add((identifier, section))
                photo = photos.setdefault(identifier, {
                    "full": None,
                    "thumb": None,
                    "bytes": None,
                    "thumb_bytes": None,
                })
                if files:
                    file = files[0]
                    path_field = "full" if section == "photo" else "thumb"
                    bytes_field = "bytes" if section == "photo" else "thumb_bytes"
                    photo[path_field] = getattr(file, "path", None)
                    photo[bytes_field] = getattr(file, "bytes", None)
                continue
            if not files:
                continue
            path = files[0].path
            if section == "scene":
                parts = classify_keys.scene_parts(entry.key)
                if parts is None:
                    continue
                scene_id, number = parts
                slot = segments.setdefault(scene_id, {})
                if number in slot:
                    raise ValueError(f"场景片段序号重复: {scene_id} 第 {number} 段")
                slot[number] = path
            elif section == "scene-thumb":
                scene_id = classification["group"]
                if scene_id in thumbs:
                    raise ValueError(f"场景封面重复: {scene_id}")
                thumbs[scene_id] = path
            elif section == "scene-icon":
                scene_id = classification["group"]
                if scene_id in icons:
                    raise ValueError(f"场景图标重复: {scene_id}")
                icons[scene_id] = path
            elif section.startswith("voice-"):
                identifier = classify_keys.voice_id(entry.key)
                if identifier is None:
                    continue
                voices.append({
                    "id": identifier,
                    "family": classify_keys.voice_family(entry.key),
                    "file": path,
                })
            elif entry.key.rsplit("/", 1)[-1] == H_EPISODE_NAME:
                episode_path = root / path
                if not episode_path.is_file():
                    raise ValueError(f"索引登记了 {H_EPISODE_NAME},但代际内没有该文件: {path}")
                episode_text = episode_path.read_text(encoding="utf-8-sig")
            elif entry.key.rsplit("/", 1)[-1] == FIXED_TALK_NAME:
                talk_path = root / path
                if talk_path.is_file():
                    fixed_talk_text = talk_path.read_text(encoding="utf-8-sig")

        if episode_text is None:
            raise ValueError(f"本代际缺少 {H_EPISODE_NAME};无法生成场景设定")

        # 代码内置角色表落后于官方新增角色时，用本代的固定台词表补显示名。
        character_names = (
            parse_text.parse_character_names(fixed_talk_text)
            if fixed_talk_text else {}
        )
        metadata = parse_text.parse_h_episode(episode_text)
        # 索引登记了卡片但一张图都没导出时按缺口处理:不写进目录,避免观看层
        # 因为一个空条目把整份派生目录判成坏数据。
        # 同一代 h_episode 中场景 ID 的前四位可补充静态角色映射。只接受无歧义
        # 的前缀，且仅在静态表没有结果时使用，避免把冲突映射到任一角色。
        metadata_prefix_candidates: dict[str, set[str]] = {}
        for scene_id, meta in metadata.items():
            character = meta.get("character")
            if isinstance(scene_id, str) and len(scene_id) >= 4 and character:
                metadata_prefix_candidates.setdefault(scene_id[:4], set()).add(character)
        metadata_prefix_characters = {
            prefix: next(iter(characters_for_prefix))
            for prefix, characters_for_prefix in metadata_prefix_candidates.items()
            if len(characters_for_prefix) == 1
        }

        def asset_character(identifier: str) -> str | None:
            return (
                parse_text.card_character(identifier)
                or metadata_prefix_characters.get(identifier[:4])
            )

        card_catalog = [
            {
                "id": identifier,
                "character": asset_character(identifier),
                "full": cards[identifier]["full"],
                "thumb": cards[identifier]["thumb"],
                "bytes": cards[identifier]["bytes"],
                "thumb_bytes": cards[identifier]["thumb_bytes"],
            }
            for identifier in sorted(cards, key=_sort_key)
            if cards[identifier]["full"] or cards[identifier]["thumb"]
        ]
        # スチル与卡片一样,一张图都没有的条目跳过。
        photo_catalog = [
            {
                "id": identifier,
                "card": identifier[:9],
                "character": asset_character(identifier),
                "full": photos[identifier]["full"],
                "thumb": photos[identifier]["thumb"],
                "bytes": photos[identifier]["bytes"],
                "thumb_bytes": photos[identifier]["thumb_bytes"],
            }
            for identifier in sorted(photos, key=_sort_key)
            if photos[identifier]["full"] or photos[identifier]["thumb"]
        ]
        scenes: list[dict[str, Any]] = []
        for scene_id in sorted(set(segments) | set(metadata), key=_sort_key):
            slot = segments.get(scene_id, {})
            meta = metadata.get(scene_id, {})
            character = meta.get("character") or parse_text.UNASSIGNED
            ordered = sorted(slot)
            highest = max(SEGMENTS_PER_SCENE, ordered[-1] if ordered else 0)
            scenes.append({
                "id": scene_id,
                "character": character,
                "title": meta.get("title") or scene_id,
                "situation": meta.get("situation"),
                "logline": meta.get("logline"),
                "act": meta.get("act"),
                "finish": meta.get("finish"),
                "segments": [{"n": number, "file": slot[number]} for number in ordered],
                "missing_segments": [
                    number for number in range(1, highest + 1)
                    if number not in slot
                ],
                "thumb": thumbs.get(scene_id),
                "icon": icons.get(scene_id),
                "voice1": self._voice_ref(voices, meta.get("voice1")),
                "voice2": self._voice_ref(voices, meta.get("voice2")),
            })

        # 档案序号:按角色分组、组内按资源 ID 排序后的位置。它不是解锁顺序,
        # 只是「这一组里第几段」,页面必须按这个口径标注。
        by_character: dict[str, list[dict[str, Any]]] = {}
        for scene in scenes:
            by_character.setdefault(scene["character"], []).append(scene)
        for grouped in by_character.values():
            for position, scene in enumerate(grouped, start=1):
                scene["archive_index"] = position
                scene["archive_total"] = len(grouped)

        character_roles = set(by_character)
        character_roles.update(
            card["character"] for card in card_catalog if card["character"]
        )
        character_roles.update(
            photo["character"] for photo in photo_catalog if photo["character"]
        )
        character_roles.update(
            meta["character"] for meta in metadata.values() if meta.get("character")
        )
        character_keys = [
            key for key in parse_text.CHARACTER_ORDER if key in character_roles
        ]
        character_keys.extend(sorted(character_roles - set(character_keys)))
        characters = [
            {
                "key": key,
                "name": parse_text.character_name(key, character_names),
                "order": position,
                "scene_count": len(by_character.get(key, [])),
            }
            for position, key in enumerate(
                character_keys, start=1
            )
        ]

        referenced = {
            voice["id"]
            for scene in scenes
            for voice in (scene["voice1"], scene["voice2"])
            if voice is not None
        }
        resolved = {
            voice_id
            for voice_id in referenced
            if parse_text.resolve_voice(voices, voice_id) is not None
        }
        catalog_doc = {
            **identity,
            "order": "archive",
            "characters": characters,
            "scenes": scenes,
            "cards": card_catalog,
            "photos": photo_catalog,
            "totals": {
                "characters": len(characters),
                "scenes": len(scenes),
                "segments": sum(len(scene["segments"]) for scene in scenes),
                "voices": len(referenced),
                "voices_resolved": len(resolved),
                "scenes_missing_segments": sum(
                    1 for scene in scenes if scene["missing_segments"]
                ),
                "scenes_missing_thumb": sum(1 for scene in scenes if scene["thumb"] is None),
                "scenes_missing_icon": sum(1 for scene in scenes if scene["icon"] is None),
                "cards": len(card_catalog),
                "cards_missing_thumb": sum(
                    1 for card in card_catalog if card["thumb"] is None
                ),
                "photos": len(photo_catalog),
                "photos_missing_thumb": sum(
                    1 for photo in photo_catalog if photo["thumb"] is None
                ),
            },
        }
        return {"catalog.json": _json_bytes(catalog_doc)}

    @staticmethod
    def _voice_ref(voices: Iterable[dict[str, Any]], identifier: str | None) -> dict[str, Any] | None:
        """把场景语音标签解析成派生目录里的引用对象。

        Args:
            voices: 全部语音记录。
            identifier: 语音 ID;缺标签时为 ``None``。

        Returns:
            dict[str, Any] | None: ``{id, family, file}``;缺标签为 ``None``;
            有标签但没有文件时 ``file`` 为 ``None``(页面据此禁用按钮)。

        复杂度:
            时间 O(语音条数)。
        """
        if not identifier:
            return None
        found = parse_text.resolve_voice(voices, identifier)
        return {
            "id": identifier,
            "family": found["family"] if found else None,
            "file": found["file"] if found else None,
        }


def run_update_task(*args: Any, **kwargs: Any) -> Any:
    """把网页更新任务交给 :mod:`games.aoharu.tasks`,首次调用时才导入。

    延迟导入避免更新检查先载入 ``aoharu.tools.aoharu_update`` 时,
    经过本模块反向导入 ``tasks`` 形成循环。
    """
    from .tasks import run_update_task as _run_update_task

    return _run_update_task(*args, **kwargs)


#: ``games/index.json`` 的注册入口。
MODULE = AoharuModule()
MODULE.run_update_task = run_update_task
