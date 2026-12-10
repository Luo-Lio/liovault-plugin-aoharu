"""Aoharu 资源包扫描、选择与派生重建。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from collector.pipeline import Cancelled
from core.library import schema
from core.library.manifest import read_manifest
from games.aoharu.module import MODULE
from tools.library_import import PackageError, run_import_task, scan_package


AOHARU_SOURCE = {"asset_version": "aoharu-1", "catalog_hash": "a" * 64}
SCENE_ID = "1001100171"
CARD_ID = "100110010"
PHOTO_ID = "1001100101"
NULL_PHOTO_ID = "1800900101"


def _json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")


def _entry(
    key: str,
    kind: str,
    group: str,
    path: str,
    content: bytes,
    *,
    role: str,
    tags: list[str] | None = None,
) -> dict:
    digest = hashlib.sha256(content).hexdigest()
    return {
        "key": key,
        "kind": kind,
        "group": group,
        "tags": list(tags or []),
        "files": [{"path": path, "role": role, "bytes": len(content), "sha256": digest}],
        "source_bundles": [],
        "depends_on": [],
        "complete": True,
        "ext": {},
        "closure_issues": [],
    }


def _write_asset(root: Path, relative: str, content: bytes) -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def _package(tmp_path: Path, game: str, source: dict, entries: list[dict], derived: dict[str, dict]) -> Path:
    root = tmp_path / f"{game}-package"
    root.mkdir(parents=True)
    _json(root / "index" / "g0001.json", {
        "schema": schema.SCHEMA,
        "game": game,
        "generation": "g0001",
        "source": source,
        "entries": entries,
    })
    for relative, document in derived.items():
        _json(root / relative, document)
    return root


def _run_import(library: Path, payload: dict, *, on_progress=None, should_cancel=None) -> str:
    return run_import_task(
        library_root=library,
        payload=payload,
        module=MODULE,
        on_progress=on_progress,
        should_cancel=should_cancel,
    )


def _payload(game: str, package: Path, selection: dict) -> dict:
    return {
        "action": "import",
        "game": game,
        "package_path": str(package),
        "import_selection": selection,
        "delete_package": False,
    }


# ---------------------------------------------------------------- Aoharu


def _aoharu_package(tmp_path: Path) -> Path:
    root = tmp_path / "aoharu-package"
    root.mkdir(parents=True)
    entries: list[dict] = []

    def add(
        key: str, kind: str, group: str, relative: str, content: bytes, *, role: str, tags: list[str]
    ) -> str:
        _write_asset(root, relative, content)
        entries.append(_entry(key, kind, group, relative, content, role=role, tags=tags))
        return relative

    segment = add(
        f"Assets/Hal.Unity/AA/Adult/SceneAnimationBytes/{SCENE_ID}1.bytes",
        "anim", SCENE_ID, f"assets/anim/aaaa/1.mp4", b"segment-1", role="video", tags=["scene"],
    )
    thumb = add(
        f"Assets/Hal.Unity/AA/Adult/NSFW_Anime/Thumbnail/{SCENE_ID}.png",
        "icon", SCENE_ID, f"assets/icon/bbbb/{SCENE_ID}.png", b"scene-thumb",
        role="thumbnail", tags=["scene-thumb"],
    )
    icon = add(
        f"Assets/Hal.Unity/AA/Adult/NSFW_Anime/Icon/{SCENE_ID}.png",
        "icon", SCENE_ID, f"assets/icon/cccc/{SCENE_ID}.png", b"scene-icon",
        role="icon", tags=["scene-icon"],
    )
    voice = add(
        "Assets/Hal.Unity/AA/Adult/Voice/3001/30010001.m4a",
        "voice", "3001", "assets/voice/dddd/30010001.m4a", b"voice-yui",
        role="audio", tags=["voice"],
    )
    card = add(
        f"Assets/Hal.Unity/AA/Adult/Card/{CARD_ID}.png",
        "icon", CARD_ID, f"assets/icon/eeee/{CARD_ID}.png", b"card-yui",
        role="card", tags=["card"],
    )
    card_thumb = add(
        f"Assets/Hal.Unity/AA/Adult/CardThumb/{CARD_ID}.png",
        "icon", CARD_ID, f"assets/icon/ffff/{CARD_ID}.png", b"card-thumb-yui",
        role="card-thumb", tags=["card-thumb"],
    )
    photo = add(
        f"Assets/Hal.Unity/AA/Adult/NSFW_Anime/Photo/{PHOTO_ID}.png",
        "icon", CARD_ID, f"assets/icon/1111/{PHOTO_ID}.png", b"photo-yui",
        role="photo", tags=["photo"],
    )
    photo_thumb = add(
        f"Assets/Hal.Unity/AA/Adult/NSFW_Anime/Thumbnail/{PHOTO_ID}.png",
        "icon", CARD_ID, f"assets/icon/2222/{PHOTO_ID}.png", b"photo-thumb-yui",
        role="photo-thumb", tags=["photo-thumb"],
    )
    add(
        f"Assets/Hal.Unity/AA/Adult/NSFW_Anime/Photo/{NULL_PHOTO_ID}.png",
        "icon", "180090010", f"assets/icon/3333/{NULL_PHOTO_ID}.png", b"photo-null",
        role="photo", tags=["photo"],
    )
    add(
        "Assets/Hal.Unity/AA/Adult/Card/200220020.png",
        "icon", "200220020", "assets/icon/4444/200220020.png", b"card-rio",
        role="card", tags=["card"],
    )
    episode = add(
        "Assets/Goat.Unity/AA/Prompt/master/h_episode.csv",
        "other", "text", "assets/other/5555/h_episode.csv", b"scene metadata",
        role="text", tags=["text", "text-master"],
    )
    gametext = add(
        "Assets/Goat.Unity/AA/GameText/JA/GameText.csv",
        "other", "text", "assets/other/6666/GameText.csv", b"game text",
        role="text", tags=["text", "text-gametext"],
    )

    scene = {
        "id": SCENE_ID,
        "character": "yui",
        "title": "场景一",
        "situation": None,
        "logline": None,
        "act": None,
        "finish": None,
        "segments": [{"n": 1, "file": segment}],
        "missing_segments": [2, 3],
        "thumb": thumb,
        "icon": icon,
        "voice1": {"id": "30010001", "family": "normal", "file": voice},
        "voice2": None,
        "archive_index": 1,
        "archive_total": 1,
    }
    cards = [
        {
            "id": CARD_ID, "character": "yui", "full": card, "thumb": card_thumb,
            "bytes": len(b"card-yui"), "thumb_bytes": len(b"card-thumb-yui"),
        },
        {
            "id": "200220020", "character": "rio", "full": "assets/icon/4444/200220020.png",
            "thumb": None, "bytes": len(b"card-rio"), "thumb_bytes": None,
        },
    ]
    photos = [
        {
            "id": PHOTO_ID, "card": CARD_ID, "character": "yui", "full": photo,
            "thumb": photo_thumb, "bytes": len(b"photo-yui"),
            "thumb_bytes": len(b"photo-thumb-yui"),
        },
        {
            "id": NULL_PHOTO_ID, "card": "180090010", "character": None,
            "full": f"assets/icon/3333/{NULL_PHOTO_ID}.png", "thumb": None,
            "bytes": len(b"photo-null"), "thumb_bytes": None,
        },
    ]
    _json(root / "derived" / "catalog.json", {
        "schema": schema.SCHEMA,
        "game": "aoharu",
        "generation": "g0001",
        "source": AOHARU_SOURCE,
        "source_mode": "offline_snapshot",
        "order": "archive",
        "characters": [
            {"key": "yui", "name": "春花 ユイ", "order": 1, "scene_count": 1},
            {"key": "rio", "name": "秋倉 リオ", "order": 2, "scene_count": 0},
        ],
        "scenes": [scene],
        "cards": cards,
        "photos": photos,
        "totals": {
            "characters": 2, "scenes": 1, "segments": 1, "voices": 1, "voices_resolved": 1,
            "scenes_missing_segments": 1, "scenes_missing_thumb": 0, "scenes_missing_icon": 0,
            "cards": 2, "cards_missing_thumb": 1, "photos": 2, "photos_missing_thumb": 1,
        },
    })
    _json(root / "index" / "g0001.json", {
        "schema": schema.SCHEMA,
        "game": "aoharu",
        "generation": "g0001",
        "source": AOHARU_SOURCE,
        "entries": entries,
    })
    return root


def test_aoharu_scan_lists_characters_and_three_categories(tmp_path):
    package = _aoharu_package(tmp_path)

    document = scan_package(tmp_path / "library", "aoharu", str(package), module=MODULE)

    characters = {item["id"]: item for item in document["characters"]}
    assert characters["yui"]["categories"] == ["story", "card", "photo"]
    assert characters["yui"]["stories"] == 1
    assert characters["rio"]["categories"] == ["card"]
    assert document["storyGroups"] == []
    assert document["ui"] is False
    assert document["catalog"] == {
        "characters": 2, "stories": 1, "cards": 2, "photos": 2,
    }
    assert any("没有角色归属" in warning for warning in document["warnings"])


def test_aoharu_import_rebuilds_catalog_for_selected_character(tmp_path):
    package = _aoharu_package(tmp_path)
    library = tmp_path / "library"

    generation = _run_import(library, _payload("aoharu", package, {
        "characters": [{"id": "yui", "categories": ["story", "card", "photo"]}],
        "story_groups": [],
        "ui": False,
    }))

    active = next(item for item in read_manifest(library).games if item.id == "aoharu")
    assert active.generation == generation
    catalog = json.loads((library / "aoharu" / "derived" / "catalog.json").read_text(encoding="utf-8"))
    assert catalog["generation"] == generation
    assert [row["key"] for row in catalog["characters"]] == ["yui"]
    assert catalog["characters"][0]["scene_count"] == 1
    assert [row["id"] for row in catalog["scenes"]] == [SCENE_ID]
    assert [row["id"] for row in catalog["cards"]] == [CARD_ID]
    assert [row["id"] for row in catalog["photos"]] == [PHOTO_ID]
    assert catalog["scenes"][0]["archive_index"] == 1
    assert catalog["scenes"][0]["archive_total"] == 1
    assert catalog["scenes"][0]["missing_segments"] == [2, 3]
    assert catalog["totals"] == {
        "characters": 1, "scenes": 1, "segments": 1, "voices": 1, "voices_resolved": 1,
        "scenes_missing_segments": 1, "scenes_missing_thumb": 0, "scenes_missing_icon": 0,
        "cards": 1, "cards_missing_thumb": 0, "photos": 1, "photos_missing_thumb": 0,
    }
    index = json.loads((library / "aoharu" / "index" / f"{generation}.json").read_text(encoding="utf-8"))
    keys = {entry["key"] for entry in index["entries"]}
    assert "Assets/Goat.Unity/AA/Prompt/master/h_episode.csv" in keys
    assert "Assets/Goat.Unity/AA/GameText/JA/GameText.csv" in keys


def test_aoharu_import_allows_card_only_library_with_no_scenes(tmp_path):
    package = _aoharu_package(tmp_path)
    library = tmp_path / "library"

    _run_import(library, _payload("aoharu", package, {
        "characters": [{"id": "yui", "categories": ["card"]}],
        "story_groups": [],
        "ui": False,
    }))

    catalog = json.loads((library / "aoharu" / "derived" / "catalog.json").read_text(encoding="utf-8"))
    assert catalog["scenes"] == []
    assert [row["key"] for row in catalog["characters"]] == ["yui"]
    assert catalog["characters"][0]["scene_count"] == 0
    assert catalog["totals"]["scenes"] == 0
    assert catalog["totals"]["cards"] == 1
    assert catalog["totals"]["photos"] == 0


def test_aoharu_import_rejects_category_without_assets(tmp_path):
    package = _aoharu_package(tmp_path)

    with pytest.raises(PackageError, match="没有剧情"):
        _run_import(tmp_path / "library", _payload("aoharu", package, {
            "characters": [{"id": "rio", "categories": ["story"]}],
            "story_groups": [],
            "ui": False,
        }))


def test_import_unknown_game_is_rejected(tmp_path):
    package = _aoharu_package(tmp_path)

    with pytest.raises(TypeError, match="import_profile 返回值无效"):
        scan_package(
            tmp_path / "library", "wat", str(package), module=MODULE
        )


def test_import_cancel_before_copy_leaves_library_empty(tmp_path):
    package = _aoharu_package(tmp_path)
    library = tmp_path / "library"

    with pytest.raises(Cancelled):
        _run_import(
            library,
            _payload("aoharu", package, {
                "characters": [{"id": "yui", "categories": ["card"]}],
                "story_groups": [],
                "ui": False,
            }),
            should_cancel=lambda: True,
        )

    assert read_manifest(library) is None
    assert not (library / "aoharu").exists()

