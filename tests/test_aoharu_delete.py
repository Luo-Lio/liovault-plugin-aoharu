# -*- coding: utf-8 -*-
"""Aoharu 资源删除：选择校验、删除计划与派生目录过滤测试（全部离线）。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

import pytest

from core.library.schema import GenerationIndex, IndexEntry, LibraryFile, SourceRef
from games.aoharu import module as aoharu

CATALOG_HASH = "b" * 64
AA = "Assets/Hal.Unity/AA/"
GAMETEXT_KEY = "Assets/Goat.Unity/AA/GameText/JA/GameText.csv"
TEXT_KEYS = {AA + "Prompt/master/h_episode.csv", GAMETEXT_KEY}

YUI_SCENES = ("1001100171", "1001100172")
RIO_SCENE = "1002100171"

_EPISODE_ROWS = [
    (
        "1001100171",
        "[COSTUME:yui|10010110010]\n[HMOVIE:1001100171]\n[VOICE1:30014102]\n"
        "[VOICE2:30014104]\nシチュエーション：学校の屋上・黄昏時",
    ),
    (
        "1001100172",
        "[COSTUME:yui|10010110010]\n[HMOVIE:1001100172]\n[VOICE1:30014102]\n"
        "[VOICE2:30014105]\nシチュエーション：校庭・放課後",
    ),
    (
        "1002100171",
        "[COSTUME:rio|10010110010]\n[HMOVIE:1002100171]\n"
        "シチュエーション：駅前・夜",
    ),
]


def _file(path: str, role: str) -> LibraryFile:
    """构造一条文件记录(内容不入盘,仅供索引使用)。"""
    return LibraryFile(path, role, 1, hashlib.sha256(path.encode()).hexdigest())


def _entry(
    key: str, kind: str, group: str, role: str, path: str, tags: list[str]
) -> IndexEntry:
    """构造一条完整的索引条目。"""
    return IndexEntry(
        key=key,
        kind=kind,
        group=group,
        tags=list(tags),
        files=[_file(path, role)],
        source_bundles=[],
        depends_on=[],
        complete=True,
        ext={},
    )


def _scene_keys(scene_id: str) -> list[str]:
    """场景三个片段的资源键。"""
    return [
        AA + f"Adult/SceneAnimationBytes/{scene_id}{number}.bytes"
        for number in (1, 2, 3)
    ]


def _thumb_key(scene_id: str) -> str:
    return AA + f"Adult/NSFW_Anime/Thumbnail/{scene_id}.png"


def _icon_key(scene_id: str) -> str:
    return AA + f"Adult/NSFW_Anime/Icon/{scene_id}.png"


def _voice_key(family: str, identifier: str) -> str:
    folder = "Adult" if family == "adult" else "Normal"
    return AA + f"{folder}/Sound/Remote/Voice/{identifier}.wav"


def _card_key(section: str, identifier: str) -> str:
    folder = "FullScreen" if section == "card" else "Thumbnail"
    return AA + f"Normal/Card/{folder}/{identifier}.png"


def _photo_key(section: str, identifier: str) -> str:
    folder = "FullScreen" if section == "photo" else "Thumbnail"
    return AA + f"Normal/Photo/{folder}/{identifier}.png"


def _episode_csv(rows: list[tuple[str, str]] | None = None) -> str:
    """把 ``(chapter, prompt)`` 行写成 ``h_episode.csv`` 文本。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["chapter", "prompt"])
    writer.writerows(rows if rows is not None else _EPISODE_ROWS)
    return buffer.getvalue()


def _generation(
    root: Path, extra_rows: list[tuple[str, str]] | None = None
) -> GenerationIndex:
    """在 ``root`` 下铺一份含场景、语音、卡片、スチル与文本的最小代际。"""
    entries: list[IndexEntry] = []
    for scene_id in (*YUI_SCENES, RIO_SCENE):
        for key in _scene_keys(scene_id):
            name = key.rsplit("/", 1)[-1].split(".", 1)[0]
            entries.append(_entry(
                key, "anim", name, "video", f"assets/anim/{name}.mp4",
                ["scene", "archive-order"],
            ))
        entries.append(_entry(
            _thumb_key(scene_id), "icon", scene_id, "thumbnail",
            f"assets/icon/thumb-{scene_id}.png", ["scene-thumb"],
        ))
        entries.append(_entry(
            _icon_key(scene_id), "icon", scene_id, "icon",
            f"assets/icon/icon-{scene_id}.png", ["scene-icon"],
        ))
    for family, identifier in (
        ("adult", "30014102"),
        ("normal", "30014102"),
        ("adult", "30014104"),
        ("adult", "30014105"),
        ("normal", "30014105"),
    ):
        entries.append(_entry(
            _voice_key(family, identifier), "voice", identifier[:4], "audio",
            f"assets/voice/{family}/{identifier}.m4a", ["voice", family],
        ))
    for identifier in ("100110010", "100210020"):
        entries.append(_entry(
            _card_key("card", identifier), "icon", identifier, "card",
            f"assets/icon/card-{identifier}.png", ["card"],
        ))
        entries.append(_entry(
            _card_key("card-thumb", identifier), "icon", identifier, "card-thumb",
            f"assets/icon/card-thumb-{identifier}.png", ["card-thumb"],
        ))
    for identifier in ("1001100101", "1001100102", "1002100201"):
        entries.append(_entry(
            _photo_key("photo", identifier), "icon", identifier[:9], "photo",
            f"assets/icon/photo-{identifier}.png", ["photo"],
        ))
        entries.append(_entry(
            _photo_key("photo-thumb", identifier), "icon", identifier[:9],
            "photo-thumb", f"assets/icon/photo-thumb-{identifier}.png",
            ["photo-thumb"],
        ))
    entries.append(_entry(
        AA + "Prompt/master/h_episode.csv", "other", "text", "text",
        "text/master/h_episode.csv", ["text", "text-master"],
    ))
    entries.append(_entry(
        GAMETEXT_KEY, "other", "text", "text", "text/gametext.csv",
        ["text", "text-gametext"],
    ))
    (root / "text" / "master").mkdir(parents=True, exist_ok=True)
    (root / "text" / "master" / "h_episode.csv").write_text(
        _episode_csv(extra_rows), encoding="utf-8"
    )
    return GenerationIndex(
        1, "aoharu", "g0001", SourceRef("appv111", CATALOG_HASH), entries
    )


def _catalog(index: GenerationIndex, root: Path) -> dict:
    """用模块自身的派生逻辑生成一份真实形状的 ``catalog.json``。"""
    payloads = aoharu.MODULE.build_derived(index, root)
    return json.loads(payloads["catalog.json"].decode("utf-8"))


def _catalog_with_unattributed_photo(
    index: GenerationIndex, root: Path
) -> dict:
    """把 ``1001100102`` 改成没有角色归属的スチル,用于验证卡片连带删除。"""
    catalog = _catalog(index, root)
    for row in catalog["photos"]:
        if row["id"] == "1001100102":
            row["character"] = None
    return catalog


def test_validate_delete_selection_dedupes_slugs_and_scene_ids():
    """合法选择按首次出现去重,保持原有顺序。"""
    assert aoharu.MODULE.validate_delete_selection(
        ["yui", "yui"], ["1001100171", "1001100171"]
    ) == {"characters": ["yui"], "stories": ["1001100171"]}
    assert aoharu.MODULE.validate_delete_selection([], ["1001100171"]) == {
        "characters": [], "stories": ["1001100171"],
    }


def test_validate_delete_selection_requires_at_least_one_side():
    """角色与剧情都不选时拒绝,避免提交空删除。"""
    with pytest.raises(ValueError, match="至少需要一个角色或剧情场景"):
        aoharu.MODULE.validate_delete_selection([], [])


def test_validate_delete_selection_rejects_unassigned_character():
    """``unassigned`` 是合成分组,不能当角色 slug 提交。"""
    with pytest.raises(ValueError, match="unassigned"):
        aoharu.MODULE.validate_delete_selection(["unassigned"], [])


@pytest.mark.parametrize(("story", "error"), [
    ("100110017", "10 位场景 ID"),
    ("10011001711", "10 位场景 ID"),
    ("10011001a1", "10 位场景 ID"),
    ("", "字符串列表"),
])
def test_validate_delete_selection_rejects_non_ten_digit_scene_ids(story, error):
    """场景 ID 必须是 10 位数字;空串按非空字符串列表拒绝。"""
    with pytest.raises(ValueError, match=error):
        aoharu.MODULE.validate_delete_selection([], [story])


def test_validate_delete_selection_rejects_non_string_lists():
    """选择字段必须是字符串列表。"""
    with pytest.raises(ValueError, match="字符串列表"):
        aoharu.MODULE.validate_delete_selection("yui", [])
    with pytest.raises(ValueError, match="字符串列表"):
        aoharu.MODULE.validate_delete_selection(["yui"], [1001100171])


def test_plan_delete_story_takes_the_scene_sections_and_its_unique_voice(tmp_path):
    """删单集只带出本集的片段、封面、图标与独占语音。"""
    index = _generation(tmp_path)
    catalog = _catalog(index, tmp_path)

    plan = aoharu.MODULE.plan_delete([], ["1001100172"], index, catalog, None)

    assert plan["story_keys"] == ["1001100172"]
    assert plan["character_ids"] == []
    assert plan["art_ids"] == []
    expected = {
        *_scene_keys("1001100172"),
        _thumb_key("1001100172"),
        _icon_key("1001100172"),
        _voice_key("adult", "30014105"),
    }
    assert set(plan["keys"]) == expected
    assert set(plan["keys"]) <= {entry.key for entry in index.entries}
    # 双库同 ID 只删实际解析到的成人库那一份。
    assert _voice_key("normal", "30014105") not in plan["keys"]
    # 与存活场景共用的语音保持不动。
    assert _voice_key("adult", "30014102") not in plan["keys"]


def test_plan_delete_character_takes_scenes_cards_photos_but_never_text(tmp_path):
    """删整角覆盖场景、卡片与スチル,其他角色与文本条目不受影响。"""
    index = _generation(tmp_path)
    catalog = _catalog(index, tmp_path)

    plan = aoharu.MODULE.plan_delete(["yui"], [], index, catalog, None)

    expected = set()
    for scene_id in YUI_SCENES:
        expected.update(_scene_keys(scene_id))
        expected.update({_thumb_key(scene_id), _icon_key(scene_id)})
    for identifier in ("100110010",):
        expected.update({
            _card_key("card", identifier), _card_key("card-thumb", identifier),
        })
    for identifier in ("1001100101", "1001100102"):
        expected.update({
            _photo_key("photo", identifier), _photo_key("photo-thumb", identifier),
        })
    for identifier in ("30014102", "30014104", "30014105"):
        expected.add(_voice_key("adult", identifier))
    assert set(plan["keys"]) == expected
    assert plan["story_keys"] == sorted(YUI_SCENES)
    assert plan["character_ids"] == ["yui"]
    assert plan["art_ids"] == ["100110010"]
    assert _voice_key("normal", "30014102") not in plan["keys"]
    assert TEXT_KEYS.isdisjoint(plan["keys"])

    rio_keys = set(_scene_keys(RIO_SCENE)) | {
        _thumb_key(RIO_SCENE),
        _icon_key(RIO_SCENE),
        _card_key("card", "100210020"),
        _card_key("card-thumb", "100210020"),
        _photo_key("photo", "1002100201"),
        _photo_key("photo-thumb", "1002100201"),
    }
    assert rio_keys.isdisjoint(plan["keys"])


def test_plan_delete_character_cascades_unattributed_photos_by_card(tmp_path):
    """卡片被删时,没有角色归属的同卡スチル一并入选。"""
    index = _generation(tmp_path)
    catalog = _catalog_with_unattributed_photo(index, tmp_path)
    assert next(
        row for row in catalog["photos"] if row["id"] == "1001100102"
    )["character"] is None

    plan = aoharu.MODULE.plan_delete(["yui"], [], index, catalog, None)

    assert _photo_key("photo", "1001100102") in plan["keys"]
    assert _photo_key("photo-thumb", "1001100102") in plan["keys"]


def test_plan_delete_refuses_to_empty_the_library(tmp_path):
    """删掉全部角色属于整游戏卸载,不走选择性删除。"""
    index = _generation(tmp_path)
    catalog = _catalog(index, tmp_path)

    with pytest.raises(ValueError, match="删空目录"):
        aoharu.MODULE.plan_delete(["yui", "rio"], [], index, catalog, None)


def test_plan_delete_rejects_a_selection_without_matches(tmp_path):
    """未知场景 ID 不能变成一份空计划。"""
    index = _generation(tmp_path)
    catalog = _catalog(index, tmp_path)

    with pytest.raises(ValueError, match="没有匹配"):
        aoharu.MODULE.plan_delete([], ["9999999999"], index, catalog, None)


def test_plan_delete_includes_scene_keys_that_only_exist_in_the_overlay(tmp_path):
    """增量清单里才有的场景封面也能按计划删除。"""
    extra = (
        "1001100173",
        "[COSTUME:yui|10010110010]\n[HMOVIE:1001100173]\n"
        "シチュエーション：図書室・深夜",
    )
    index = _generation(tmp_path, extra_rows=[extra])
    catalog = _catalog(index, tmp_path)
    overlay = {
        "schema": 1,
        "game": "aoharu",
        "generation": "g0001",
        "entries": [
            {"key": _thumb_key("1001100173"), "group": "1001100173", "files": []},
        ],
    }

    plan = aoharu.MODULE.plan_delete([], ["1001100173"], index, catalog, overlay)

    assert plan["story_keys"] == ["1001100173"]
    assert _thumb_key("1001100173") in plan["keys"]


def test_filter_delete_artifacts_keeps_rows_and_recomputes_totals(tmp_path):
    """删整角后目录行保留、角色仍可见可重新下载,统计块按目录重算。"""
    index = _generation(tmp_path)
    catalog = _catalog_with_unattributed_photo(index, tmp_path)
    plan = aoharu.MODULE.plan_delete(["yui"], [], index, catalog, None)
    payloads = {
        "catalog.json": json.dumps(catalog, ensure_ascii=False).encode("utf-8"),
    }

    filtered_payloads = aoharu.MODULE.filter_delete_artifacts(payloads, plan)

    assert list(filtered_payloads) == ["catalog.json"]
    assert filtered_payloads["catalog.json"].endswith(b"}\n")
    filtered = json.loads(filtered_payloads["catalog.json"].decode("utf-8"))
    for field in ("schema", "game", "generation", "source", "source_mode", "order"):
        assert filtered[field] == catalog[field]
    # 行全部保留：删除只清资源，页面仍列出角色与可下载入口。
    assert [row["id"] for row in filtered["scenes"]] == [
        row["id"] for row in catalog["scenes"]
    ]
    assert [row["id"] for row in filtered["cards"]] == [
        row["id"] for row in catalog["cards"]
    ]
    assert [row["id"] for row in filtered["photos"]] == [
        row["id"] for row in catalog["photos"]
    ]
    characters = {row["key"]: row for row in filtered["characters"]}
    assert characters["yui"]["scene_count"] == len(YUI_SCENES)
    assert characters["rio"]["scene_count"] == 1
    assert [row["order"] for row in filtered["characters"]] == [1, 2]
    from games.aoharu.import_package import _totals as catalog_totals

    assert filtered["totals"] == catalog_totals(
        filtered["characters"], filtered["scenes"],
        filtered["cards"], filtered["photos"],
    )


def test_filter_delete_artifacts_keeps_scene_rows_and_reranks_archive(tmp_path):
    """删单集后只重排档案序号与统计,场景行保留可重新下载。"""
    index = _generation(tmp_path)
    catalog = _catalog(index, tmp_path)
    plan = aoharu.MODULE.plan_delete([], ["1001100171"], index, catalog, None)
    payloads = {
        "catalog.json": json.dumps(catalog, ensure_ascii=False).encode("utf-8"),
    }

    filtered = json.loads(
        aoharu.MODULE.filter_delete_artifacts(payloads, plan)["catalog.json"]
    )

    assert [row["id"] for row in filtered["scenes"]] == [*YUI_SCENES, RIO_SCENE]
    yui = [row for row in filtered["scenes"] if row["character"] == "yui"]
    assert [(row["archive_index"], row["archive_total"]) for row in yui] == [(1, 2), (2, 2)]
    rio = next(row for row in filtered["scenes"] if row["id"] == RIO_SCENE)
    assert (rio["archive_index"], rio["archive_total"]) == (1, 1)
    characters = {row["key"]: row for row in filtered["characters"]}
    assert characters["yui"]["scene_count"] == len(YUI_SCENES)
    assert [row["order"] for row in filtered["characters"]] == [1, 2]
    totals = filtered["totals"]
    assert totals["scenes"] == 3
    assert totals["segments"] == 9


def test_filter_delete_overlay_drops_planned_keys(tmp_path):
    """增量条目按计划 key 过滤,并保留文档身份字段。"""
    index = _generation(tmp_path)
    catalog = _catalog(index, tmp_path)
    plan = aoharu.MODULE.plan_delete([], ["1001100172"], index, catalog, None)
    removed = _scene_keys("1001100172")[0]
    kept = _scene_keys("1001100171")[0]
    document = {
        "schema": 1,
        "game": "aoharu",
        "generation": "g0001",
        "entries": [{"key": removed, "files": []}, {"key": kept, "files": []}],
    }

    filtered = aoharu.MODULE.filter_delete_overlay(document, plan)

    assert [row["key"] for row in filtered["entries"]] == [kept]
    assert filtered["schema"] == 1
    assert filtered["game"] == "aoharu"
    assert document["entries"][0]["key"] == removed


def test_filter_delete_overlay_returns_none_when_every_entry_is_removed(tmp_path):
    """条目全被删空时返回 ``None``,由主程序移除整份清单。"""
    index = _generation(tmp_path)
    catalog = _catalog(index, tmp_path)
    plan = aoharu.MODULE.plan_delete([], ["1001100172"], index, catalog, None)
    document = {
        "schema": 1,
        "game": "aoharu",
        "generation": "g0001",
        "entries": [{"key": _scene_keys("1001100172")[0], "files": []}],
    }

    assert aoharu.MODULE.filter_delete_overlay(document, plan) is None


def test_filter_delete_overlay_passes_through_documents_it_cannot_filter():
    """文档不是对象或没有 entries 列表时原样返回,不猜着修。"""
    plan = {"keys": ["some/key"]}
    assert aoharu.MODULE.filter_delete_overlay("not-a-document", plan) == "not-a-document"
    document = {"schema": 1, "entries": "broken"}
    assert aoharu.MODULE.filter_delete_overlay(document, plan) is document
