# -*- coding: utf-8 -*-
"""Aoharu 静态文本解析。

``h_episode.csv`` 每行是一段 H 场景的生成提示词,不是可播放台词。这里只抽取
观看层要展示的字段:角色、情境、行为与结束时点、两个固定语音 ID。正文里的
其它标签(``[BACKGROUND]``、``[BGM]``、``Total_Turns`` 等)按本期范围忽略。

解析器与 ``tools/aoharu_fetch_cg.py`` 保持同一套标签口径;工具仍独立解析自己
的输出,避免观看服务为了一个 CSV 引入 UnityPy 依赖。
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any, Iterable

#: ``h_episode`` 的 COSTUME 角色键到显示名;顺序即页面分组顺序。
CHARACTER_NAMES: dict[str, str] = {
    "yui": "春花 ユイ",
    "rio": "秋倉 リオ",
    "saki": "夏凪 サキ",
    "hina": "藤白 ヒナ",
    "ichika": "桜庭 イチカ",
    "rena": "星野 レナ",
    "shiori": "月城 シオリ",
    "aoi": "晴木 アオイ",
}
CHARACTER_ORDER: tuple[str, ...] = tuple(CHARACTER_NAMES)

#: 卡片 ID 前四位到角色键的映射,顺序与 ``CHARACTER_ORDER`` 一致。
CARD_CHARACTER_PREFIX: dict[str, str] = dict(zip(
    ("1001", "1002", "1003", "1004", "1005", "1006", "1007", "1008"),
    CHARACTER_ORDER,
))

#: 明确不属于任何角色的卡片 ID 前缀。实测 7 张 ``180090010x`` スチル挂在
#: ``1800`` 下,页面按「未归属」显示;更新校验不能把它当成新角色前缀。
UNASSIGNED_CARD_PREFIXES = frozenset({"1800"})

#: 语音 ID 前四位到角色键的映射;Adult 的 30014001 与 Normal 的 30013078 都归 3001。
VOICE_CHARACTER_PREFIX: dict[str, str] = {
    "3001": "yui",
    "3002": "rio",
    "3003": "saki",
    "3004": "hina",
    "3005": "ichika",
    "3006": "rena",
    "3007": "shiori",
    "3008": "aoi",
}

#: 没有角色归属的场景统一挂到这个合成键下,页面明确显示为「未归属」。
UNASSIGNED = "unassigned"
UNASSIGNED_NAME = "未归属"


def _cell(row: list[str], index: int) -> str:
    """安全取 CSV 单元格;缺列时返回空串。

    Args:
        row: 一行 CSV。
        index: 列下标。

    Returns:
        str: 去掉首尾空白的单元格文本。

    复杂度:
        时间/空间 O(单元格长度)。
    """
    return row[index].strip() if 0 <= index < len(row) else ""


def _tag(prompt: str, name: str) -> str | None:
    """取 ``[NAME:value]`` 标签。

    Args:
        prompt: 提示词原文。
        name: 标签名(不含方括号与冒号)。

    Returns:
        str | None: 标签值;缺失时返回 ``None``。

    复杂度:
        时间 O(len(prompt))。
    """
    match = re.search(rf"\[{re.escape(name)}:([^\]]+)\]", prompt)
    return match.group(1).strip() if match else None


def _prompt_line(prompt: str, label: str) -> str | None:
    """取 ``label：值`` 形式的单行字段。

    Args:
        prompt: 提示词原文。
        label: 行首标签(如 ``シチュエーション``)。

    Returns:
        str | None: 行内值;缺失时返回 ``None``。

    复杂度:
        时间 O(len(prompt))。
    """
    match = re.search(rf"^{re.escape(label)}[：:]?\s*(.+)$", prompt, re.MULTILINE)
    return match.group(1).strip() if match else None


def scene_title(situation: str | None, movie_id: str) -> str:
    """由情境行生成场景标题。

    情境用全角间隔号分段(地点・时段・天气・服装),取前两段作为标题,与取回
    工具的展示口径一致;没有情境时退回场景 ID。

    Args:
        situation: ``シチュエーション`` 行的值。
        movie_id: 场景 ID。

    Returns:
        str: 标题文本。

    复杂度:
        时间 O(len(situation))。
    """
    if not situation:
        return movie_id
    parts = [part for part in situation.split("・") if part]
    return "・".join(parts[:2]) if parts else movie_id


def parse_h_episode(text: str) -> dict[str, dict[str, Any]]:
    """解析 ``h_episode.csv``,按 ``HMOVIE`` 建索引。

    Args:
        text: CSV 文本(UTF-8,允许带 BOM)。

    Returns:
        dict[str, dict[str, Any]]: ``场景 ID -> {chapter, character, title,
        situation, logline, act, finish, voice1, voice2}``;缺列与缺标签的字段为
        ``None``。没有 ``HMOVIE`` 的行被跳过。

    复杂度:
        时间 O(文件字节数),空间 O(有效行数)。
    """
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for row in rows[1:]:
        if len(row) < 2:
            continue
        prompt = _cell(row, 1)
        movie_id = _tag(prompt, "HMOVIE")
        if not movie_id:
            continue
        costume = _tag(prompt, "COSTUME") or ""
        character = costume.split("|", 1)[0].strip() or None
        situation = _prompt_line(prompt, "シチュエーション")
        result[movie_id] = {
            "chapter": _cell(row, 0) or None,
            "character": character,
            "title": scene_title(situation, movie_id),
            "situation": situation,
            "logline": _prompt_line(prompt, "ログライン"),
            "act": _prompt_line(prompt, "【性行為】"),
            "finish": _prompt_line(prompt, "【絶頂】"),
            "voice1": _tag(prompt, "VOICE1"),
            "voice2": _tag(prompt, "VOICE2"),
        }
    return result


def parse_character_names(text: str) -> dict[str, str]:
    """从 ``fixed_talk.csv`` 提取 ``角色键 -> 显示名``。

    官方新增角色的资源与文本先于代码里的 ``CHARACTER_NAMES`` 出现。固定台词
    表每行都带 ``キャラキー``(第 17 列)或 ``episode``(第 2 列),完整角色名
    在第 16 列 ``フルネーム``;第 6 列 ``キャラ`` 属于左侧固定台词表,可能与
    右侧角色键不是同一个人,只用来补 ``episode`` 键。

    Args:
        text: ``fixed_talk.csv`` 文本(UTF-8,可带 BOM)。

    Returns:
        dict[str, str]: 角色键到显示名;空行与缺列行跳过。

    复杂度:
        时间 O(CSV 字节数),空间 O(角色数)。
    """
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    names: dict[str, str] = {}
    for row in rows[1:]:
        # 右侧角色键与第 16 列完整名配对；第 6 列属于左侧固定台词表，
        # 可能不是同一个人，只用来补 ``episode`` 键。
        key = _cell(row, 16)
        full = _cell(row, 15)
        if key and full:
            names.setdefault(key, full)
        episode = _cell(row, 1)
        name = _cell(row, 5)
        if episode and name:
            names.setdefault(episode, name)
    return names


def character_name(key: str, names: dict[str, str] | None = None) -> str:
    """返回角色的显示名。

    Args:
        key: 角色键(``h_episode`` 的 COSTUME 首段)。
        names: 可从当前代际 ``fixed_talk.csv`` 推导的角色名表;给出时优先于
            代码内置映射,让官方新增角色不必等一次代码更新。

    Returns:
        str: 已知角色返回显示名;未归属返回「未归属」;其它键原样返回。

    复杂度:
        时间/空间 O(len(key))。
    """
    if key == UNASSIGNED:
        return UNASSIGNED_NAME
    if names and names.get(key):
        return names[key]
    return CHARACTER_NAMES.get(key, key)


def card_character(identifier: str) -> str | None:
    """按卡片 ID 前四位返回角色键;未知前缀返回 ``None``。

    Args:
        identifier: 卡片 ID。

    Returns:
        str | None: 已知前缀对应的角色键;未知前缀返回 ``None``。

    复杂度:
        时间/空间 O(1)。
    """
    if not isinstance(identifier, str):
        return None
    return CARD_CHARACTER_PREFIX.get(identifier[:4])


def voice_character(identifier: str) -> str | None:
    """按语音 ID 前四位返回角色键;未知前缀返回 ``None``。

    Args:
        identifier: 8 位语音 ID。

    Returns:
        str | None: 已知前缀对应的角色键;未知前缀返回 ``None``。

    复杂度:
        时间/空间 O(1)。
    """
    if not isinstance(identifier, str) or len(identifier) < 4:
        return None
    return VOICE_CHARACTER_PREFIX.get(identifier[:4])


def resolve_voice(
    voices: Iterable[dict[str, Any]], identifier: str | None
) -> dict[str, Any] | None:
    """按 ``(family, id)`` 精确解析固定语音,成人库优先。

    ``voices`` 里的记录形如 ``{"id": "30014102", "family": "adult",
    "file": "assets/voice/..."}``。同一个 ID 可能同时存在于成人库与 Normal 库
    (实测 4 个场景语音 ID 属于这种情况),因此不能按 ID 单键建表 —— 那样后写入的
    记录会覆盖前一条,页面会播放另一套库里同名的文件。

    Args:
        voices: 全部可用语音记录。
        identifier: 场景引用的语音 ID;``None`` 表示没有标签。

    Returns:
        dict[str, Any] | None: 命中的记录;没有该 ID 时返回 ``None``。

    复杂度:
        时间 O(语音条数),空间 O(1)。
    """
    if not identifier:
        return None
    candidates = [voice for voice in voices if voice.get("id") == identifier]
    for family in ("adult", "normal"):
        for voice in candidates:
            if voice.get("family") == family:
                return voice
    return candidates[0] if candidates else None
