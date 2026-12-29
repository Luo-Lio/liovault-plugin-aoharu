"""Aoharu 资源包的扫描、选择与 ``catalog.json`` 重建。

Aoharu 的三类资源（剧情、卡片、スチル）都能按角色归属，但索引按资源 ID
分组，不按角色分组：角色的归属只存在于 ``derived/catalog.json``。因此这里
用目录里的文件路径反查索引条目，再按角色与分类展开。

场景目录只有在代际内含 ``h_episode.csv`` 时才能生成，导入始终保留
``text-master`` 与 ``text-gametext`` 条目，否则下次重建目录会失败。

スチル里有一小部分没有角色归属（``character: null``），按角色导入时不会被
选中；扫描结果会给一条提示。
"""

from __future__ import annotations

from typing import Any

from core.jsonutil import indented_json_bytes
from core.library.schema import GenerationIndex, IndexEntry, SourceRef
from tools.import_common import PackageError, PackageReader, merge_catalog_rows

GAME = "aoharu"
CATEGORIES = ("story", "card", "photo")
#: 每段场景至少三个片段；与 ``games/aoharu/module.py`` 的口径一致，超出时按最大序号顺延。
SEGMENTS_PER_SCENE = 3
#: 任何导入都要保留的文本段标签。
TEXT_TAGS = ("text-master", "text-gametext")


def _json_bytes(document: dict[str, Any]) -> bytes:
    """按派生文档的读法序列化：UTF-8、保留中文、两格缩进。"""
    return indented_json_bytes(document)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _rows(catalog: dict[str, Any], field: str, key: str) -> dict[str, dict[str, Any]]:
    """按 key 字段把目录行整理成映射；缺 key 或重复时保留第一条。"""
    result: dict[str, dict[str, Any]] = {}
    for row in _as_list(catalog.get(field)):
        if not isinstance(row, dict) or row.get(key) is None:
            continue
        result.setdefault(str(row[key]), row)
    return result


def load(
    reader: PackageReader, index: GenerationIndex, catalog: dict[str, Any]
) -> dict[str, Any]:
    """校验 Aoharu 目录的必需字段，并原样交给后续步骤。"""
    if not isinstance(catalog.get("characters"), list):
        raise PackageError("资源包 catalog.characters 必须是数组")
    for field in ("scenes", "cards", "photos"):
        if not isinstance(catalog.get(field, []), list):
            raise PackageError(f"资源包 catalog.{field} 必须是数组")
    return {"catalog": catalog}


def _character_categories(
    catalog: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """统计每个角色在包内的场景、卡片与スチル数量。"""
    result: dict[str, dict[str, Any]] = {}
    for character in _as_list(catalog.get("characters")):
        if not isinstance(character, dict) or character.get("key") is None:
            continue
        result[str(character["key"])] = {"scenes": 0, "cards": 0, "photos": 0}
    for field in ("scenes", "cards", "photos"):
        for row in _as_list(catalog.get(field)):
            if not isinstance(row, dict):
                continue
            character = row.get("character")
            if character is None or str(character) not in result:
                continue
            result[str(character)][field] += 1
    return result


def scan(index: GenerationIndex, catalog: dict[str, Any]) -> dict[str, Any]:
    """返回 Aoharu 包内角色、分类可用性与三类资源数量。"""
    counts = _character_categories(catalog)
    characters: list[dict[str, Any]] = []
    for character in _as_list(catalog.get("characters")):
        if not isinstance(character, dict) or character.get("key") is None:
            continue
        key = str(character["key"])
        owned = counts.get(key, {"scenes": 0, "cards": 0, "photos": 0})
        categories = [
            category
            for category, field in (
                ("story", "scenes"),
                ("card", "cards"),
                ("photo", "photos"),
            )
            if owned[field] > 0
        ]
        characters.append({
            "id": key,
            "name": str(character.get("name") or key),
            "categories": categories,
            "stories": owned["scenes"],
        })
    warnings: list[str] = []
    unassigned = sum(
        1
        for photo in _as_list(catalog.get("photos"))
        if isinstance(photo, dict) and photo.get("character") is None
    )
    if unassigned:
        warnings.append(
            f"包内有 {unassigned} 张スチル没有角色归属，按角色导入时不会选中"
        )
    return {
        "catalog": {
            "characters": len(characters),
            "stories": len(_as_list(catalog.get("scenes"))),
            "cards": len(_as_list(catalog.get("cards"))),
            "photos": len(_as_list(catalog.get("photos"))),
        },
        "characters": characters,
        "storyGroups": [],
        "ui": False,
        "warnings": warnings,
    }


def _entry_index(index: GenerationIndex) -> tuple[dict[str, list[IndexEntry]], dict[str, IndexEntry]]:
    """按文件路径与 key 建立索引。"""
    by_path: dict[str, list[IndexEntry]] = {}
    by_key: dict[str, IndexEntry] = {}
    for entry in index.entries:
        by_key[entry.key] = entry
        for item in entry.files:
            by_path.setdefault(item.path, []).append(entry)
    return by_path, by_key


def _add_path(
    path: Any, by_path: dict[str, list[IndexEntry]], selected: set[str], warnings: list[str], label: str
) -> None:
    """按目录里的相对路径找条目；找不到时记一条警告。"""
    if not isinstance(path, str) or not path:
        return
    entries = by_path.get(path)
    if not entries:
        warnings.append(f"资源包索引里没有素材: {label} 的 {path}")
        return
    for entry in entries:
        selected.add(entry.key)


def _scene_paths(scene: dict[str, Any]) -> list[tuple[str, Any]]:
    """列出一个场景引用的全部文件路径及用途标签。"""
    result: list[tuple[str, Any]] = []
    for segment in _as_list(scene.get("segments")):
        if isinstance(segment, dict):
            result.append((f"场景 {scene.get('id')} 片段", segment.get("file")))
    result.append((f"场景 {scene.get('id')} 封面", scene.get("thumb")))
    result.append((f"场景 {scene.get('id')} 图标", scene.get("icon")))
    for field in ("voice1", "voice2"):
        voice = scene.get(field)
        if isinstance(voice, dict):
            result.append((f"场景 {scene.get('id')} 语音", voice.get("file")))
    return result


def select(
    reader: PackageReader,
    index: GenerationIndex,
    docs: dict[str, Any],
    selection: list[tuple[str, list[str]]],
    story_groups: list[str],
) -> tuple[list[IndexEntry], dict[str, bytes], list[str], list[str]]:
    """把角色与三类选择展开成索引条目；始终带上级文本条目。"""
    catalog = docs["catalog"]
    by_path, by_key = _entry_index(index)
    characters = {
        str(row["key"]): row
        for row in _as_list(catalog.get("characters"))
        if isinstance(row, dict) and row.get("key") is not None
    }
    scenes = _rows(catalog, "scenes", "id")
    cards = _rows(catalog, "cards", "id")
    photos = _rows(catalog, "photos", "id")
    selected: set[str] = set()
    warnings: list[str] = []

    for character_id, categories in selection:
        if character_id not in characters:
            raise PackageError(f"资源包中没有角色: {character_id}")
        for category in categories:
            if category == "story":
                owned = [
                    scene for scene in scenes.values()
                    if str(scene.get("character")) == character_id
                ]
                if not owned:
                    raise PackageError(f"角色没有剧情场景: {character_id}")
                for scene in owned:
                    for label, path in _scene_paths(scene):
                        _add_path(path, by_path, selected, warnings, label)
            elif category == "card":
                owned = [
                    card for card in cards.values()
                    if str(card.get("character")) == character_id
                ]
                if not owned:
                    raise PackageError(f"角色没有卡片: {character_id}")
                for card in owned:
                    _add_path(card.get("full"), by_path, selected, warnings, f"卡片 {card.get('id')} 原图")
                    _add_path(card.get("thumb"), by_path, selected, warnings, f"卡片 {card.get('id')} 缩略图")
            elif category == "photo":
                owned = [
                    photo for photo in photos.values()
                    if str(photo.get("character")) == character_id
                ]
                if not owned:
                    raise PackageError(f"角色没有スチル: {character_id}")
                for photo in owned:
                    _add_path(photo.get("full"), by_path, selected, warnings, f"スチル {photo.get('id')} 原图")
                    _add_path(photo.get("thumb"), by_path, selected, warnings, f"スチル {photo.get('id')} 缩略图")

    # 场景设定来自 h_episode.csv，缺了它下次重建目录会整份失败；因此文本段不能按需裁剪。
    text_entries = [
        entry for entry in index.entries
        if any(tag in TEXT_TAGS for tag in entry.tags)
    ]
    if not text_entries:
        raise PackageError("资源包缺少 text-master/text-gametext 条目，无法重建场景设定")
    for entry in text_entries:
        selected.add(entry.key)

    pending = list(selected)
    visited: set[str] = set()
    while pending:
        key = pending.pop()
        if key in visited:
            continue
        visited.add(key)
        entry = by_key.get(key)
        if entry is None:
            continue
        for dependency in entry.depends_on:
            if (
                isinstance(dependency, str)
                and dependency in by_key
                and dependency not in selected
            ):
                selected.add(dependency)
                pending.append(dependency)

    result = [by_key[key] for key in sorted(selected) if key in by_key]
    return result, {}, [], list(dict.fromkeys(warnings))


def _sort_key(value: Any) -> tuple[int, str]:
    """资源 ID 按数字优先、其余按字符串排序。"""
    text = str(value)
    return (0, f"{int(text):020d}") if text.isdigit() else (1, text)


def _merge_rows(
    package: dict[str, Any], local: dict[str, Any] | None, field: str, key: str
) -> list[dict[str, Any]]:
    return merge_catalog_rows(
        _as_list(package.get(field)),
        _as_list((local or {}).get(field)),
        key,
    )


def _clean_scene(
    scene: dict[str, Any], paths: set[str]
) -> dict[str, Any] | None:
    """按代际里实际存在的文件裁剪场景；一段都没有时丢弃该场景。"""
    segments = []
    for segment in _as_list(scene.get("segments")):
        if not isinstance(segment, dict):
            continue
        file = segment.get("file")
        if isinstance(file, str) and file in paths:
            segments.append({"n": segment.get("n"), "file": file})
    if not segments:
        return None
    segments.sort(key=lambda item: item.get("n") if isinstance(item.get("n"), int) else 0)
    present = {item["n"] for item in segments}

    def keep(value: Any) -> Any:
        return value if isinstance(value, str) and value in paths else None

    def voice_of(value: Any) -> dict[str, Any] | None:
        if not isinstance(value, dict) or value.get("id") is None:
            return None
        file = value.get("file")
        return {
            "id": value.get("id"),
            "family": value.get("family"),
            "file": file if isinstance(file, str) and file in paths else None,
        }

    numbers = [
        item["n"] for item in segments if isinstance(item.get("n"), int)
    ]
    highest = max(SEGMENTS_PER_SCENE, max(numbers, default=0))
    cleaned = dict(scene)
    cleaned["segments"] = segments
    cleaned["missing_segments"] = [
        number for number in range(1, highest + 1) if number not in present
    ]
    cleaned["thumb"] = keep(scene.get("thumb"))
    cleaned["icon"] = keep(scene.get("icon"))
    cleaned["voice1"] = voice_of(scene.get("voice1"))
    cleaned["voice2"] = voice_of(scene.get("voice2"))
    return cleaned


def _clean_card(row: dict[str, Any], paths: set[str]) -> dict[str, Any] | None:
    def keep(value: Any) -> Any:
        return value if isinstance(value, str) and value in paths else None

    full = keep(row.get("full"))
    thumb = keep(row.get("thumb"))
    if full is None and thumb is None:
        return None
    cleaned = dict(row)
    cleaned["full"] = full
    cleaned["thumb"] = thumb
    cleaned["bytes"] = row.get("bytes") if full is not None else None
    cleaned["thumb_bytes"] = row.get("thumb_bytes") if thumb is not None else None
    return cleaned


def _totals(
    characters: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    cards: list[dict[str, Any]],
    photos: list[dict[str, Any]],
) -> dict[str, int]:
    """按 ``games/aoharu/module.py`` 的口径重算统计块。"""
    referenced: set[str] = set()
    resolved: set[str] = set()
    for scene in scenes:
        for field in ("voice1", "voice2"):
            voice = scene.get(field)
            if not isinstance(voice, dict):
                continue
            identifier = voice.get("id")
            if identifier is None:
                continue
            referenced.add(str(identifier))
            if voice.get("file") is not None:
                resolved.add(str(identifier))
    return {
        "characters": len(characters),
        "scenes": len(scenes),
        "segments": sum(len(_as_list(scene.get("segments"))) for scene in scenes),
        "voices": len(referenced),
        "voices_resolved": len(resolved),
        "scenes_missing_segments": sum(
            1 for scene in scenes if _as_list(scene.get("missing_segments"))
        ),
        "scenes_missing_thumb": sum(1 for scene in scenes if scene.get("thumb") is None),
        "scenes_missing_icon": sum(1 for scene in scenes if scene.get("icon") is None),
        "cards": len(cards),
        "cards_missing_thumb": sum(1 for card in cards if card.get("thumb") is None),
        "photos": len(photos),
        "photos_missing_thumb": sum(1 for photo in photos if photo.get("thumb") is None),
    }


def derived(
    index: GenerationIndex,
    docs: dict[str, Any],
    local_docs: Any,
    selection: list[tuple[str, list[str]]],
    staged_paths: set[str],
    library_root: Any,
    generation: str,
    source: SourceRef,
) -> dict[str, bytes]:
    """按最终索引裁剪目录，重排序号并重算统计。"""
    package = docs["catalog"]
    local = local_docs if isinstance(local_docs, dict) else None
    paths = {
        item.path
        for entry in index.entries
        for item in entry.files
    }

    scenes = [
        cleaned
        for row in _merge_rows(package, local, "scenes", "id")
        if (cleaned := _clean_scene(row, paths)) is not None
    ]
    scenes.sort(key=lambda scene: _sort_key(scene.get("id")))
    cards = [
        cleaned
        for row in _merge_rows(package, local, "cards", "id")
        if (cleaned := _clean_card(row, paths)) is not None
    ]
    cards.sort(key=lambda card: _sort_key(card.get("id")))
    photos = [
        cleaned
        for row in _merge_rows(package, local, "photos", "id")
        if (cleaned := _clean_card(row, paths)) is not None
    ]
    photos.sort(key=lambda photo: _sort_key(photo.get("id")))

    per_character: dict[str, list[dict[str, Any]]] = {}
    for scene in scenes:
        per_character.setdefault(str(scene.get("character")), []).append(scene)
    for owned in per_character.values():
        for position, scene in enumerate(owned, start=1):
            scene["archive_index"] = position
            scene["archive_total"] = len(owned)

    card_owners = {
        str(row.get("character")) for row in cards if row.get("character") is not None
    }
    photo_owners = {
        str(row.get("character")) for row in photos if row.get("character") is not None
    }
    known_characters = {
        str(row["key"]): row
        for row in _merge_rows(package, local, "characters", "key")
        if row.get("key") is not None
    }
    kept_characters: list[dict[str, Any]] = []
    for key in list(known_characters):
        owned = per_character.get(key, [])
        if owned or key in card_owners or key in photo_owners:
            row = dict(known_characters[key])
            row["scene_count"] = len(owned)
            kept_characters.append(row)
    kept_characters.sort(key=lambda row: row.get("order") if isinstance(row.get("order"), int) else 0)
    for position, row in enumerate(kept_characters, start=1):
        row["order"] = position

    result = dict(package)
    result["characters"] = kept_characters
    result["scenes"] = scenes
    result["cards"] = cards
    result["photos"] = photos
    result["totals"] = _totals(kept_characters, scenes, cards, photos)
    return {"derived/catalog.json": _json_bytes(result)}
