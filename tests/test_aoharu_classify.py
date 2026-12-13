"""Aoharu 资源键分类测试:已接入资源与显式的「不采集」。"""

import pytest

from games.aoharu.classify import (
    FAMILY_ADULT,
    FAMILY_NORMAL,
    classify,
    is_character_thumb_key,
    scene_parts,
    text_section,
    voice_family,
    voice_id,
)


@pytest.mark.parametrize("key, kind, section, group, role", [
    (
        "Assets/Hal.Unity/AA/Adult/SceneAnimationBytes/10011001711.bytes",
        "anim", "scene", "1001100171", "video",
    ),
    (
        "Assets/Hal.Unity/AA/Adult/NSFW_Anime/Thumbnail/1001100171.png",
        "icon", "scene-thumb", "1001100171", "thumbnail",
    ),
    (
        "Assets/Hal.Unity/AA/Adult/NSFW_Anime/Icon/1001100171.png",
        "icon", "scene-icon", "1001100171", "icon",
    ),
    (
        "Assets/Hal.Unity/AA/Adult/Sound/Remote/Voice/30014102.wav",
        "voice", "voice-adult", "3001", "audio",
    ),
    (
        "Assets/Hal.Unity/AA/Normal/Sound/Remote/Voice/30014102.wav",
        "voice", "voice-normal", "3001", "audio",
    ),
    (
        "Assets/Hal.Unity/AA/Normal/Card/FullScreen/100110010.png",
        "icon", "card", "100110010", "card",
    ),
    (
        "Assets/Hal.Unity/AA/Normal/Card/Thumbnail/100110010.png",
        "icon", "card-thumb", "100110010", "card-thumb",
    ),
    (
        "Assets/Hal.Unity/AA/Normal/Photo/FullScreen/1001100101.png",
        "icon", "photo", "100110010", "photo",
    ),
    (
        "Assets/Hal.Unity/AA/Normal/Photo/Thumbnail/1001100101.png",
        "icon", "photo-thumb", "100110010", "photo-thumb",
    ),
    (
        "Assets/Hal.Unity/AA/Prompt/master/h_episode.csv",
        "other", "text-master", "text", "text",
    ),
    (
        "Assets/Goat.Unity/AA/GameText/JA/GameText.csv",
        "other", "text-gametext", "text", "text",
    ),
])
def test_classify_publishes_supported_resource_families(key, kind, section, group, role):
    """已接入资源必须按固定口径落段、落组。"""
    result = classify(key)
    assert result is not None
    assert (result["kind"], result["section"], result["group"], result["role"]) == (
        kind, section, group, role,
    )


@pytest.mark.parametrize("key, expected", [
    (
        "Assets/Hal.Unity/AA/Normal/Card/FullScreen/100110010.png",
        {
            "kind": "icon", "section": "card", "group": "100110010",
            "role": "card", "tags": ["card"],
        },
    ),
    (
        "Assets/Hal.Unity/AA/Normal/Card/Thumbnail/100110010.png",
        {
            "kind": "icon", "section": "card-thumb", "group": "100110010",
            "role": "card-thumb", "tags": ["card-thumb"],
        },
    ),
    (
        "Assets/Hal.Unity/AA/Normal/Photo/FullScreen/1001100101.png",
        {
            "kind": "icon", "section": "photo", "group": "100110010",
            "role": "photo", "tags": ["photo"],
        },
    ),
    (
        "Assets/Hal.Unity/AA/Normal/Photo/Thumbnail/1001100101.png",
        {
            "kind": "icon", "section": "photo-thumb", "group": "100110010",
            "role": "photo-thumb", "tags": ["photo-thumb"],
        },
    ),
])
def test_classify_card_images_returns_the_full_card_contract(key, expected):
    """卡片与スチル使用各自的正式资源段和标签。"""
    assert classify(key) == expected


@pytest.mark.parametrize("key", [
    "Assets/Hal.Unity/AA/Adult/Photo/FullScreen/1001100101.png",
    "Assets/Hal.Unity/AA/Normal/Card/IconTrim/100110010.png",
    "Assets/Hal.Unity/AA/Normal/Card/ThumbnailTrim/100110010.png",
    "Assets/Hal.Unity/AA/Normal/Card/FullScreen/10011001.png",
    "Assets/Hal.Unity/AA/Normal/Card/Thumbnail/1001100100.png",
    "Assets/Hal.Unity/AA/Normal/Card/FullScreen/100110010/sub.png",
    "Assets/Hal.Unity/AA/Normal/Card/Thumbnail/sub/100110010.png",
    "Assets/Hal.Unity/AA/Normal/Photo/FullScreen/100110010.png",
    "Assets/Hal.Unity/AA/Normal/Photo/Thumbnail/1001100101.bytes",
    "Assets/Hal.Unity/AA/Normal/Photo/FullScreen/sub/1001100101.png",
    "Assets/Hal.Unity/AA/Adult/BGM/18001004.ogg",
    "Assets/Hal.Unity/AA/Normal/Background/1800000004.png",
    "Assets/Hal.Unity/AA/Adult/SceneAnimationBytes/1001100171.bytes",
    "Assets/Hal.Unity/AA/Adult/NSFW_Anime/Thumbnail/sub/1001100171.png",
    "Assets/Hal.Unity/AA/Prompt/master/notes.txt",
    "",
])
def test_unknown_or_out_of_scope_keys_are_not_classified(key):
    """范围外的键返回 ``None``,不得伪造 ``other`` 兜底入库。"""
    assert classify(key) is None


@pytest.mark.parametrize("key, expected", [
    ("Assets/Hal.Unity/AA/Adult/NSFW_Anime/Thumbnail/3001.png", True),
    ("Assets/Hal.Unity/AA/Adult/NSFW_Anime/Thumbnail/3008.png", True),
    ("Assets/Hal.Unity/AA/Adult/NSFW_Anime/Thumbnail/1001100171.png", False),
    ("Assets/Hal.Unity/AA/Adult/NSFW_Anime/Thumbnail/9999.png", False),
    ("Assets/Hal.Unity/AA/Adult/NSFW_Anime/Thumbnail/sub/3001.png", False),
    ("Assets/Hal.Unity/AA/Adult/NSFW_Anime/Icon/3001.png", False),
    (None, False),
])
def test_is_character_thumb_key_only_matches_known_role_prefixes(key, expected):
    """只有已知角色前缀的四位缩略图才算范围外封面键。"""
    assert is_character_thumb_key(key) is expected


def test_classify_rejects_non_string_keys():
    """分类器只接受字符串;``None`` / 数字不能抛异常穿透到采集计划。"""
    assert classify(None) is None  # type: ignore[arg-type]
    assert classify(7) is None  # type: ignore[arg-type]


@pytest.mark.parametrize("key, expected", [
    ("Assets/Hal.Unity/AA/Adult/SceneAnimationBytes/10011001711.bytes", ("1001100171", 1)),
    ("Assets/Hal.Unity/AA/Adult/SceneAnimationBytes/10077003713.bytes", ("1007700371", 3)),
    ("Assets/Hal.Unity/AA/Adult/SceneAnimationBytes/1001100171.bytes", None),
    ("Assets/Hal.Unity/AA/Adult/SceneAnimationBytes/10011001710.bytes", ("1001100171", 0)),
    ("Assets/Hal.Unity/AA/Adult/SceneAnimationBytes/10011001714.bytes", ("1001100171", 4)),
    ("Assets/Hal.Unity/AA/Normal/SceneAnimationBytes/10011001711.bytes", None),
])
def test_scene_parts_splits_scene_id_and_segment(key, expected):
    """场景键 = 10 位场景 ID + 1 位片段序号;位数不对一律不认。"""
    assert scene_parts(key) == expected


@pytest.mark.parametrize("key, expected", [
    ("Assets/Hal.Unity/AA/Adult/Sound/Remote/Voice/30014102.wav", "30014102"),
    ("Assets/Hal.Unity/AA/Normal/Sound/Remote/Voice/30013078.wav", "30013078"),
    ("Assets/Hal.Unity/AA/Adult/Sound/Remote/Voice/30014102.ogg", None),
    ("Assets/Hal.Unity/AA/Adult/Sound/Remote/Voice/3001410.wav", None),
])
def test_voice_id_requires_eight_digits_and_wav_name(key, expected):
    """语音 ID 只从 8 位 ``.wav`` 文件名里取。"""
    assert voice_id(key) == expected


def test_voice_family_separates_adult_and_normal_libraries():
    """同名语音 ID 在两套库里是两条记录,必须能分辨来源。"""
    adult = "Assets/Hal.Unity/AA/Adult/Sound/Remote/Voice/30014102.wav"
    normal = "Assets/Hal.Unity/AA/Normal/Sound/Remote/Voice/30014102.wav"
    assert voice_family(adult) == FAMILY_ADULT
    assert voice_family(normal) == FAMILY_NORMAL
    assert voice_family("Assets/Hal.Unity/AA/Adult/Sound/Remote/Voice/30014102.ogg") is None
    assert voice_family("Assets/Hal.Unity/AA/Adult/Sound/Remote/Se/x.wav") is None


def test_text_section_marks_master_csv_and_game_text():
    """静态文本靠分区名区分主数据与 GameText。"""
    assert text_section("Assets/Hal.Unity/AA/Prompt/master/h_episode.csv") == "text-master"
    assert text_section("Assets/Goat.Unity/AA/GameText/JA/GameText.csv") == "text-gametext"
    assert text_section("Assets/Hal.Unity/AA/Prompt/master/h_episode.json") is None
    assert text_section("Assets/Goat.Unity/AA/GameText/EN/GameText.csv") is None
