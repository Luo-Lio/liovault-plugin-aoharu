"""Aoharu 批量取回工具的离线测试:计划展开、清单整理与 catalog 缓存。"""
from __future__ import annotations

import csv
import io
import json

import pytest

from tools.aoharu_fetch_cg import (
    AA_ADULT,
    AA_NORMAL,
    _family_specs,
    _read,
    build_gallery_data,
    load_application_catalog,
    load_catalog,
    parse_fixed_talk,
    parse_h_episode,
    plan_items,
)


def test_read_uses_explicit_timeout():
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return b"body"

    class Opener:
        def open(self, request, *, timeout):
            calls.append(timeout)
            return Response()

    assert _read(Opener(), "https://example.test/resource", timeout=8) == b"body"
    assert calls == [8]


def test_family_specs_expand_known_families_and_reject_unknown():
    photo = _family_specs(["photo"])
    assert [spec.key for spec in photo] == ["photo-full", "photo-thumb"]

    adult = _family_specs(["adult"])
    assert [spec.key for spec in adult] == ["adult-thumb", "adult-icon"]

    voice = _family_specs(["voice"])
    assert [spec.key for spec in voice] == ["voice-normal", "voice-adult"]
    assert {spec.kind for spec in voice} == {"audio"}

    text = _family_specs(["text"])
    assert [spec.key for spec in text] == ["text-master", "text-gametext-ja"]
    assert {spec.source for spec in text} == {"application"}

    with pytest.raises(ValueError):
        _family_specs(["missing"])


def test_plan_items_maps_paths_to_destinations_and_respects_per_spec_limit():
    key_to_bundle = {
        AA_NORMAL + "Photo/FullScreen/1001100101.png": "photo-full.bundle",
        AA_NORMAL + "Photo/Thumbnail/1001100101.png": "photo-thumb.bundle",
        AA_NORMAL + "Card/FullScreen/100110010.png": "card.bundle",
        AA_ADULT + "SceneAnimationBytes/10021001711.bytes": "scene-1.bundle",
        AA_ADULT + "SceneAnimationBytes/10021001712.bytes": "scene-2.bundle",
        AA_ADULT + "SceneAnimationBytes/10021001713.bytes": "scene-3.bundle",
    }
    items = plan_items(key_to_bundle, _family_specs(["photo", "card", "scene"]))
    by_asset = {item["asset"]: item for item in items}

    photo = by_asset[AA_NORMAL + "Photo/FullScreen/1001100101.png"]
    assert photo["id"] == "1001100101"
    assert photo["kind"] == "image"
    assert photo["dest"] == "photo/full/1001100101.png"

    scene = by_asset[AA_ADULT + "SceneAnimationBytes/10021001712.bytes"]
    assert scene["scene_id"] == "1002100171"
    assert scene["segment"] == "2"
    assert scene["dest"] == "scene/1002100171/2.mp4"

    limited = plan_items(key_to_bundle, _family_specs(["photo", "scene"]), limit=1)
    assert len(limited) == 3  # 每个 spec 一条:photo-full / photo-thumb / scene

    assert plan_items(key_to_bundle, _family_specs(["photo"]), limit=0) == []
    with pytest.raises(ValueError):
        plan_items(key_to_bundle, _family_specs(["photo"]), limit=-1)


def test_plan_items_only_filter_keeps_matching_assets_per_spec():
    """``--only`` 按资源键正则筛条目,且对每个 spec 独立生效。"""
    key_to_bundle = {
        AA_ADULT + "SceneAnimationBytes/10011001711.bytes": "yui-1.bundle",
        AA_ADULT + "SceneAnimationBytes/10021001711.bytes": "rio-1.bundle",
        AA_ADULT + "NSFW_Anime/Thumbnail/1001100171.png": "yui-thumb.bundle",
        AA_ADULT + "NSFW_Anime/Thumbnail/1002100171.png": "rio-thumb.bundle",
        AA_ADULT + "Sound/Remote/Voice/30014102.wav": "yui-voice.bundle",
        AA_ADULT + "Sound/Remote/Voice/30024102.wav": "rio-voice.bundle",
    }
    specs = _family_specs(["scene", "adult", "voice"])

    everything = plan_items(key_to_bundle, specs)
    assert len(everything) == 6

    yui = plan_items(key_to_bundle, specs, only="(10011|300141)")
    assert sorted(item["asset"].rsplit("/", 1)[-1] for item in yui) == [
        "1001100171.png", "10011001711.bytes", "30014102.wav",
    ]

    # 正则作用于整条资源键:catalog 路径里的 Adult 目录也能命中。
    assert len(plan_items(key_to_bundle, specs, only=r"/Adult/")) == 6
    assert plan_items(key_to_bundle, specs, only="^nomatch") == []
    # 空正则等于不过滤(与不传等价),不能悄悄变成「一条都不要」。
    assert len(plan_items(key_to_bundle, specs, only="")) == 6

    with pytest.raises(ValueError):
        plan_items(key_to_bundle, specs, only="[")


def test_plan_items_excludes_character_thumb_keys():
    """角色前缀封面缩略图不在发布范围,不进取回计划。"""
    key_to_bundle = {
        AA_ADULT + "NSFW_Anime/Thumbnail/1001100171.png": "scene-thumb.bundle",
        AA_ADULT + "NSFW_Anime/Thumbnail/3001.png": "yui-thumb.bundle",
        AA_ADULT + "NSFW_Anime/Thumbnail/9999.png": "unknown-thumb.bundle",
    }
    items = plan_items(key_to_bundle, _family_specs(["adult"]))
    assets = {item["asset"] for item in items}
    assert AA_ADULT + "NSFW_Anime/Thumbnail/1001100171.png" in assets
    assert AA_ADULT + "NSFW_Anime/Thumbnail/3001.png" not in assets
    # 未知四位键仍进计划,交给更新校验报错,不能在这里悄悄吞掉。
    assert AA_ADULT + "NSFW_Anime/Thumbnail/9999.png" in assets


def test_plan_items_maps_voice_to_m4a_and_text_to_csv():
    key_to_bundle = {
        AA_NORMAL + "Sound/Remote/Voice/30013078.wav": "voice.bundle",
        "Assets/Hal.Unity/AA/Prompt/master/fixed_talk.csv": "text.bundle",
        "Assets/Goat.Unity/AA/GameText/JA/GameText.csv": "gametext.bundle",
    }
    items = plan_items(key_to_bundle, _family_specs(["voice", "text"]))
    by_asset = {item["asset"]: item for item in items}

    voice = by_asset[AA_NORMAL + "Sound/Remote/Voice/30013078.wav"]
    assert voice["kind"] == "audio"
    assert voice["dest"] == "voice/normal/30013078.m4a"
    assert voice["source"] == "content"

    fixed = by_asset["Assets/Hal.Unity/AA/Prompt/master/fixed_talk.csv"]
    assert fixed["kind"] == "text"
    assert fixed["dest"] == "text/master/fixed_talk.csv"
    assert fixed["source"] == "application"

    gametext = by_asset["Assets/Goat.Unity/AA/GameText/JA/GameText.csv"]
    assert gametext["dest"] == "text/gametext/GameText.csv"


def test_build_gallery_data_groups_sets_and_orders_segments():
    def image(spec, ident, dest, width=985, height=1600, size=10):
        return {"spec": spec, "id": ident, "dest": dest, "bytes": size,
                "sha256": "x", "width": width, "height": height}

    records = [
        image("photo-thumb", "1001100101", "photo/thumb/1001100101.png", 512, 512),
        image("photo-full", "1001100101", "photo/full/1001100101.png"),
        image("photo-thumb", "1001100102", "photo/thumb/1001100102.png", 512, 512),
        image("photo-full", "1001100102", "photo/full/1001100102.png"),
        image("card-full", "100110010", "card/full/100110010.png"),
        image("card-thumb", "100110010", "card/thumb/100110010.png", 512, 512),
        image("adult-thumb", "1001100171", "adult/thumb/1001100171.png", 512, 512),
        image("adult-icon", "1001100171", "adult/icon/1001100171.png", 256, 256),
        image("adult-thumb", "1001100172", "adult/thumb/1001100172.png", 512, 512),
        {"spec": "scene", "id": "10011001713", "dest": "scene/1001100171/3.mp4",
         "scene_id": "1001100171", "segment": "3", "bytes": 30, "sha256": "x",
         "width": None, "height": None},
        {"spec": "scene", "id": "10011001711", "dest": "scene/1001100171/1.mp4",
         "scene_id": "1001100171", "segment": "1", "bytes": 10, "sha256": "x",
         "width": None, "height": None},
        {"spec": "scene", "id": "10011001721", "dest": "scene/1001100172/1.mp4",
         "scene_id": "1001100172", "segment": "1", "bytes": 20, "sha256": "x",
         "width": None, "height": None},
    ]
    data = build_gallery_data(records, "appv110", "catalog-sha", "build-hash", "2026-10-27T00:00:00+00:00")

    assert data["totals"] == {
        "scenes": 2,
        "segments": 3,
        "photos": 2,
        "photo_sets": 1,
        "cards": 1,
        "fixed_talk": 0,
        "voices": 0,
        "voice_bytes": 0,
        "text_bytes": 0,
        "bytes": sum(record["bytes"] for record in records),
    }
    assert data["photo_sets"] == [{"id": "100110010", "count": 2}]
    assert data["photos"][0]["thumb"] == "photo/thumb/1001100101.png"
    assert data["cards"][0]["thumb"] == "card/thumb/100110010.png"
    assert data["scenes"][0]["id"] == "1001100171"
    assert [segment["n"] for segment in data["scenes"][0]["segments"]] == [1, 3]
    assert data["scenes"][0]["thumb"] == "adult/thumb/1001100171.png"
    assert data["scenes"][0]["icon"] == "adult/icon/1001100171.png"
    assert data["scenes"][1]["thumb"] == "adult/thumb/1001100172.png"


def _write_csv(rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerows(rows)
    return buffer.getvalue()


def test_parse_fixed_talk_extracts_clean_line_and_voice():
    text = _write_csv([
        ["category", "episode", "text", "", "カテゴリ", "キャラ", "モーション", "VOICE",
         "セリフ", "重複CHK", "voice用計算", "voiceID", "カテゴリ", "カテゴリID", "",
         "フルネーム", "キャラキー", "ボイスID用", "モーション"],
        ["99", "yui", "[NAME:春花 ユイ][MOTION:smile][VOICE:30013078]また今度話そうね[/NAME]",
         "", "トークpt回復誘導", "春花 ユイ", "smile", "30013078", "また今度話そうね",
         "1", "3001", "3078", "催促トーク", "1", "", "春花 ユイ", "yui", "3001", "idle"],
    ])
    rows = parse_fixed_talk(text)
    assert len(rows) == 1
    assert rows[0]["character_key"] == "yui"
    assert rows[0]["character"] == "春花 ユイ"
    assert rows[0]["category"] == "トークpt回復誘導"
    assert rows[0]["motion"] == "smile"
    assert rows[0]["text"] == "また今度話そうね"
    assert rows[0]["voice"] == "30013078"


def test_parse_h_episode_extracts_scene_metadata_and_movie_mapping():
    prompt = "\n".join([
        "[COSTUME:yui|10010110010]",
        "[HMOVIE:1001100171]",
        "[HSTART:騎乗位で挿入する]",
        "[HFINISH:おなかに射精する]",
        "[VOICE1:30014102]",
        "[VOICE2:30014103]",
        "シチュエーション：学校の屋上・黄昏時・晴れ・制服(春)",
        "ログライン：放課後、ふたりが初めて会った屋上で、初めてのエッチをします。",
        "【性行為】キャラクターが主人公の上にのり、騎乗位で挿入",
        "【絶頂】キャラクターのおなかに射精する",
    ])
    text = _write_csv([["chapter", "prompt"], ["1001100171", prompt]])
    scenes = parse_h_episode(text)
    assert set(scenes) == {"1001100171"}
    scene = scenes["1001100171"]
    assert scene["character"] == "yui"
    assert scene["title"] == "学校の屋上・黄昏時"
    assert scene["situation"].startswith("学校の屋上")
    assert scene["act"].startswith("キャラクターが主人公")
    assert scene["finish"].endswith("射精する")
    assert scene["voice1"] == "30014102"
    assert scene["voice2"] == "30014103"


def test_build_gallery_data_attaches_fixed_talk_voice_and_h_scene_metadata():
    records = [
        {"spec": "scene", "id": "10011001711", "dest": "scene/1001100171/1.mp4",
         "scene_id": "1001100171", "segment": "1", "bytes": 10, "sha256": "x",
         "width": None, "height": None},
        {"spec": "voice-adult", "id": "30014102", "dest": "voice/adult/30014102.m4a",
         "bytes": 20, "sha256": "x", "width": None, "height": None, "duration": 1.5},
    ]
    text_data = {
        "fixed_talk": [{
            "id": "talk-001", "character": "春花 ユイ", "character_key": "yui",
            "category": "トークpt回復誘導", "motion": "smile",
            "text": "また今度話そうね", "voice": "30014102", "voice_ids": ["30014102"],
        }],
        "h_scenes": {
            "1001100171": {
                "chapter": "1001100171", "character": "yui", "title": "学校の屋上・黄昏時",
                "situation": "学校の屋上", "logline": "放課後", "act": "騎乗位",
                "finish": "射精", "voice1": "30014102", "voice2": None,
            },
        },
    }
    data = build_gallery_data(records, "appv110", "catalog-sha", "build-hash",
                              "2026-10-27T00:00:00+00:00", text_data)
    assert data["totals"]["fixed_talk"] == 1
    assert data["totals"]["voices"] == 1
    assert data["scenes"][0]["character_name"] == "春花 ユイ"
    assert data["scenes"][0]["title"] == "学校の屋上・黄昏時"
    assert data["scenes"][0]["voice1_file"] == "voice/adult/30014102.m4a"
    assert data["fixed_talk"][0]["voice_file"] == "voice/adult/30014102.m4a"
    assert data["characters"][0]["key"] == "yui"


class _Response:
    def __init__(self, body: bytes):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _Opener:
    def __init__(self):
        self.content_hash = b"hash-1"
        self.catalog = b'{"build": 1}'
        self.catalog_calls = 0

    def open(self, request, timeout=None):
        url = request.full_url
        if url.endswith(".hash"):
            body = self.content_hash if "ContentAssets" in url else b"app-hash"
            return _Response(body)
        self.catalog_calls += 1
        return _Response(self.catalog)


def test_load_catalog_reuses_cache_only_while_content_hash_matches(tmp_path):
    opener = _Opener()
    first, hashes = load_catalog("appv110", tmp_path, opener)
    assert first == b'{"build": 1}'
    assert hashes == {"content": "hash-1", "application": "app-hash"}
    assert opener.catalog_calls == 1

    second, _ = load_catalog("appv110", tmp_path, opener)
    assert second == first
    assert opener.catalog_calls == 1

    opener.content_hash = b"hash-2"
    opener.catalog = b'{"build": 2}'
    third, hashes = load_catalog("appv110", tmp_path, opener)
    assert third == b'{"build": 2}'
    assert hashes["content"] == "hash-2"
    assert opener.catalog_calls == 2

    # 缓存戳可人工检查,且仍是合法 JSON。
    stamp = json.loads((tmp_path / "catalog_appv110.stamp.json").read_text(encoding="utf-8"))
    assert stamp["content"] == "hash-2"


def test_load_application_catalog_uses_its_own_cache(tmp_path):
    opener = _Opener()
    first, hashes = load_application_catalog("appv110", tmp_path, opener)
    assert first == b'{"build": 1}'
    assert hashes == {"application": "app-hash"}
    assert (tmp_path / "catalog_appv110.application.json").exists()

    second, _ = load_application_catalog("appv110", tmp_path, opener)
    assert second == first
    assert opener.catalog_calls == 1
