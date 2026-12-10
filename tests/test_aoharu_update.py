"""Aoharu 更新对比的离线测试:版本探测、复用判定与角色/资源段校验。"""

import csv
import io

import pytest

from games.aoharu import update

AA = "Assets/Hal.Unity/AA/"


def _item(
    asset: str,
    *,
    spec: str = "card-full",
    identifier: str,
    bundle: str,
    dest: str | None = None,
) -> dict:
    """构造一个最小计划条目。"""
    return {
        "asset": asset,
        "id": identifier,
        "bundle": bundle,
        "kind": "icon",
        "dest": dest or f"card/full/{identifier}.png",
        "spec": spec,
        "source": "content",
    }


def _card(identifier: str, bundle: str) -> dict:
    return _item(
        AA + f"Normal/Card/FullScreen/{identifier}.png",
        identifier=identifier,
        bundle=bundle,
    )


def _voice(identifier: str, bundle: str) -> dict:
    return _item(
        AA + f"Normal/Sound/Remote/Voice/{identifier}.wav",
        spec="voice-normal",
        identifier=identifier,
        bundle=bundle,
    )


def _episode_csv(*keys: str) -> str:
    """生成只含 COSTUME 与 HMOVIE 的最小 h_episode.csv。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["chapter", "prompt"])
    for index, key in enumerate(keys, start=1):
        writer.writerow([
            str(index),
            f"[COSTUME:{key}|10010110010]\n[HMOVIE:10011001{70 + index}]",
        ])
    return buffer.getvalue()


def test_parse_appv_accepts_only_appv_plus_digits():
    assert update.parse_appv("appv111") == 111
    assert update.format_appv(111) == "appv111"
    for value in ("111", "appv", "appvX", "appv-1", "appv1x"):
        with pytest.raises(update.UpdateError):
            update.parse_appv(value)
    for value in (-1, 1.5, True, "112"):
        with pytest.raises(update.UpdateError):
            update.format_appv(value)


def test_probe_latest_stops_at_first_missing_version():
    calls = []

    def exists(appv: str) -> bool:
        calls.append(appv)
        return update.parse_appv(appv) <= 113

    assert update.probe_latest("appv111", exists) == "appv113"
    assert calls == ["appv112", "appv113", "appv114"]


def test_probe_latest_extends_window_while_top_exists():
    calls = []

    def exists(appv: str) -> bool:
        calls.append(appv)
        return update.parse_appv(appv) <= 125

    assert update.probe_latest("appv111", exists, window=3, limit=20) == "appv125"
    assert calls[-1] == "appv126"
    assert len(calls) == 15


def test_probe_latest_respects_limit_and_window():
    calls = []

    def exists(appv: str) -> bool:
        calls.append(appv)
        return True

    assert update.probe_latest("appv111", exists, window=10, limit=10) == "appv121"
    assert len(calls) == 10
    with pytest.raises(ValueError):
        update.probe_latest("appv111", exists, window=0)
    with pytest.raises(ValueError):
        update.probe_latest("appv111", exists, window=5, limit=4)


def test_probe_latest_returns_current_when_next_version_is_missing():
    assert update.probe_latest("appv111", lambda appv: False) == "appv111"


def test_plan_update_splits_reuse_new_changed_and_missing():
    items = [
        _card("100110001", "a.bundle"),
        _card("100110002", "b.bundle"),
        _card("100110003", "c.bundle"),
        _card("100110004", "d.bundle"),
    ]
    previous = [
        {"asset": items[0]["asset"], "bundle": "a.bundle", "_available": True},
        {"asset": items[1]["asset"], "bundle": "b.bundle", "_available": False},
        {"asset": items[2]["asset"], "bundle": "old.bundle", "_available": True},
        {"asset": AA + "Normal/Card/FullScreen/100110099.png", "bundle": "gone.bundle"},
    ]

    plan = update.plan_update(
        items, previous, available=lambda record: bool(record.get("_available")),
    )

    assert [decision.item["asset"] for decision in plan.reuse] == [items[0]["asset"]]
    assert [decision.reason for decision in plan.download] == ["missing", "changed", "new"]
    assert plan.removed == (AA + "Normal/Card/FullScreen/100110099.png",)
    assert plan.stats == {
        "total": 4,
        "reuse": 1,
        "download": 3,
        "new": 1,
        "changed": 1,
        "missing": 1,
        "forced": 0,
        "removed": 1,
    }


def test_plan_update_tolerates_unknown_character_prefix():
    """官方新增角色先于代码映射出现时,更新计划仍然成立。"""
    card = _card("999900001", "a.bundle")
    voice = _voice("99993001", "v.bundle")
    plan = update.plan_update([card, voice], [])
    assert plan.stats["download"] == 2


def test_validate_items_rejects_unknown_section_and_duplicate_assets():
    broken = _item(
        AA + "Adult/SceneAnimationBytes/not-a-scene.bytes",
        spec="scene",
        identifier="not-a-scene",
        bundle="s.bundle",
        dest="scene/not-a-scene/1.mp4",
    )
    with pytest.raises(update.UpdateError, match="未识别的资源段"):
        update.validate_items([broken])

    duplicate = _card("100110001", "a.bundle")
    with pytest.raises(update.UpdateError, match="重复资源键"):
        update.validate_items([duplicate, dict(duplicate)])


def test_validate_items_accepts_known_cards_photos_voices_and_text():
    photoid = "100110010005"
    unassigned = "1800900101"
    items = [
        _card("100110001", "a.bundle"),
        _item(
            AA + f"Normal/Photo/FullScreen/{photoid}.png",
            spec="photo-full",
            identifier=photoid,
            bundle="p.bundle",
            dest=f"photo/full/{photoid}.png",
        ),
        _item(
            AA + f"Normal/Photo/FullScreen/{unassigned}.png",
            spec="photo-full",
            identifier=unassigned,
            bundle="u.bundle",
            dest=f"photo/full/{unassigned}.png",
        ),
        _voice("30013001", "v.bundle"),
        _item(
            AA + "Prompt/master/h_episode.csv",
            spec="text-master",
            identifier="h_episode",
            bundle="t.bundle",
            dest="text/master/h_episode.csv",
        ),
    ]
    update.validate_items(items)


def test_validate_items_tolerates_legacy_unknown_section_only_when_listed():
    """旧缓存里的畸形键可以继续跳过,新出现的未知段仍要报错。"""
    broken = _item(
        AA + "Adult/NSFW_Anime/Thumbnail/3001.png",
        spec="adult-thumb",
        identifier="3001",
        bundle="legacy.bundle",
        dest="adult/thumb/3001.png",
    )
    update.validate_items([broken], tolerated={broken["asset"]})
    with pytest.raises(update.UpdateError, match="未识别的资源段"):
        update.validate_items([broken])


def test_plan_update_reuses_tolerated_legacy_item():
    broken = _item(
        AA + "Adult/NSFW_Anime/Thumbnail/3001.png",
        spec="adult-thumb",
        identifier="3001",
        bundle="legacy.bundle",
        dest="adult/thumb/3001.png",
    )
    plan = update.plan_update(
        [broken],
        [{"asset": broken["asset"], "bundle": "legacy.bundle", "_available": True}],
        available=lambda record: bool(record.get("_available")),
    )
    assert [decision.item["asset"] for decision in plan.reuse] == [broken["asset"]]


def test_validate_text_characters_returns_unknown_costume_key():
    assert update.validate_text_characters(_episode_csv("yui", "rio")) == []
    assert update.validate_text_characters(_episode_csv("yui", "mio")) == ["mio"]
    # fixed_talk.csv 提供显示名后,同一个键不再算未知。
    assert update.validate_text_characters(
        _episode_csv("yui", "mio"), names={"mio": "新角色"}
    ) == []
