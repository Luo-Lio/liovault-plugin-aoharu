"""Aoharu GameModule 契约、采集计划与派生目录测试(全部离线)。"""

import csv
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from core.catalog.addressables import Catalog
from core.library.schema import GenerationIndex, IndexEntry, LibraryFile, SourceRef
from games.aoharu import module as aoharu
from games.aoharu.module import AoharuModule
from tests.fixtures_catalog import key_str, synthetic_catalog

CATALOG_HASH = "a" * 64
AA = "Assets/Hal.Unity/AA/"

SCENE_KEYS = [
    AA + "Adult/SceneAnimationBytes/10011001711.bytes",
    AA + "Adult/SceneAnimationBytes/10011001712.bytes",
    AA + "Adult/SceneAnimationBytes/10011001713.bytes",
    AA + "Adult/SceneAnimationBytes/10011001721.bytes",
    AA + "Adult/SceneAnimationBytes/10011001722.bytes",
    AA + "Adult/SceneAnimationBytes/10021001711.bytes",
]
THUMB_KEY = AA + "Adult/NSFW_Anime/Thumbnail/1001100171.png"
ICON_KEY = AA + "Adult/NSFW_Anime/Icon/1001100171.png"
VOICE_ADULT = AA + "Adult/Sound/Remote/Voice/30014102.wav"
VOICE_NORMAL_DUP = AA + "Normal/Sound/Remote/Voice/30014102.wav"
OUT_OF_SCOPE = AA + "Adult/Photo/FullScreen/1001100101.png"
MASTER_KEY = AA + "Prompt/master/h_episode.csv"


def _catalog_bytes(mapping: dict[str, str]) -> bytes:
    """按 ``资源键 -> bundle`` 组装一份能被 :class:`Catalog` 真实解析的清单。

    每个不同的 bundle 先占一个键位(``bundle_of_ordinal`` 对 ``.bundle`` 字符串
    直接返回原名),资源键条目的依赖列指向自己的 bundle 键位。

    Args:
        mapping: 资源键到 bundle 名。

    Returns:
        bytes: catalog JSON 字节。

    复杂度:
        时间/空间 O(键数)。
    """
    bundles = sorted(set(mapping.values()))
    keys: list[tuple[str, object]] = [("str", name) for name in bundles]
    keys.extend(("str", name) for name in mapping)
    offsets: list[int] = []
    offset = 0
    for _, value in keys:
        offsets.append(offset)
        offset += len(key_str(value))

    # 每个 bundle 键也要有自己的桶与一条 bundle provider 条目:``Catalog.keys``
    # 只收录出现在桶里的键,依赖列用的序号是这份键表的下标。
    entries: list[tuple[int, ...]] = [
        (0, 0, 0, 0, 0, ordinal, 0) for ordinal in range(len(bundles))
    ]
    buckets: dict[int, list[int]] = {
        offsets[ordinal]: [ordinal] for ordinal in range(len(bundles))
    }
    for position, name in enumerate(mapping):
        ordinal = len(bundles) + position
        bundle_ordinal = bundles.index(mapping[name])
        buckets[offsets[ordinal]] = [len(entries)]
        entries.append((0, 1, bundle_ordinal, 0, 0, ordinal, 0))
    return synthetic_catalog(
        keys=keys,
        buckets=buckets,
        entries=entries,
        providers=["AssetBundleProvider", "BundledAssetProvider"],
    )


def _file(path: str, role: str, byte_count: int = 1) -> LibraryFile:
    """构造一条文件记录(内容不入盘,仅供索引使用)。"""
    return LibraryFile(path, role, byte_count, hashlib.sha256(path.encode()).hexdigest())


def _entry(
    key: str,
    kind: str,
    group: str,
    role: str,
    path: str,
    tags: list[str],
    byte_count: int = 1,
) -> IndexEntry:
    """构造一条完整的索引条目。"""
    return IndexEntry(
        key=key,
        kind=kind,
        group=group,
        tags=tags,
        files=[_file(path, role, byte_count)],
        source_bundles=[],
        depends_on=[],
        complete=True,
        ext={},
    )


def _card_entry(
    identifier: str,
    section: str,
    path: str | None,
    byte_count: int | None = None,
) -> IndexEntry:
    """构造一条卡片索引记录;空路径表示索引条目没有导出文件。"""
    role = "card" if section == "card" else "card-thumb"
    files = [
        _file(path, role, 0 if byte_count is None else byte_count)
    ] if path is not None else []
    return IndexEntry(
        key=(AA + "Normal/Card/FullScreen/" if section == "card" else
             AA + "Normal/Card/Thumbnail/") + identifier + ".png",
        kind="icon",
        group=identifier,
        tags=[section],
        files=files,
        source_bundles=[],
        depends_on=[],
        complete=bool(files),
        ext={},
    )


def _photo_entry(
    identifier: str,
    section: str,
    path: str | None,
    byte_count: int | None = None,
) -> IndexEntry:
    """构造一条スチル索引记录;``identifier`` 是 11 位图 ID。"""
    role = "photo" if section == "photo" else "photo-thumb"
    files = [
        _file(path, role, 0 if byte_count is None else byte_count)
    ] if path is not None else []
    return IndexEntry(
        key=(AA + "Normal/Photo/FullScreen/" if section == "photo" else
             AA + "Normal/Photo/Thumbnail/") + identifier + ".png",
        kind="icon",
        group=identifier[:9],
        tags=[section],
        files=files,
        source_bundles=[],
        depends_on=[],
        complete=bool(files),
        ext={},
    )


_H_ROWS = [
    ("1001100171", "[COSTUME:yui|10010110010]\n[HMOVIE:1001100171]\n[VOICE1:30014102]\n"
                   "[VOICE2:30014103]\nシチュエーション：学校の屋上・黄昏時・晴れ・制服(春)\n"
                   "ログライン：放課後、屋上で。\n【性行為】騎乗位で挿入\n【絶頂】おなかに射精する"),
    ("1001100172", "[COSTUME:yui|10010110010]\n[HMOVIE:1001100172]\n[VOICE1:30014102]\n"
                   "シチュエーション：校庭・放課後\n【性行為】バックで挿入"),
    ("1002100171", "[COSTUME:rio|10010110010]\n[HMOVIE:1002100171]\n"
                   "シチュエーション：駅前・夜"),
]


def _episode_csv(rows: list[tuple[str, str]]) -> str:
    """把 ``(chapter, prompt)`` 行写成 ``h_episode.csv`` 文本。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["chapter", "prompt"])
    writer.writerows(rows)
    return buffer.getvalue()


H_EPISODE = _episode_csv(_H_ROWS)


def _generation(
    root: Path,
    *,
    episode_text: str = H_EPISODE,
    talk_text: str | None = None,
) -> GenerationIndex:
    """在 ``root`` 下铺一份最小代际并返回其索引。

    Args:
        root: 代际根目录。
        episode_text: ``h_episode.csv`` 内容。
        talk_text: 可选的 ``fixed_talk.csv`` 内容;提供时登记为文本条目。

    Returns:
        GenerationIndex: 与盘上文件对应的代际索引。

    复杂度:
        时间/空间 O(条目数 + 文本大小)。
    """
    entries = [
        _entry(key, "anim", key.rsplit("/", 1)[-1][:-6], "video",
               f"assets/anim/{key.rsplit('/', 1)[-1][:-6]}.mp4", ["scene", "archive-order"])
        for key in SCENE_KEYS
    ]
    entries.append(_entry(THUMB_KEY, "icon", "1001100171", "thumbnail",
                          "assets/icon/1001100171.png", ["scene-thumb"]))
    entries.append(_entry(ICON_KEY, "icon", "1001100171", "icon",
                          "assets/icon/icon-1001100171.png", ["scene-icon"]))
    entries.append(_entry(VOICE_ADULT, "voice", "3001", "audio",
                          "assets/voice/adult/30014102.m4a", ["voice", "adult"]))
    entries.append(_entry(VOICE_NORMAL_DUP, "voice", "3001", "audio",
                          "assets/voice/normal/30014102.m4a", ["voice", "normal"]))
    entries.append(_entry(MASTER_KEY, "other", "text", "text",
                          "text/master/h_episode.csv", ["text", "text-master"]))
    (root / "text" / "master").mkdir(parents=True, exist_ok=True)
    (root / "text" / "master" / "h_episode.csv").write_text(episode_text, encoding="utf-8")
    if talk_text is not None:
        talk_key = AA + "Prompt/master/fixed_talk.csv"
        entries.append(_entry(talk_key, "other", "text", "text",
                              "text/master/fixed_talk.csv", ["text", "text-master"]))
        (root / "text" / "master" / "fixed_talk.csv").write_text(
            talk_text, encoding="utf-8"
        )
    return GenerationIndex(1, "aoharu", "g0001", SourceRef("appv110", CATALOG_HASH), entries)


def test_module_exposes_every_contract_method_and_defers_the_unsupported_ones():
    """7 个契约方法必须齐备;不支持的三个显式抛 ``NotImplementedError``。"""
    module = aoharu.MODULE
    for name in ("discover", "parse_catalog", "classify", "plan_dependencies",
                 "convert", "build_story", "native_ui"):
        assert callable(getattr(module, name))

    with pytest.raises(NotImplementedError):
        module.convert(None, None)
    with pytest.raises(NotImplementedError):
        module.build_story(None)
    with pytest.raises(NotImplementedError):
        module.native_ui()


def test_module_declares_only_the_sections_it_publishes():
    """段名清单与分类器一一对应,不多也不少。"""
    assert aoharu.MODULE.known_sections() == {
        "scene", "scene-thumb", "scene-icon", "voice-adult", "voice-normal",
        "text-master", "text-gametext", "card", "card-thumb", "photo", "photo-thumb",
    }


def test_discover_requires_a_catalog_snapshot():
    """没有 catalog 时必须报错,不能返回一份空身份。"""
    with pytest.raises(RuntimeError, match="catalog"):
        AoharuModule().discover(aoharu.Ctx())


def test_discover_reports_offline_identity_and_official_url():
    """离线快照给不可达的本地身份;配了 CDN 才给官方只读地址。"""
    raw = b'{"m_KeyDataString":"","m_BucketDataString":""}'
    offline = AoharuModule(catalog_bytes=raw, asset_version="appv110")
    doc = offline.discover(aoharu.Ctx())
    assert doc["asset_version"] == "appv110"
    assert doc["catalog_url"] == (
        "offline-snapshot://appv110/" + hashlib.sha256(raw).hexdigest()
    )

    online = AoharuModule(catalog_bytes=raw, cdn_base="https://example.invalid/x")
    assert online.discover(aoharu.Ctx())["catalog_url"].endswith(
        "/appv111/ContentAssets/WebGL/catalog_appv111.json"
    )


def test_parse_catalog_returns_a_usable_catalog():
    """catalog 解析走公共实现,不是自造的字典。"""
    catalog = AoharuModule.parse_catalog(_catalog_bytes({SCENE_KEYS[0]: "s.bundle"}))
    assert isinstance(catalog, Catalog)
    assert catalog.key_to_bundle() == {SCENE_KEYS[0]: "s.bundle"}


def test_plan_dependencies_keeps_classified_keys_and_drops_the_rest():
    """计划只含本期资源;范围外的键不进入下载计划。"""
    mapping = {
        SCENE_KEYS[0]: "scene.bundle",
        THUMB_KEY: "thumb.bundle",
        VOICE_ADULT: "voice.bundle",
        OUT_OF_SCOPE: "photo.bundle",
    }
    module = AoharuModule(catalog_bytes=_catalog_bytes(mapping))
    plan = module.plan_dependencies()
    planned = {entry.key: entry for entry in plan.entries}

    assert set(planned) == {SCENE_KEYS[0], THUMB_KEY, VOICE_ADULT}
    scene = planned[SCENE_KEYS[0]]
    assert (scene.kind, scene.section, scene.group, scene.role) == (
        "anim", "scene", "1001100171", "video",
    )
    assert scene.tags == ["scene", "archive-order", "1"]
    assert scene.bundle_refs[0].name == "scene.bundle"
    # 离线快照不生成可下载地址。
    assert scene.bundle_refs[0].url == ""


def test_plan_dependencies_uses_cdn_base_when_configured():
    """配置 CDN 根时,计划里的 bundle 地址是它加包名。"""
    module = AoharuModule(
        catalog_bytes=_catalog_bytes({SCENE_KEYS[0]: "scene.bundle"}),
        cdn_base="https://example.invalid/cdn/",
    )
    plan = module.plan_dependencies()
    assert plan.entries[0].bundle_refs[0].url == "https://example.invalid/cdn/scene.bundle"


def test_build_derived_emits_identity_and_the_scene_archive(tmp_path):
    """派生目录必须有代际身份、按角色分组、按资源 ID 排序并标注档案序号。"""
    index = _generation(tmp_path)
    payloads = aoharu.MODULE.build_derived(index, tmp_path)

    assert list(payloads) == ["catalog.json"]
    doc = json.loads(payloads["catalog.json"].decode("utf-8"))
    assert doc["schema"] == 1
    assert doc["game"] == "aoharu"
    assert doc["generation"] == "g0001"
    assert doc["source"] == {"asset_version": "appv110", "catalog_hash": CATALOG_HASH}
    assert doc["source_mode"] == "offline_snapshot"
    assert doc["order"] == "archive"

    # yui 在角色顺序表里排第一,含 2 段场景;rio 只有 1 段。
    assert [item["key"] for item in doc["characters"]] == ["yui", "rio"]
    assert [item["order"] for item in doc["characters"]] == [1, 2]
    assert [item["name"] for item in doc["characters"]][0].startswith("春花")
    assert [item["scene_count"] for item in doc["characters"]] == [2, 1]

    yui_first = doc["scenes"][0]
    assert yui_first["id"] == "1001100171"
    assert yui_first["character"] == "yui"
    assert yui_first["title"] == "学校の屋上・黄昏時"
    assert yui_first["act"] == "騎乗位で挿入"
    assert yui_first["finish"] == "おなかに射精する"
    assert [segment["n"] for segment in yui_first["segments"]] == [1, 2, 3]
    assert yui_first["missing_segments"] == []
    assert yui_first["thumb"] == "assets/icon/1001100171.png"
    assert yui_first["icon"] == "assets/icon/icon-1001100171.png"
    assert yui_first["archive_index"] == 1 and yui_first["archive_total"] == 2

    # 4 个双库 ID 之一:成人库优先,不能被 Normal 覆盖。
    assert yui_first["voice1"] == {
        "id": "30014102", "family": "adult", "file": "assets/voice/adult/30014102.m4a",
    }
    # 只有标签、没有文件的语音保留 ID 并把 file 置空(页面据此禁用)。
    assert yui_first["voice2"] == {"id": "30014103", "family": None, "file": None}

    second = doc["scenes"][1]
    assert second["id"] == "1001100172"
    assert second["archive_index"] == 2 and second["archive_total"] == 2
    assert second["missing_segments"] == [3]
    assert second["thumb"] is None

    third = doc["scenes"][2]
    assert third["character"] == "rio"
    assert third["archive_index"] == 1 and third["archive_total"] == 1

    assert doc["totals"] == {
        "characters": 2,
        "scenes": 3,
        "segments": 6,
        "voices": 2,
        "voices_resolved": 1,
        "scenes_missing_segments": 2,
        "scenes_missing_thumb": 2,
        "scenes_missing_icon": 2,
        "cards": 0,
        "cards_missing_thumb": 0,
        "photos": 0,
        "photos_missing_thumb": 0,
    }
    # 紧凑 JSON + 末尾换行,便于与 DOTABYSS 派生文档对照。
    assert payloads["catalog.json"].endswith(b"}\n")


def test_build_derived_tracks_fourth_segment_and_dynamic_gaps(tmp_path):
    """四段场景保留第 4 段;缺口序号按实际最大片段顺延,不只检查 1..3。"""
    index = _generation(tmp_path)
    index.entries.append(_entry(
        AA + "Adult/SceneAnimationBytes/10011001714.bytes",
        "anim", "10011001714", "video", "assets/anim/10011001714.mp4",
        ["scene", "archive-order"],
    ))
    index.entries.append(_entry(
        AA + "Adult/SceneAnimationBytes/10011001726.bytes",
        "anim", "10011001726", "video", "assets/anim/10011001726.mp4",
        ["scene", "archive-order"],
    ))

    doc = json.loads(aoharu.MODULE.build_derived(index, tmp_path)["catalog.json"])

    four = next(row for row in doc["scenes"] if row["id"] == "1001100171")
    assert [segment["n"] for segment in four["segments"]] == [1, 2, 3, 4]
    assert four["missing_segments"] == []
    gap = next(row for row in doc["scenes"] if row["id"] == "1001100172")
    assert [segment["n"] for segment in gap["segments"]] == [1, 2, 6]
    assert gap["missing_segments"] == [3, 4, 5]


def test_build_derived_uses_fixed_talk_names_for_new_characters(tmp_path):
    """代码映射落后时,本代 fixed_talk.csv 的角色名进入派生目录。"""
    episode = _episode_csv([
        ("1001100171", "[COSTUME:mio|10010110010]\n[HMOVIE:1001100171]\n"
                       "シチュエーション：駅前・夜"),
    ])
    talk_rows = [
        [""] * 17,
        [""] * 17,
    ]
    talk_rows[1][1] = "mio"
    talk_rows[1][5] = "美緒"
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerows(talk_rows)
    talk_text = buffer.getvalue()

    index = _generation(tmp_path, episode_text=episode, talk_text=talk_text)
    doc = json.loads(aoharu.MODULE.build_derived(index, tmp_path)["catalog.json"])

    names = {item["key"]: item["name"] for item in doc["characters"]}
    assert names["mio"] == "美緒"


def test_build_derived_emits_sorted_cards_with_character_paths_sizes_and_totals(tmp_path):
    """卡片按 ID 排序,支持单边缺件与未知角色,字节数来自索引文件。

    索引里登记了卡片却一张图都没导出时按缺口省略,不把空条目交给观看层。
    """
    index = _generation(tmp_path)
    cards = [
        _card_entry("100710003", "card", "assets/icon/sha00007/100710003.png", 7),
        _card_entry("100210020", "card-thumb", "assets/icon/sha00008/100210020.png", 8),
        _card_entry("999910001", "card", None),
        _card_entry("999910002", "card", "assets/icon/sha00009/999910002.png", 9),
        _card_entry("100110010", "card-thumb", "assets/icon/sha00002/100110010.png", 55240),
        _card_entry("100110010", "card", "assets/icon/sha00001/100110010.png", 1040252),
    ]
    index = GenerationIndex(1, "aoharu", "g0001", index.source, index.entries + cards)

    doc = json.loads(aoharu.MODULE.build_derived(index, tmp_path)["catalog.json"])

    assert doc["cards"] == [
        {
            "id": "100110010", "character": "yui",
            "full": "assets/icon/sha00001/100110010.png",
            "thumb": "assets/icon/sha00002/100110010.png",
            "bytes": 1040252, "thumb_bytes": 55240,
        },
        {
            "id": "100210020", "character": "rio", "full": None,
            "thumb": "assets/icon/sha00008/100210020.png",
            "bytes": None, "thumb_bytes": 8,
        },
        {
            "id": "100710003", "character": "shiori",
            "full": "assets/icon/sha00007/100710003.png", "thumb": None,
            "bytes": 7, "thumb_bytes": None,
        },
        {
            "id": "999910002", "character": None,
            "full": "assets/icon/sha00009/999910002.png", "thumb": None,
            "bytes": 9, "thumb_bytes": None,
        },
    ]
    assert all(card["id"] != "999910001" for card in doc["cards"])
    assert doc["totals"]["cards"] == 4
    assert doc["totals"]["cards_missing_thumb"] == 2


@pytest.mark.parametrize(("section", "expected_error"), [
    ("card", "卡片原图重复"),
    ("card-thumb", "卡片缩略图重复"),
])
def test_build_derived_rejects_duplicate_card_files(tmp_path, section, expected_error):
    """同一 ID 的原图或缩略图重复时必须中止派生目录生成。"""
    index = _generation(tmp_path)
    duplicate = _card_entry("100110010", section, "assets/icon/sha00001/100110010.png", 3)
    bad = GenerationIndex(1, "aoharu", "g0001", index.source, index.entries + [duplicate, duplicate])

    with pytest.raises(ValueError, match=expected_error):
        aoharu.MODULE.build_derived(bad, tmp_path)


def test_build_derived_emits_photos_with_parent_card_and_totals(tmp_path):
    """スチル按图 ID 排序并挂回所属卡片,空条目与缺缩略图按卡片同一口径处理。"""
    index = _generation(tmp_path)
    photos = [
        _photo_entry("1001100102", "photo", "assets/icon/sha00012/1001100102.png", 1889804),
        _photo_entry("1001100102", "photo-thumb", "assets/icon/sha00013/1001100102.png", 41000),
        _photo_entry("1002100201", "photo", "assets/icon/sha00014/1002100201.png", 900),
        _photo_entry("9999100011", "photo", None),
    ]
    index = GenerationIndex(1, "aoharu", "g0001", index.source, index.entries + photos)

    doc = json.loads(aoharu.MODULE.build_derived(index, tmp_path)["catalog.json"])

    assert doc["photos"] == [
        {
            "id": "1001100102", "card": "100110010", "character": "yui",
            "full": "assets/icon/sha00012/1001100102.png",
            "thumb": "assets/icon/sha00013/1001100102.png",
            "bytes": 1889804, "thumb_bytes": 41000,
        },
        {
            "id": "1002100201", "card": "100210020", "character": "rio",
            "full": "assets/icon/sha00014/1002100201.png",
            "thumb": None, "bytes": 900, "thumb_bytes": None,
        },
    ]
    assert doc["totals"]["photos"] == 2
    assert doc["totals"]["photos_missing_thumb"] == 1


def test_build_derived_shows_new_scene_card_and_photo_with_thumbnails_only(tmp_path):
    """轻量更新只取缩略图时,新增场景、卡片与スチル都出现在派生目录。"""
    episode = _episode_csv(_H_ROWS + [
        (
            "1001100174",
            "[COSTUME:yui|10010110010]\n[HMOVIE:1001100174]\n"
            "シチュエーション：屋上・朝\n【性行為】立位で挿入",
        ),
    ])
    index = _generation(tmp_path, episode_text=episode)
    assets = [
        _entry(AA + "Adult/NSFW_Anime/Thumbnail/1001100174.png", "icon", "1001100174",
               "thumbnail", "assets/icon/sha00021/1001100174.png", ["scene-thumb"]),
        _entry(AA + "Adult/NSFW_Anime/Icon/1001100174.png", "icon", "1001100174",
               "icon", "assets/icon/sha00022/icon-1001100174.png", ["scene-icon"]),
        _card_entry("100110019", "card-thumb", "assets/icon/sha00023/100110019.png", 23),
        _photo_entry("1001100192", "photo-thumb", "assets/icon/sha00024/1001100192.png", 24),
    ]
    index = GenerationIndex(1, "aoharu", "g0001", index.source, index.entries + assets)

    doc = json.loads(aoharu.MODULE.build_derived(index, tmp_path)["catalog.json"])

    scene = next(row for row in doc["scenes"] if row["id"] == "1001100174")
    assert scene["thumb"] == "assets/icon/sha00021/1001100174.png"
    assert scene["icon"] == "assets/icon/sha00022/icon-1001100174.png"
    card = next(row for row in doc["cards"] if row["id"] == "100110019")
    assert card["full"] is None
    assert card["thumb"] == "assets/icon/sha00023/100110019.png"
    photo = next(row for row in doc["photos"] if row["id"] == "1001100192")
    assert photo["card"] == "100110019"
    assert photo["full"] is None
    assert photo["thumb"] == "assets/icon/sha00024/1001100192.png"


def test_build_derived_includes_metadata_only_scenes_with_metadata_fields(tmp_path):
    """只有 h_episode 元数据的场景也进入档案,并保留设定、角色与语音引用。"""
    episode = _episode_csv(_H_ROWS + [
        (
            "1001100173",
            "[COSTUME:yui|10010110010]\n[HMOVIE:1001100173]\n"
            "[VOICE1:30014102]\n[VOICE2:30014103]\n"
            "シチュエーション：図書室・深夜\nログライン：閉館後の図書室。\n"
            "【性行為】手で愛撫\n【絶頂】胸に射精する",
        ),
    ])
    index = _generation(tmp_path, episode_text=episode)

    doc = json.loads(aoharu.MODULE.build_derived(index, tmp_path)["catalog.json"])

    scene = next(row for row in doc["scenes"] if row["id"] == "1001100173")
    assert scene["segments"] == []
    assert scene["missing_segments"] == [1, 2, 3]
    assert scene["title"] == "図書室・深夜"
    assert scene["character"] == "yui"
    assert scene["logline"] == "閉館後の図書室。"
    assert scene["act"] == "手で愛撫"
    assert scene["finish"] == "胸に射精する"
    assert scene["voice1"] == {
        "id": "30014102", "family": "adult", "file": "assets/voice/adult/30014102.m4a",
    }
    assert scene["voice2"] == {"id": "30014103", "family": None, "file": None}
    assert scene["archive_index"] == 3
    assert scene["archive_total"] == 3
    assert next(row for row in doc["characters"] if row["key"] == "yui")["scene_count"] == 3


def test_build_derived_includes_card_and_photo_only_characters(tmp_path):
    """只在卡片或スチル中出现的角色进入角色目录,场景数为零。"""
    index = _generation(tmp_path)
    assets = [
        _card_entry("100310010", "card-thumb", "assets/icon/saki/100310010.png", 10),
        _photo_entry("1008100101", "photo", "assets/icon/aoi/1008100101.png", 11),
    ]
    index = GenerationIndex(1, "aoharu", "g0001", index.source, index.entries + assets)

    doc = json.loads(aoharu.MODULE.build_derived(index, tmp_path)["catalog.json"])

    characters = {row["key"]: row for row in doc["characters"]}
    assert characters["saki"]["scene_count"] == 0
    assert characters["aoi"]["scene_count"] == 0
    assert next(row for row in doc["cards"] if row["id"] == "100310010")["character"] == "saki"
    assert next(row for row in doc["photos"] if row["id"] == "1008100101")["character"] == "aoi"


def test_build_derived_maps_new_card_and_photo_prefixes_from_metadata(tmp_path):
    """静态映射没有的新前缀从本代场景 metadata 归属到新角色。"""
    episode = _episode_csv(_H_ROWS + [
        ("1009100171", "[COSTUME:mio|10010110010]\n[HMOVIE:1009100171]\n"),
    ])
    talk_rows = [[""] * 17, [""] * 17]
    talk_rows[1][1] = "mio"
    talk_rows[1][5] = "美緒"
    talk_buffer = io.StringIO()
    csv.writer(talk_buffer).writerows(talk_rows)
    index = _generation(tmp_path, episode_text=episode, talk_text=talk_buffer.getvalue())
    assets = [
        _card_entry("100910010", "card-thumb", "assets/icon/mio/card.png", 12),
        _photo_entry("1009100101", "photo", "assets/icon/mio/photo.png", 13),
    ]
    index = GenerationIndex(1, "aoharu", "g0001", index.source, index.entries + assets)

    doc = json.loads(aoharu.MODULE.build_derived(index, tmp_path)["catalog.json"])

    characters = {row["key"]: row for row in doc["characters"]}
    assert characters["mio"]["name"] == "美緒"
    assert next(row for row in doc["cards"] if row["id"] == "100910010")["character"] == "mio"
    assert next(row for row in doc["photos"] if row["id"] == "1009100101")["character"] == "mio"


@pytest.mark.parametrize(("section", "expected_error"), [
    ("photo", "スチル原图重复"),
    ("photo-thumb", "スチル缩略图重复"),
])
def test_build_derived_rejects_duplicate_photo_files(tmp_path, section, expected_error):
    """同一スチル的原图或缩略图重复时中止派生,不静默覆盖。"""
    index = _generation(tmp_path)
    duplicate = _photo_entry("1001100101", section, "assets/icon/sha00011/1001100101.png", 3)
    bad = GenerationIndex(1, "aoharu", "g0001", index.source, index.entries + [duplicate, duplicate])

    with pytest.raises(ValueError, match=expected_error):
        aoharu.MODULE.build_derived(bad, tmp_path)


def test_build_derived_rejects_a_generation_without_the_episode_table(tmp_path):
    """缺 ``h_episode.csv`` 时整份派生失败,不用场景 ID 冒充标题。"""
    index = _generation(tmp_path)
    (tmp_path / "text" / "master" / "h_episode.csv").unlink()
    with pytest.raises(ValueError, match="h_episode.csv"):
        aoharu.MODULE.build_derived(index, tmp_path)


def test_build_derived_rejects_duplicate_segments_and_images(tmp_path):
    """同一场景重复片段序号或重复封面必须报错,不能静默覆盖。"""
    index = _generation(tmp_path)
    duplicate = _entry(
        SCENE_KEYS[0], "anim", "1001100171", "video", "assets/anim/dup.mp4", ["scene"],
    )
    bad = GenerationIndex(1, "aoharu", "g0001", index.source, index.entries + [duplicate])
    with pytest.raises(ValueError, match="片段序号重复"):
        aoharu.MODULE.build_derived(bad, tmp_path)

    duplicate_thumb = _entry(
        THUMB_KEY, "icon", "1001100171", "thumbnail", "assets/icon/dup.png", ["scene-thumb"],
    )
    bad = GenerationIndex(1, "aoharu", "g0001", index.source, index.entries + [duplicate_thumb])
    with pytest.raises(ValueError, match="封面重复"):
        aoharu.MODULE.build_derived(bad, tmp_path)


@pytest.mark.parametrize("game, generation, source", [
    ("dotabyss", "g0001", SourceRef("appv110", CATALOG_HASH)),
    ("aoharu", "", SourceRef("appv110", CATALOG_HASH)),
    ("aoharu", "g0001", SourceRef("", CATALOG_HASH)),
    ("aoharu", "g0001", SourceRef("appv110", "not-a-sha")),
])
def test_build_derived_rejects_invalid_generation_identity(tmp_path, game, generation, source):
    """身份字段不合法时拒绝生成派生文档。"""
    index = _generation(tmp_path)
    bad = GenerationIndex(1, game, generation, source, index.entries)
    with pytest.raises(ValueError, match="Aoharu 派生数据"):
        aoharu.MODULE.build_derived(bad, tmp_path)


def test_build_derived_places_unattributed_scenes_under_a_synthetic_group(tmp_path):
    """``h_episode`` 里没有的片段也要出现,归到「未归属」而不是被丢掉。"""
    index = _generation(tmp_path, episode_text="chapter,prompt\n")
    doc = json.loads(aoharu.MODULE.build_derived(index, tmp_path)["catalog.json"])
    assert doc["characters"] == [
        {"key": "unassigned", "name": "未归属", "order": 1, "scene_count": 3},
    ]
    assert {scene["character"] for scene in doc["scenes"]} == {"unassigned"}
    assert [scene["title"] for scene in doc["scenes"]] == [
        "1001100171", "1001100172", "1002100171",
    ]


def test_update_tool_can_be_imported_before_module():
    """更新检查先载入 ``aoharu_update`` 时不得因反向导入 ``tasks`` 循环。"""
    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo))
    from workspace_paths import main_root

    main = main_root(repo)
    script = (
        "import sys;"
        f"sys.path.insert(0, {str(main)!r});"
        f"sys.path.insert(0, {str(repo)!r});"
        "import games;"
        f"games.__path__.insert(0, {str(repo)!r});"
        "from games.aoharu.tools import aoharu_update;"
        "print(aoharu_update.DEFAULT_WORKERS)"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=repo,
        env={**os.environ, "LIOVAULT_ROOT": str(main)},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "6"
