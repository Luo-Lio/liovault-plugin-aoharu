"""Aoharu 静态文本解析测试:场景设定、标题口径与语音解析优先级。"""

import csv
import io

import pytest

from games.aoharu.parse import (
    CARD_CHARACTER_PREFIX,
    CHARACTER_NAMES,
    CHARACTER_ORDER,
    UNASSIGNED,
    card_character,
    character_name,
    parse_character_names,
    parse_h_episode,
    resolve_voice,
    scene_title,
)


def _csv(*rows: tuple[str, str]) -> str:
    """把 ``(chapter, prompt)`` 行拼成带表头的 CSV 文本。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["chapter", "prompt"])
    writer.writerows(rows)
    return buffer.getvalue()


PROMPT = (
    "[BACKGROUND:1800000004.png]\n"
    "[BGM:18001004]\n"
    "[COSTUME:yui|10010110010]\n"
    "[HMOVIE:1001100171]\n"
    "[HSTART:騎乗位で挿入する]\n"
    "[HFINISH:おなかに射精する]\n"
    "[VOICE1:30014102]\n"
    "[VOICE2:30014103]\n"
    "Total_Turns：10\n"
    "シチュエーション：学校の屋上・黄昏時・晴れ・制服(春)\n"
    "ログライン：放課後、ふたりが初めて会った屋上で、初めてのエッチをします。\n"
    "【性行為】キャラクターが主人公の上にのり、騎乗位で挿入\n"
    "【絶頂】キャラクターのおなかに射精する"
)


def test_parse_h_episode_extracts_the_fields_the_gallery_shows():
    """一行 ``h_episode`` 应拆出角色、情境、行为、结束方式与两个语音 ID。"""
    parsed = parse_h_episode(_csv(("1001100171", PROMPT)))

    assert list(parsed) == ["1001100171"]
    scene = parsed["1001100171"]
    assert scene == {
        "chapter": "1001100171",
        "character": "yui",
        "title": "学校の屋上・黄昏時",
        "situation": "学校の屋上・黄昏時・晴れ・制服(春)",
        "logline": "放課後、ふたりが初めて会った屋上で、初めてのエッチをします。",
        "act": "キャラクターが主人公の上にのり、騎乗位で挿入",
        "finish": "キャラクターのおなかに射精する",
        "voice1": "30014102",
        "voice2": "30014103",
    }


def test_parse_h_episode_tolerates_bom_missing_tags_and_short_rows():
    """BOM、缺标签、缺列都不能抛错:缺的字段为 ``None``,无 HMOVIE 的行跳过。"""
    text = "\ufeff" + _csv(
        ("1001100171", "[HMOVIE:1001100171]\n[COSTUME:tester]"),
        ("1001100172", "[BGM:18001004]\nシチュエーション：屋上・昼"),
        ("1001100173", "[HMOVIE:1001100173]\nシチュエーション：教室・朝"),
    )
    text += "1001100174\r\n"  # 只有一列的残行
    parsed = parse_h_episode(text)

    assert set(parsed) == {"1001100171", "1001100173"}
    assert parsed["1001100171"]["character"] == "tester"
    # 没有情境行时标题退回场景 ID,而不是空标题。
    assert parsed["1001100171"]["title"] == "1001100171"
    assert parsed["1001100171"]["situation"] is None
    assert parsed["1001100171"]["voice1"] is None
    assert parsed["1001100171"]["act"] is None
    assert parsed["1001100173"]["title"] == "教室・朝"


@pytest.mark.parametrize("text", ["", "\ufeff", "chapter,prompt\n"])
def test_parse_h_episode_empty_input_returns_empty_mapping(text):
    """空输出、只有 BOM、只有表头都必须返回空字典。"""
    assert parse_h_episode(text) == {}


def test_parse_h_episode_keeps_raw_costume_suffix_out_of_the_character_key():
    """``COSTUME:yui|10010110010`` 的角色键只取竖线前一段。"""
    parsed = parse_h_episode(_csv(("1001100171", "[HMOVIE:1001100171]\n[COSTUME:rio|10010110011]")))
    assert parsed["1001100171"]["character"] == "rio"


@pytest.mark.parametrize("situation, expected", [
    ("学校の屋上・黄昏時・晴れ・制服(春)", "学校の屋上・黄昏時"),
    ("教室・朝", "教室・朝"),
    ("屋上", "屋上"),
    ("", "1001100171"),
    (None, "1001100171"),
])
def test_scene_title_uses_the_first_two_situation_segments(situation, expected):
    """标题取情境前两段;没有情境时退回场景 ID。"""
    assert scene_title(situation, "1001100171") == expected


def test_character_name_covers_known_unassigned_and_unknown_keys():
    """已知角色给显示名;未归属给专用文案;未知键原样返回。"""
    assert character_name("yui") == CHARACTER_NAMES["yui"]
    assert character_name(UNASSIGNED) == "未归属"
    assert character_name("someone") == "someone"


def test_parse_character_names_reads_key_and_name_columns():
    """fixed_talk.csv 的角色键与完整名进入动态映射,缺名行跳过。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["header"] + [""] * 18)
    full = [""] * 19
    full[1] = "mio"
    full[5] = "美緒"
    full[15] = "美緒"
    full[16] = "mio_full"
    writer.writerow(full)
    keyless = [""] * 19
    keyless[5] = "无键角色"
    writer.writerow(keyless)
    partial = [""] * 19
    partial[1] = "yui"
    writer.writerow(partial)

    names = parse_character_names(buffer.getvalue())

    assert names == {"mio": "美緒", "mio_full": "美緒"}
    assert character_name("mio", names) == "美緒"
    assert character_name("yui", names) == CHARACTER_NAMES["yui"]


def test_parse_character_names_prefers_full_name_column():
    """右侧角色键取第 16 列完整名,不被左侧表的同名角色键污染。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["header"] + [""] * 18)
    row = [""] * 19
    row[1] = "yui"
    row[5] = "春花 ユイ"
    row[15] = "晴木 アオイ"
    row[16] = "aoi"
    writer.writerow(row)

    names = parse_character_names(buffer.getvalue())

    assert names["aoi"] == "晴木 アオイ"
    assert names["yui"] == "春花 ユイ"


@pytest.mark.parametrize("identifier, expected", [
    ("100110010", "yui"),
    ("100210010", "rio"),
    ("100310010", "saki"),
    ("100410010", "hina"),
    ("100510010", "ichika"),
    ("100610010", "rena"),
    ("100710010", "shiori"),
    ("100810010", "aoi"),
    ("999910010", None),
    ("", None),
])
def test_card_character_maps_known_card_prefixes_and_returns_none_for_unknown(identifier, expected):
    """卡片 ID 的四位前缀按角色顺序映射,未知前缀不抛错。"""
    assert card_character(identifier) == expected


def test_card_character_prefix_mapping_follows_character_order():
    """卡片前缀表按 CHARACTER_ORDER 固定对应 1001 到 1008。"""
    assert CARD_CHARACTER_PREFIX == dict(zip(
        ("1001", "1002", "1003", "1004", "1005", "1006", "1007", "1008"),
        CHARACTER_ORDER,
    ))


VOICES = [
    {"id": "30014102", "family": "normal", "file": "assets/voice/aa/30014102.m4a"},
    {"id": "30014102", "family": "adult", "file": "assets/voice/bb/30014102.m4a"},
    {"id": "30014103", "family": "normal", "file": "assets/voice/cc/30014103.m4a"},
]


def test_resolve_voice_prefers_the_adult_library_for_duplicate_ids():
    """同名 ID 在两套库都有时必须取成人库,不能靠列表顺序。"""
    resolved = resolve_voice(VOICES, "30014102")
    assert resolved is not None
    assert resolved["family"] == "adult"
    assert resolved["file"] == "assets/voice/bb/30014102.m4a"


def test_resolve_voice_falls_back_to_normal_when_only_it_has_the_id():
    """成人库没有该 ID 时用 Normal 库的那份。"""
    resolved = resolve_voice(VOICES, "30014103")
    assert resolved is not None
    assert resolved["family"] == "normal"


def test_resolve_voice_returns_none_for_missing_or_absent_ids():
    """没有标签、ID 不存在都返回 ``None``(页面据此禁用按钮)。"""
    assert resolve_voice(VOICES, None) is None
    assert resolve_voice(VOICES, "") is None
    assert resolve_voice(VOICES, "99999999") is None
    assert resolve_voice([], "30014102") is None
