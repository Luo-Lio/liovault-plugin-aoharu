# -*- coding: utf-8 -*-
"""Aoharu 资源键分类。

只识别本期正式观看层用到的资源:场景片段、场景封面、场景图标、卡片原图与缩略图、
スチル原图与缩略图、两套语音与静态文本,对应 ``scene``、``scene-thumb``、
``scene-icon``、``card``、``card-thumb``、``photo``、``photo-thumb``、``voice-*``、
``text-*`` 段。其余公共资源(背景、BGM、界面图)不在这里分类,``classify`` 返回
``None`` —— 让它们在采集计划里显式缺席,而不是被归进 ``other`` 后悄悄入库。

场景键形如 ``.../SceneAnimationBytes/10011001711.bytes``:前 10 位是场景 ID,末位
是片段序号。封面与图标的文件名就是 10 位场景 ID。
"""

from __future__ import annotations

import re
from typing import Any

from .parse import VOICE_CHARACTER_PREFIX

#: ContentAssets 中两套资源目录的公共前缀。
AA = "Assets/Hal.Unity/AA/"

#: Adult 场景动画片段的资源键前缀。
SCENE_PREFIX = AA + "Adult/SceneAnimationBytes/"
#: 场景缩略图与图标的资源键前缀。
THUMB_PREFIX = AA + "Adult/NSFW_Anime/Thumbnail/"
ICON_PREFIX = AA + "Adult/NSFW_Anime/Icon/"
#: Normal 卡片原图与缩略图的资源键前缀。
CARD_FULL_PREFIX = AA + "Normal/Card/FullScreen/"
CARD_THUMB_PREFIX = AA + "Normal/Card/Thumbnail/"
#: Normal スチル(场景图)原图与缩略图的资源键前缀。
PHOTO_FULL_PREFIX = AA + "Normal/Photo/FullScreen/"
PHOTO_THUMB_PREFIX = AA + "Normal/Photo/Thumbnail/"
#: 两套语音库的资源键前缀。
VOICE_ADULT_PREFIX = AA + "Adult/Sound/Remote/Voice/"
VOICE_NORMAL_PREFIX = AA + "Normal/Sound/Remote/Voice/"
#: ApplicationAssets 里的主数据 CSV 目录与日语 GameText。
TEXT_MASTER_PREFIX = AA + "Prompt/master/"
TEXT_GAMETEXT_KEY = "Assets/Goat.Unity/AA/GameText/JA/GameText.csv"

#: 场景片段的文件名:10 位场景 ID + 1 位片段序号 + ``.bytes``。
SCENE_KEY_RE = re.compile(re.escape(SCENE_PREFIX) + r"(\d{11})\.bytes\Z")
#: 场景封面/图标的文件名:10 位场景 ID + ``.png``。
SCENE_IMAGE_KEY_RE = re.compile(r"(\d{10})\.png\Z")
#: 按角色前缀命名的封面缩略图键,如 ``Thumbnail/3001.png``(3001 为角色语音前缀)。
CHARACTER_THUMB_KEY_RE = re.compile(re.escape(THUMB_PREFIX) + r"(\d{4})\.png\Z")
#: 卡片原图与缩略图的文件名:9 位卡片 ID + ``.png``。
CARD_IMAGE_KEY_RE = re.compile(r"(\d{9})\.png\Z")
#: スチル原图与缩略图的文件名:9 位卡片 ID + 1 到 3 位序号 + ``.png``。
PHOTO_IMAGE_KEY_RE = re.compile(r"(\d{10,12})\.png\Z")
#: 语音文件名:8 位语音 ID + ``.wav``(AudioClip 内部实际是 AAC/M4A)。
VOICE_KEY_RE = re.compile(r"(\d{8})\.wav\Z")

#: 语音库的对外名称。
FAMILY_ADULT = "adult"
FAMILY_NORMAL = "normal"


def scene_parts(key: str) -> tuple[str, int] | None:
    """把场景片段键拆成 ``(场景 ID, 片段序号)``。

    Args:
        key: Addressables location key。

    Returns:
        tuple[str, int] | None: 合法场景片段键返回二元组;其它键返回 ``None``。

    复杂度:
        时间/空间 O(len(key))。
    """
    match = SCENE_KEY_RE.fullmatch(key)
    if match is None:
        return None
    digits = match.group(1)
    return digits[:-1], int(digits[-1])


def voice_id(key: str) -> str | None:
    """取语音资源键里的 8 位语音 ID。

    Args:
        key: Addressables location key。

    Returns:
        str | None: 语音键返回 ID;其它键返回 ``None``。

    复杂度:
        时间/空间 O(len(key))。
    """
    name = key.rsplit("/", 1)[-1]
    match = VOICE_KEY_RE.fullmatch(name)
    return match.group(1) if match else None


def voice_family(key: str) -> str | None:
    """判断语音键属于成人库还是 Normal 库。

    Args:
        key: Addressables location key。

    Returns:
        str | None: ``"adult"`` / ``"normal"``;非语音键返回 ``None``。

    复杂度:
        时间/空间 O(len(key))。
    """
    if voice_id(key) is None:
        return None
    if key.startswith(VOICE_ADULT_PREFIX):
        return FAMILY_ADULT
    if key.startswith(VOICE_NORMAL_PREFIX):
        return FAMILY_NORMAL
    return None


def text_section(key: str) -> str | None:
    """判断资源键是否为静态文本并返回其分区名。

    Args:
        key: Addressables location key。

    Returns:
        str | None: ``"text-master"`` / ``"text-gametext"``;非文本键返回 ``None``。

    复杂度:
        时间/空间 O(len(key))。
    """
    if key == TEXT_GAMETEXT_KEY:
        return "text-gametext"
    if key.startswith(TEXT_MASTER_PREFIX) and key.lower().endswith(".csv"):
        return "text-master"
    return None


def is_character_thumb_key(key: str) -> bool:
    """判断是否为按角色前缀命名的封面缩略图键,如 ``Thumbnail/3001.png``。

    这类键长期存在于官方 catalog 里,文件名是语音角色前缀(3001 等四位)
    而不是 10 位场景 ID。本期观看层不发布它们:``classify`` 对它们返回
    ``None``,建库时跳过。单独认出这一组,是为了让更新计划把它们当作
    已知的范围外键排除,而不是当成未识别的新资源段拒绝整次更新。

    Args:
        key: Addressables location key。

    Returns:
        bool: 已知角色封面缩略图为 ``True``;其它键为 ``False``。

    复杂度:
        时间 O(len(key))。
    """
    if not isinstance(key, str):
        return False
    match = CHARACTER_THUMB_KEY_RE.fullmatch(key)
    return bool(match and match.group(1) in VOICE_CHARACTER_PREFIX)


def _classify_scene(key: str) -> dict[str, Any] | None:
    """分类场景片段键。"""
    parts = scene_parts(key)
    if parts is None:
        return None
    scene_id, segment = parts
    return {
        "kind": "anim",
        "section": "scene",
        "group": scene_id,
        "role": "video",
        "tags": ["scene", "archive-order", str(segment)],
    }


def _classify_scene_image(key: str, prefix: str, section: str, role: str) -> dict[str, Any] | None:
    """分类场景封面或图标键(前缀后必须直接是文件名,不接受子目录)。"""
    if not key.startswith(prefix):
        return None
    remainder = key[len(prefix):]
    if "/" in remainder or "\\" in remainder:
        return None
    match = SCENE_IMAGE_KEY_RE.fullmatch(remainder)
    if match is None:
        return None
    return {
        "kind": "icon",
        "section": section,
        "group": match.group(1),
        "role": role,
        "tags": [section],
    }


def _classify_card_image(key: str, prefix: str, section: str, role: str) -> dict[str, Any] | None:
    """分类卡片原图或缩略图(前缀后必须直接是 9 位 ID 文件名)。"""
    if not key.startswith(prefix):
        return None
    remainder = key[len(prefix):]
    if "/" in remainder or "\\" in remainder:
        return None
    match = CARD_IMAGE_KEY_RE.fullmatch(remainder)
    if match is None:
        return None
    return {
        "kind": "icon",
        "section": section,
        "group": match.group(1),
        "role": role,
        "tags": [section],
    }


def _classify_photo_image(key: str, prefix: str, section: str, role: str) -> dict[str, Any] | None:
    """分类スチル原图或缩略图(前缀后必须直接是 10 到 12 位 ID 文件名)。"""
    if not key.startswith(prefix):
        return None
    remainder = key[len(prefix):]
    if "/" in remainder or "\\" in remainder:
        return None
    match = PHOTO_IMAGE_KEY_RE.fullmatch(remainder)
    if match is None:
        return None
    identifier = match.group(1)
    return {
        "kind": "icon",
        "section": section,
        # スチル ID 前 9 位是所属卡片,用卡片 ID 做分组,同一张卡的差分落在一起。
        "group": identifier[:9],
        "role": role,
        "tags": [section],
    }


def _classify_voice(key: str) -> dict[str, Any] | None:
    """分类固定语音键。"""
    family = voice_family(key)
    if family is None:
        return None
    identifier = voice_id(key)
    return {
        "kind": "voice",
        "section": "voice-adult" if family == FAMILY_ADULT else "voice-normal",
        # 角色前缀(前四位)是已知的稳定分组,用它让同角色的语音落在同一组。
        "group": identifier[:4] if identifier else "",
        "role": "audio",
        "tags": ["voice", family],
    }


def classify(key: str) -> dict[str, Any] | None:
    """按资源键给出库分类;不认识的键返回 ``None``。

    Args:
        key: Addressables location key。

    Returns:
        dict[str, Any] | None: ``{kind, section, group, role, tags}``;不采集的键为
        ``None``(调用方不得把它当作 ``other`` 兜底入库)。

    复杂度:
        时间 O(len(key)),空间 O(1)。
    """
    if not isinstance(key, str) or not key:
        return None
    for classifier in (
        _classify_scene,
        lambda value: _classify_scene_image(value, THUMB_PREFIX, "scene-thumb", "thumbnail"),
        lambda value: _classify_scene_image(value, ICON_PREFIX, "scene-icon", "icon"),
        lambda value: _classify_card_image(value, CARD_FULL_PREFIX, "card", "card"),
        lambda value: _classify_card_image(value, CARD_THUMB_PREFIX, "card-thumb", "card-thumb"),
        lambda value: _classify_photo_image(value, PHOTO_FULL_PREFIX, "photo", "photo"),
        lambda value: _classify_photo_image(value, PHOTO_THUMB_PREFIX, "photo-thumb", "photo-thumb"),
        _classify_voice,
    ):
        result = classifier(key)
        if result is not None:
            return result
    section = text_section(key)
    if section is not None:
        return {
            "kind": "other",
            "section": section,
            "group": "text",
            "role": "text",
            "tags": ["text", section],
        }
    return None
