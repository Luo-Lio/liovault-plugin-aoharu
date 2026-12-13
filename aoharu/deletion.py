# -*- coding: utf-8 -*-
"""Aoharu 选择性资源删除：选择校验、删除计划与派生产物过滤。

主程序在 ``collector.pipeline.delete`` 里先用 ``validate_delete_selection`` 校验
请求形状，再用 ``plan_delete`` 把角色与场景选择展开成索引 key、派生目录过滤
条件，发布前用 ``filter_delete_artifacts`` 与 ``filter_delete_overlay`` 清掉
重建后仍然残留的目录行与增量条目。

删除语义按选择收窄：角色选择覆盖该角色的全部场景、卡片与スチル；场景选择只删
该场景的片段、封面、图标，以及只被它引用的固定语音。文本条目
（``text-master`` / ``text-gametext``）永不参与删除——下一代重建场景设定与
角色名表都靠它们，删掉会让整个派生目录失效。

整个游戏的删除不走这条链：选择性删除拒绝删空目录，整游戏卸载由设置页的卸载
流程负责。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from core.jsonutil import compact_json_bytes

from . import classify as classify_keys
from . import parse as parse_text

#: 场景 ID：固定 10 位数字。
SCENE_ID_RE = re.compile(r"\d{10}\Z")
#: 永不参与删除的文本段。
TEXT_SECTIONS = frozenset({"text-master", "text-gametext"})
#: 属于场景的段：片段、封面、图标。
SCENE_SECTIONS = frozenset({"scene", "scene-thumb", "scene-icon"})
#: 属于卡片的段：原图、缩略图。
CARD_SECTIONS = frozenset({"card", "card-thumb"})
#: 属于スチル的段：原图、缩略图。
PHOTO_SECTIONS = frozenset({"photo", "photo-thumb"})


def _string_list(value: Any, label: str) -> list[str]:
    """校验字符串列表并按首次出现去重；空列表合法。

    Args:
        value: 原始列表。
        label: 报错时使用的字段名。

    Returns:
        list[str]: 去重后的列表。

    Raises:
        ValueError: 不是列表，或含非字符串/空字符串元素。

    复杂度:
        时间 O(元素数)，空间 O(元素数)。
    """
    if not isinstance(value, list):
        raise ValueError(f"{label} 必须是字符串列表")
    if any(not isinstance(item, str) or not item for item in value):
        raise ValueError(f"{label} 必须是非空字符串列表")
    return list(dict.fromkeys(value))


def validate_delete_selection(
    delete_characters: Any, delete_stories: Any
) -> dict[str, list[str]]:
    """校验资源删除的角色键与场景 ID 选择。

    只校验结构与取值形状；角色或场景是否存在于当前目录由
    :func:`plan_delete` 结合索引判断，避免目录在确认与执行之间变化时误报。

    Args:
        delete_characters: 角色 slug 列表；可以为空。
        delete_stories: 10 位场景 ID 列表；可以为空。

    Returns:
        dict[str, list[str]]: ``{characters, stories}``，已去重并保持首次出现顺序。

    Raises:
        ValueError: 两边都为空、元素不是非空字符串、按 ``unassigned`` 删除，
            或场景 ID 不是 10 位数字。

    复杂度:
        时间 O(选择数)，空间 O(选择数)。
    """
    characters = _string_list(delete_characters, "delete_characters")
    stories = _string_list(delete_stories, "delete_stories")
    if not characters and not stories:
        raise ValueError("资源删除至少需要一个角色或剧情场景")
    if parse_text.UNASSIGNED in characters:
        raise ValueError(
            "不能按 unassigned 删除未归属内容；请直接选择对应的 10 位场景 ID"
        )
    invalid = [value for value in stories if SCENE_ID_RE.fullmatch(value) is None]
    if invalid:
        raise ValueError(f"delete_stories 只能包含 10 位场景 ID: {invalid[:3]}")
    return {"characters": characters, "stories": stories}


def _rows(value: Any) -> list[dict[str, Any]]:
    """取目录里的对象行，忽略非对象元素。"""
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def _identifier(value: Any) -> str:
    """取字符串标识；其它类型按空串处理。"""
    return value if isinstance(value, str) else ""


def _photo_card(row: Mapping[str, Any]) -> str:
    """取スチル所属卡片的 9 位 ID。"""
    card = _identifier(row.get("card"))
    if card:
        return card
    return _identifier(row.get("id"))[:9]


def _photo_identifier(key: str) -> str:
    """从スチル资源键取图片 ID（文件名去掉扩展名）。"""
    return key.rsplit("/", 1)[-1].split(".", 1)[0]


def _scene_voice_ids(row: Mapping[str, Any]) -> set[str]:
    """列出场景行引用到的固定语音 ID。"""
    identifiers: set[str] = set()
    for field in ("voice1", "voice2"):
        voice = row.get(field)
        if isinstance(voice, Mapping):
            identifier = _identifier(voice.get("id"))
            if identifier:
                identifiers.add(identifier)
    return identifiers


def _candidate_entries(index: Any, overlay: Any) -> list[dict[str, str]]:
    """列出现役索引与增量清单里的资源键、分组提示与首个文件路径。

    Returns:
        list[dict[str, str]]: ``{key, group, path}``；``group`` 取条目自带分组，
        用于分类器分组之外的第二重命中判断；``path`` 供语音按实际解析结果
        定位条目。
    """
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in getattr(index, "entries", []) or []:
        key = getattr(entry, "key", None)
        if not isinstance(key, str) or not key or key in seen:
            continue
        seen.add(key)
        group = getattr(entry, "group", "")
        files = getattr(entry, "files", []) or []
        path = getattr(files[0], "path", "") if files else ""
        candidates.append({
            "key": key,
            "group": group if isinstance(group, str) else "",
            "path": path if isinstance(path, str) else "",
        })
    if isinstance(overlay, Mapping):
        rows = overlay.get("entries")
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                key = row.get("key")
                if not isinstance(key, str) or not key or key in seen:
                    continue
                seen.add(key)
                group = row.get("group")
                path = ""
                for item in row.get("files") or []:
                    if isinstance(item, Mapping) and isinstance(item.get("path"), str):
                        path = item["path"]
                        break
                candidates.append({
                    "key": key,
                    "group": group if isinstance(group, str) else "",
                    "path": path,
                })
    return candidates


def _voice_records(candidates: list[dict[str, str]]) -> list[dict[str, Any]]:
    """把索引与增量清单里的语音条目整理成 :func:`parse.resolve_voice` 的记录。"""
    records: list[dict[str, Any]] = []
    for candidate in candidates:
        key = candidate["key"]
        facts = classify_keys.classify(key)
        if facts is None or not str(facts["section"]).startswith("voice-"):
            continue
        identifier = classify_keys.voice_id(key)
        if identifier is None:
            continue
        records.append({
            "id": identifier,
            "family": classify_keys.voice_family(key),
            "file": candidate["path"] or None,
            "key": key,
        })
    return records


def plan_delete(
    delete_characters: Any,
    delete_stories: Any,
    index: Any,
    catalog: Any,
    overlay: Any,
    *,
    generation_root: Any = None,
) -> dict[str, list[str]]:
    """把角色与场景选择展开成索引 key 与派生目录过滤计划。

    目标场景集是请求的场景 ID 与所选角色的全部场景。场景选择只带出该场景的
    片段、封面、图标与只被它引用的固定语音；角色选择还带出该角色的卡片与
    スチル，スチル再按所属卡片连带删除没有角色归属的差分图。任何存活场景仍在
    引用的语音保持不动；同一语音 ID 双库并存时只删实际解析到的那一份。

    Args:
        delete_characters: 角色 slug 列表。
        delete_stories: 10 位场景 ID 列表。
        index: 当前代际索引。
        catalog: 当前 ``derived/catalog.json`` 内容。
        overlay: 当前增量观看清单；没有时为 ``None``。
        generation_root: 代际根目录；计划只依赖索引与目录，此参数仅为与主程序
            契约对齐而保留。

    Returns:
        dict[str, list[str]]: ``{keys, story_keys, character_ids, art_ids}``；
        文本条目不会出现在 ``keys`` 里。

    Raises:
        ValueError: 选择形状不合法、目录对象无效、没有匹配到任何内容，或该选择
            会删空全部角色。

    复杂度:
        时间 O(索引条目数 + 目录行数)，空间 O(选中 key 数)。
    """
    del generation_root  # 计划只依赖索引与目录，不接受盘上文件
    selection = validate_delete_selection(delete_characters, delete_stories)
    characters = set(selection["characters"])
    requested_stories = set(selection["stories"])
    if not isinstance(catalog, Mapping):
        raise ValueError("Aoharu 删除计划需要当前的派生目录对象")

    scenes = _rows(catalog.get("scenes"))
    cards = _rows(catalog.get("cards"))
    photos = _rows(catalog.get("photos"))
    character_rows = _rows(catalog.get("characters"))

    candidates = _candidate_entries(index, overlay)
    known_keys = {candidate["key"] for candidate in candidates}
    catalog_scenes = {
        identifier for row in scenes if (identifier := _identifier(row.get("id")))
    }
    indexed_scenes: set[str] = set()
    for candidate in candidates:
        facts = classify_keys.classify(candidate["key"])
        if facts is None or facts["section"] not in SCENE_SECTIONS:
            continue
        identifier = _identifier(facts["group"])
        if identifier:
            indexed_scenes.add(identifier)

    target_scenes = requested_stories | {
        _identifier(row.get("id")) for row in scenes
        if _identifier(row.get("character")) in characters
    }
    target_scenes.discard("")
    matched_scenes = {
        scene_id for scene_id in target_scenes
        if scene_id in catalog_scenes or scene_id in indexed_scenes
    }
    target_cards = {
        _identifier(row.get("id")) for row in cards
        if _identifier(row.get("character")) in characters
    }
    target_cards.discard("")
    target_photos: set[str] = set()
    for row in photos:
        identifier = _identifier(row.get("id"))
        if not identifier:
            continue
        if (
            _identifier(row.get("character")) in characters
            or _photo_card(row) in target_cards
        ):
            target_photos.add(identifier)

    surviving_characters: set[str] = set()
    for row in scenes:
        if _identifier(row.get("id")) in matched_scenes:
            continue
        owner = _identifier(row.get("character"))
        if owner:
            surviving_characters.add(owner)
    for row in cards:
        if _identifier(row.get("id")) in target_cards:
            continue
        owner = _identifier(row.get("character"))
        if owner:
            surviving_characters.add(owner)
    for row in photos:
        if _identifier(row.get("id")) in target_photos:
            continue
        owner = _identifier(row.get("character"))
        if owner:
            surviving_characters.add(owner)
    if character_rows and not surviving_characters:
        raise ValueError(
            "选择性删除不支持删空目录：该选择会删掉全部角色；"
            "整游戏删除请走设置页卸载"
        )

    target_voices: set[str] = set()
    surviving_voices: set[str] = set()
    for row in scenes:
        if _identifier(row.get("id")) in matched_scenes:
            target_voices |= _scene_voice_ids(row)
        else:
            surviving_voices |= _scene_voice_ids(row)

    keys: set[str] = set()
    voices = _voice_records(candidates)
    for identifier in target_voices - surviving_voices:
        found = parse_text.resolve_voice(voices, identifier)
        key = found.get("key") if found is not None else None
        if isinstance(key, str) and key:
            keys.add(key)

    for candidate in candidates:
        key = candidate["key"]
        facts = classify_keys.classify(key)
        if facts is None:
            continue
        section = facts["section"]
        if section in TEXT_SECTIONS:
            continue
        group = _identifier(facts["group"])
        groups = {value for value in (group, candidate["group"]) if value}
        if section in SCENE_SECTIONS:
            if groups & matched_scenes:
                keys.add(key)
        elif section in CARD_SECTIONS:
            if groups & target_cards:
                keys.add(key)
        elif section in PHOTO_SECTIONS:
            if groups & target_cards or _photo_identifier(key) in target_photos:
                keys.add(key)

    keys &= known_keys
    if not keys and not matched_scenes and not target_cards and not target_photos:
        raise ValueError("删除选择没有匹配到当前 Aoharu 库中的角色或场景")
    return {
        "keys": sorted(keys),
        "story_keys": sorted(matched_scenes),
        "character_ids": sorted(characters),
        "art_ids": sorted(target_cards),
    }


def _plan_field(plan: Any, name: str) -> set[str]:
    """取删除计划里的字符串集合字段并校验。"""
    if not isinstance(plan, Mapping):
        raise ValueError("Aoharu 删除计划必须是对象")
    value = plan.get(name, [])
    if not isinstance(value, (list, tuple, set, frozenset)):
        raise ValueError(f"Aoharu 删除计划字段 {name} 必须是字符串集合")
    rows = list(value)
    if any(not isinstance(item, str) or not item for item in rows):
        raise ValueError(f"Aoharu 删除计划字段 {name} 必须是字符串集合")
    return set(rows)


def filter_delete_artifacts(payloads: Any, plan: Any) -> dict[str, bytes]:
    """按删除计划摘掉 ``catalog.json`` 里的行并重算统计。

    只处理 ``catalog.json``；身份字段（``schema``、``game``、``generation``、
    ``source``、``source_mode``）与其余字段原样保留，避免与重建后的代际身份
    脱节。角色顺序与档案序号按仍在目录里的行重排，统计块沿用导入重建的同一
    口径。

    Args:
        payloads: 重建派生目录得到的 ``{相对路径: bytes}`` 映射。
        plan: :func:`plan_delete` 的返回值。

    Returns:
        dict[str, bytes]: 至少含 ``catalog.json`` 的非空映射。

    Raises:
        ValueError: 映射或 ``catalog.json`` 无效，或计划字段不合法。

    复杂度:
        时间 O(目录行数 + 输出大小)，空间同阶。
    """
    if not isinstance(payloads, Mapping) or not payloads:
        raise ValueError("Aoharu 删除后的派生数据必须是非空映射")
    raw = payloads.get("catalog.json")
    if not isinstance(raw, bytes) or not raw:
        raise ValueError("Aoharu 删除后的派生数据缺少 catalog.json")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Aoharu 删除后的 catalog.json 无法解析") from exc
    if not isinstance(document, dict):
        raise ValueError("Aoharu 删除后的 catalog.json 必须是对象")

    story_keys = _plan_field(plan, "story_keys")
    character_ids = _plan_field(plan, "character_ids")
    art_ids = _plan_field(plan, "art_ids")

    scenes = [
        row for row in _rows(document.get("scenes"))
        if _identifier(row.get("id")) not in story_keys
    ]
    cards = [
        row for row in _rows(document.get("cards"))
        if _identifier(row.get("id")) not in art_ids
        and _identifier(row.get("character")) not in character_ids
    ]
    photos = [
        row for row in _rows(document.get("photos"))
        if _identifier(row.get("character")) not in character_ids
        and _photo_card(row) not in art_ids
    ]

    per_character: dict[str, list[dict[str, Any]]] = {}
    for scene in scenes:
        per_character.setdefault(_identifier(scene.get("character")), []).append(scene)
    for owned in per_character.values():
        for position, scene in enumerate(owned, start=1):
            scene["archive_index"] = position
            scene["archive_total"] = len(owned)

    owners = set(per_character)
    owners.update(
        _identifier(row.get("character")) for row in cards if row.get("character")
    )
    owners.update(
        _identifier(row.get("character")) for row in photos if row.get("character")
    )
    owners.discard("")
    kept_characters: list[dict[str, Any]] = []
    for row in _rows(document.get("characters")):
        key = _identifier(row.get("key"))
        if not key or key not in owners:
            continue
        updated = dict(row)
        updated["scene_count"] = len(per_character.get(key, []))
        kept_characters.append(updated)
    kept_characters.sort(
        key=lambda row: row.get("order") if isinstance(row.get("order"), int) else 0
    )
    for position, row in enumerate(kept_characters, start=1):
        row["order"] = position

    from .import_package import _totals as catalog_totals

    result = dict(document)
    result["characters"] = kept_characters
    result["scenes"] = scenes
    result["cards"] = cards
    result["photos"] = photos
    result["totals"] = catalog_totals(kept_characters, scenes, cards, photos)
    filtered = dict(payloads)
    filtered["catalog.json"] = compact_json_bytes(result)
    return filtered


def filter_delete_overlay(document: Any, plan: Any) -> Any:
    """按删除计划过滤增量观看清单的条目。

    条目被删空时返回 ``None``，主程序据此移除整份清单。文档不是对象或没有
    ``entries`` 列表时原样返回，由调用方的身份校验决定是否接受，不在这里
    猜测修复。

    Args:
        document: 当前 ``derived/view/overlay.json`` 内容。
        plan: :func:`plan_delete` 的返回值。

    Returns:
        dict[str, Any] | None: 过滤后的文档；条目全空为 ``None``；结构不符时
        原样返回传入的文档。

    Raises:
        ValueError: 计划字段不合法。

    复杂度:
        时间 O(条目数)，空间 O(条目数)。
    """
    keys = _plan_field(plan, "keys")
    if not isinstance(document, dict):
        return document
    entries = document.get("entries")
    if not isinstance(entries, list):
        return document
    kept = [
        row for row in entries
        if not (isinstance(row, Mapping) and row.get("key") in keys)
    ]
    if not kept:
        return None
    result = dict(document)
    result["entries"] = kept
    return result
