# -*- coding: utf-8 -*-
"""Aoharu 服务端更新任务的范围与参数校验。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from games.aoharu import tasks as aoharu_task


def test_light_scope_keeps_text_cards_scene_thumbnails_and_icons_only():
    """轻量更新只保留角色表、文本、卡片与スチル缩略图、场景封面与场景图标。"""
    items = [
        {"asset": f"asset-{spec}", "spec": spec}
        for spec in (
            "text-master",
            "text-gametext-ja",
            "card-thumb",
            "photo-thumb",
            "adult-thumb",
            "adult-icon",
            "scene",
            "photo-full",
            "card-full",
            "voice-normal",
        )
    ]

    light = aoharu_task._filter_specs(items, "light")
    assert [item["spec"] for item in light] == [
        "text-master", "text-gametext-ja", "card-thumb", "photo-thumb",
        "adult-thumb", "adult-icon",
    ]
    assert aoharu_task._filter_specs(items, "full") == items


def test_light_specs_take_photo_thumbnails_but_not_full_photos():
    """轻量更新要取新增スチル缩略图,原图仍只由 full/batch 取回。"""
    assert "photo-thumb" in aoharu_task.LIGHT_SPECS
    assert "photo-full" not in aoharu_task.LIGHT_SPECS

    items = [
        {"asset": "asset-photo-thumb", "spec": "photo-thumb"},
        {"asset": "asset-photo-full", "spec": "photo-full"},
    ]

    light = aoharu_task._filter_specs(items, "light")

    assert [item["spec"] for item in light] == ["photo-thumb"]


def test_concurrency_matches_global_download_worker_range():
    """Aoharu 任务不再把全局并发压在 12，而是沿用 1–32 的范围。"""
    assert aoharu_task._concurrency(1) == 1
    assert aoharu_task._concurrency(16) == 16
    assert aoharu_task._concurrency(32) == 32
    assert aoharu_task._concurrency(64) == 32
    assert aoharu_task._concurrency(0) == 1


def test_unknown_update_mode_is_rejected_before_touching_the_library(tmp_path):
    """非法 update_mode 在联网与读库之前就报错。"""
    with pytest.raises(ValueError, match="update_mode"):
        aoharu_task.run_update_task(
            library_root=tmp_path / "missing-library",
            payload={"update_mode": "partial"},
        )


@pytest.mark.parametrize("mode", ["light", "batch"])
def test_non_full_mode_requires_an_installed_generation(tmp_path, monkeypatch, mode):
    """未安装时 light/batch 必须报错,不能伪装成完整首次安装。"""
    def missing_install(library):
        raise aoharu_task.aoharu_update.UpdateError("no active generation")

    monkeypatch.setattr(aoharu_task.cli_update, "load_installed", missing_install)
    with pytest.raises(aoharu_task.aoharu_update.UpdateError, match="必须使用 full"):
        aoharu_task.run_update_task(
            library_root=tmp_path,
            payload={"update_mode": mode},
            opener=object(),
        )


def test_full_first_install_bootstraps_from_first_existing_appv(
    tmp_path, monkeypatch,
):
    """没有已安装代际时从默认 appv 向上探测,以空历史发布首代。"""
    monkeypatch.setattr(
        aoharu_task.cli_update,
        "load_installed",
        lambda library: (_ for _ in ()).throw(
            aoharu_task.aoharu_update.UpdateError("no active generation")
        ),
    )
    availability = {"appv111": False, "appv112": True, "appv113": True}
    probes: list[str] = []

    def appv_exists(opener, appv):
        probes.append(appv)
        return availability.get(appv, False)

    monkeypatch.setattr(aoharu_task.cli_update, "_appv_exists", appv_exists)
    fetched_versions: list[str] = []
    monkeypatch.setattr(
        aoharu_task.fetch,
        "load_catalog",
        lambda appv, cache, opener: fetched_versions.append(appv) or (b"content", {}),
    )
    monkeypatch.setattr(
        aoharu_task.fetch,
        "load_application_catalog",
        lambda appv, cache, opener: (b"application", {}),
    )

    class _Catalog:
        def __init__(self, raw, name):
            self.raw = raw

        def key_to_bundle(self):
            return {"source": self.raw}

    monkeypatch.setattr(aoharu_task, "Catalog", _Catalog)
    monkeypatch.setattr(aoharu_task.fetch, "family_specs", lambda keys: [])
    item = {
        "asset": "master.csv", "dest": "master.csv", "spec": "text-master",
        "id": "master", "source": "content",
    }
    monkeypatch.setattr(
        aoharu_task.fetch,
        "plan_items",
        lambda keys, specs: [item] if keys["source"] == b"content" else [],
    )
    history: dict = {}

    def previous_records(items, *, old_source, game_root, entries):
        history.update(old_source=old_source, entries=list(entries))
        return []

    monkeypatch.setattr(aoharu_task.cli_update, "_previous_records", previous_records)

    def plan_update(items, previous, *, available, published):
        history.update(previous=list(previous), published=set(published))
        return SimpleNamespace(reuse=[], download=[SimpleNamespace(item=item)])

    monkeypatch.setattr(aoharu_task.aoharu_update, "plan_update", plan_update)
    monkeypatch.setattr(
        aoharu_task.cli_update,
        "prepare_source",
        lambda target, items: target.mkdir(parents=True, exist_ok=True),
    )
    download_kwargs: dict = {}

    def download_items(*args, **kwargs):
        download_kwargs.update(kwargs)
        return [{"asset": item["asset"]}], []

    monkeypatch.setattr(aoharu_task.cli_update, "download_items", download_items)
    monkeypatch.setattr(aoharu_task.builder, "load_records", lambda target: [item])
    monkeypatch.setattr(aoharu_task.cli_update, "validate_text", lambda *args: [])
    monkeypatch.setattr(aoharu_task.fetch, "finalize_output", lambda *args, **kwargs: None)
    builds: list[dict] = []

    def build_library(target, library, *, merge, skip_if_unchanged=False):
        builds.append({"target": target, "merge": merge})
        return {"generation": "g0001"}

    monkeypatch.setattr(aoharu_task.builder, "build_library", build_library)
    monkeypatch.setattr(aoharu_task.cli_update, "prune_old_caches", lambda *args: [])
    events = []

    generation = aoharu_task.run_update_task(
        library_root=tmp_path / "library",
        cache_root=tmp_path / "cache",
        payload={"update_mode": "full"},
        on_progress=events.append,
        opener=object(),
        workers=32,
    )

    assert generation == "g0001"
    assert download_kwargs["workers"] == 32
    assert probes[:2] == ["appv111", "appv112"]
    assert "appv113" in probes and "appv114" in probes
    assert fetched_versions == ["appv113"]
    assert history == {
        "old_source": None,
        "entries": [],
        "previous": [],
        "published": set(),
    }
    assert builds == [{
        "target": tmp_path / "cache" / "library-appv113",
        "merge": False,
    }]
    assert any("首次安装" in event.message for event in events)


def test_full_update_at_same_appv_still_fetches_resources(tmp_path, monkeypatch):
    """完整更新是补全动作:版本号没变也要继续取回缺失资源,不能被「已是最新」短路。"""
    installed = aoharu_task.cli_update.Installed(
        "g0004", "appv111", tmp_path / "aoharu", {"entries": []},
    )
    monkeypatch.setattr(aoharu_task.cli_update, "load_installed", lambda library: installed)
    monkeypatch.setattr(
        aoharu_task.cli_update, "latest_appv", lambda current, opener: "appv111",
    )
    called = []

    def fake_catalog(appv, cache_dir, opener):
        called.append(appv)
        raise RuntimeError("catalog offline")

    monkeypatch.setattr(aoharu_task.fetch, "load_catalog", fake_catalog)

    with pytest.raises(RuntimeError, match="catalog offline"):
        aoharu_task.run_update_task(
            library_root=tmp_path,
            payload={"update_mode": "full"},
        )

    assert called == ["appv111"]


@pytest.mark.parametrize("cleanup_fails", [False, True])
@pytest.mark.parametrize("mode", ["full", "light"])
def test_same_appv_update_runs_build_and_cleans_old_cache_without_failing(
    tmp_path, monkeypatch, cleanup_fails, mode,
):
    cache = tmp_path / "cache"
    old_source = cache / "library-appv111"
    target_source = cache / "library-appv112"
    other_source = cache / "library-appv112-extra"
    for directory in (old_source, target_source, other_source):
        directory.mkdir(parents=True)
        (directory / "marker").write_text("keep until cleanup", encoding="utf-8")

    installed = aoharu_task.cli_update.Installed(
        "g0004", "appv112", tmp_path / "aoharu", {"entries": []},
    )
    monkeypatch.setattr(aoharu_task.cli_update, "load_installed", lambda library: installed)
    monkeypatch.setattr(
        aoharu_task.cli_update, "latest_appv", lambda current, opener: "appv112",
    )
    monkeypatch.setattr(
        aoharu_task.fetch, "load_catalog", lambda appv, cache_dir, opener: (b"content", {}),
    )
    monkeypatch.setattr(
        aoharu_task.fetch,
        "load_application_catalog",
        lambda appv, cache_dir, opener: (b"application", {}),
    )

    class _Catalog:
        def __init__(self, raw, name):
            self.raw = raw

        def key_to_bundle(self):
            return {"source": self.raw}

    monkeypatch.setattr(aoharu_task, "Catalog", _Catalog)
    monkeypatch.setattr(aoharu_task.fetch, "family_specs", lambda keys: [])

    def plan_items(keys, specs):
        if keys["source"] == b"content":
            return [{"asset": "asset-1", "spec": "text-master", "source": "content"}]
        return []

    monkeypatch.setattr(aoharu_task.fetch, "plan_items", plan_items)
    monkeypatch.setattr(aoharu_task.cli_update, "_previous_records", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        aoharu_task.aoharu_update,
        "plan_update",
        lambda *args, **kwargs: SimpleNamespace(reuse=[], download=[]),
    )
    monkeypatch.setattr(
        aoharu_task.cli_update,
        "prepare_source",
        lambda target, items: target.mkdir(parents=True, exist_ok=True),
    )
    monkeypatch.setattr(
        aoharu_task.cli_update,
        "download_items",
        lambda *args, **kwargs: ([{"asset": "asset-1"}], []),
    )
    monkeypatch.setattr(
        aoharu_task.builder, "load_records", lambda target: [{"asset": "asset-1"}],
    )
    monkeypatch.setattr(aoharu_task.cli_update, "validate_text", lambda *args: None)
    monkeypatch.setattr(aoharu_task.fetch, "finalize_output", lambda *args, **kwargs: None)
    build_calls = []

    def fake_build_library(target, library, *, merge, skip_if_unchanged=False):
        build_calls.append({"merge": merge, "skip_if_unchanged": skip_if_unchanged})
        return {"generation": "g0005"}

    monkeypatch.setattr(aoharu_task.builder, "build_library", fake_build_library)
    events = []
    gc_calls = []

    def fake_plan(root, game, *, keep_index):
        gc_calls.append((str(root), game, keep_index))
        return SimpleNamespace(indexes=["aoharu/index/g0001.json"])

    def fake_apply(root, plan):
        return SimpleNamespace(indexes=["aoharu/index/g0001.json"])

    monkeypatch.setattr("core.library.prune.plan_gc", fake_plan)
    monkeypatch.setattr("core.library.prune.apply_gc", fake_apply)
    if cleanup_fails:
        def fail_cleanup(*args, **kwargs):
            raise OSError("access denied")

        monkeypatch.setattr(
            aoharu_task.cli_update,
            "prune_old_caches",
            fail_cleanup,
        )

    result = aoharu_task.run_update_task(
        library_root=tmp_path / "library",
        cache_root=cache,
        payload={"update_mode": mode},
        on_progress=events.append,
        opener=object(),
        prune_keep=1,
    )

    assert result == "g0005"
    assert build_calls == [{
        "merge": mode == "light", "skip_if_unchanged": False,
    }]
    assert gc_calls == [(str(tmp_path / "library"), "aoharu", 1)]
    assert any(
        event.phase == "prune" and "已清理 1 个旧索引" in event.message
        for event in events
    )
    if cleanup_fails:
        assert old_source.is_dir()
        assert any(
            event.phase == "prune" and "旧缓存清理失败" in event.message
            for event in events
        )
    else:
        assert not old_source.exists()
    assert target_source.is_dir()
    assert other_source.is_dir()


def test_batch_update_uses_installed_appv_without_latest_probe(tmp_path, monkeypatch):
    """batch 直接读取已安装 appv 的 catalog,不探测最新版本。"""
    installed = aoharu_task.cli_update.Installed(
        "g0004", "appv111", tmp_path / "aoharu", {"entries": []},
    )
    monkeypatch.setattr(aoharu_task.cli_update, "load_installed", lambda library: installed)
    monkeypatch.setattr(
        aoharu_task.cli_update,
        "latest_appv",
        lambda current, opener: pytest.fail("batch 不得探测最新版本"),
    )
    catalog_versions = []

    def fail_catalog(appv, cache_dir, opener):
        catalog_versions.append(appv)
        raise RuntimeError("catalog offline")

    monkeypatch.setattr(aoharu_task.fetch, "load_catalog", fail_catalog)
    with pytest.raises(RuntimeError, match="catalog offline"):
        aoharu_task.run_update_task(
            library_root=tmp_path,
            cache_root=tmp_path / "cache",
            payload={
                "update_mode": "batch",
                "selection": {"characters": ["yui"], "categories": ["card"]},
            },
            opener=object(),
        )

    assert catalog_versions == ["appv111"]


def test_batch_update_builds_library_without_unchanged_shortcut(tmp_path, monkeypatch):
    """batch 必须发布新增条目,不能按相同 appv/catalog 摘要跳过建库。"""
    game_root = tmp_path / "aoharu"
    installed = aoharu_task.cli_update.Installed(
        "g0004", "appv111", game_root, {"entries": []},
    )
    monkeypatch.setattr(aoharu_task.cli_update, "load_installed", lambda library: installed)
    monkeypatch.setattr(
        aoharu_task.fetch, "load_catalog", lambda appv, cache_dir, opener: (b"content", {}),
    )
    monkeypatch.setattr(
        aoharu_task.fetch,
        "load_application_catalog",
        lambda appv, cache_dir, opener: (b"application", {}),
    )

    class _Catalog:
        def __init__(self, raw, name):
            self.raw = raw

        def key_to_bundle(self):
            return {"source": self.raw}

    monkeypatch.setattr(aoharu_task, "Catalog", _Catalog)
    monkeypatch.setattr(aoharu_task.fetch, "family_specs", lambda keys: [])
    item = {
        "asset": "card.asset", "spec": "card-full", "id": "100110010",
        "source": "content",
    }
    monkeypatch.setattr(aoharu_task.fetch, "plan_items", lambda keys, specs: [item])
    monkeypatch.setattr(aoharu_task.cli_update, "_previous_records", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        aoharu_task.aoharu_update,
        "plan_update",
        lambda *args, **kwargs: SimpleNamespace(
            reuse=[], download=[SimpleNamespace(item=item)],
        ),
    )
    monkeypatch.setattr(
        aoharu_task.cli_update,
        "prepare_source",
        lambda target, items: target.mkdir(parents=True, exist_ok=True),
    )
    monkeypatch.setattr(
        aoharu_task.cli_update,
        "download_items",
        lambda *args, **kwargs: ([{"asset": "card.asset"}], []),
    )
    monkeypatch.setattr(
        aoharu_task.builder, "load_records", lambda target: [{"asset": "card.asset"}],
    )
    monkeypatch.setattr(aoharu_task.cli_update, "validate_text", lambda *args: [])
    monkeypatch.setattr(aoharu_task.fetch, "finalize_output", lambda *args, **kwargs: None)
    build_calls = []

    def fake_build_library(target, library, *, merge, skip_if_unchanged=False):
        build_calls.append({"merge": merge, "skip_if_unchanged": skip_if_unchanged})
        return {"generation": "g0005"}

    monkeypatch.setattr(aoharu_task.builder, "build_library", fake_build_library)
    monkeypatch.setattr(aoharu_task.cli_update, "prune_old_caches", lambda *args: [])

    derived = game_root / "derived" / "catalog.json"
    derived.parent.mkdir(parents=True)
    derived.write_text(json.dumps({
        "characters": [{"key": "yui"}],
        "scenes": [],
        "cards": [{"id": "100110010", "character": "yui"}],
        "photos": [],
    }), encoding="utf-8")

    generation = aoharu_task.run_update_task(
        library_root=tmp_path / "library",
        cache_root=tmp_path / "cache",
        payload={
            "update_mode": "batch",
            "selection": {"characters": ["yui"], "categories": ["card"]},
        },
        opener=object(),
    )

    assert generation == "g0005"
    assert build_calls == [{"merge": True, "skip_if_unchanged": False}]


def test_select_items_filters_story_cards_and_photos_by_character():
    """剧情、卡片与スチル按派生目录中的角色键筛选。"""
    catalog = {
        "characters": [{"key": "yui"}, {"key": "rio"}],
        "scenes": [
            {
                "id": "scene-yui", "character": "yui",
                "voice1": {"id": "voice-yui-1"}, "voice2": {"id": "voice-yui-2"},
            },
            {
                "id": "scene-rio", "character": "rio",
                "voice1": {"id": "voice-rio-1"}, "voice2": None,
            },
        ],
        "cards": [{"id": "card-yui", "character": "yui"},
                  {"id": "card-rio", "character": "rio"}],
        "photos": [{"id": "photo-yui", "character": "yui"},
                   {"id": "photo-rio", "character": "rio"}],
    }
    items = [
        {"spec": spec, "id": identifier, "scene_id": scene_id}
        for spec, identifier, scene_id in (
            ("text-master", "master", None),
            ("text-gametext-ja", "gametext", None),
            ("scene", "scene-yui1", "scene-yui"),
            ("scene", "scene-rio1", "scene-rio"),
            ("adult-thumb", "scene-yui", None),
            ("adult-thumb", "scene-rio", None),
            ("adult-icon", "scene-yui", None),
            ("adult-icon", "scene-rio", None),
            ("voice-normal", "voice-yui-1", None),
            ("voice-adult", "voice-yui-2", None),
            ("voice-normal", "voice-rio-1", None),
            ("card-full", "card-yui", None),
            ("card-thumb", "card-yui", None),
            ("card-full", "card-rio", None),
            ("card-thumb", "card-rio", None),
            ("photo-full", "photo-yui", None),
            ("photo-thumb", "photo-yui", None),
            ("photo-full", "photo-rio", None),
            ("photo-thumb", "photo-rio", None),
        )
    ]

    selected = aoharu_task._select_items(
        items, catalog, {"characters": ["yui"], "categories": ["story", "card", "photo"]},
    )

    assert {(item["spec"], item["id"]) for item in selected} == {
        ("text-master", "master"),
        ("text-gametext-ja", "gametext"),
        ("scene", "scene-yui1"),
        ("adult-thumb", "scene-yui"),
        ("adult-icon", "scene-yui"),
        ("voice-normal", "voice-yui-1"),
        ("voice-adult", "voice-yui-2"),
        ("card-full", "card-yui"),
        ("card-thumb", "card-yui"),
        ("photo-full", "photo-yui"),
        ("photo-thumb", "photo-yui"),
    }


def test_select_items_card_only_does_not_include_scenes():
    """只选卡片时保留卡片与文本,不把角色剧情带入计划。"""
    catalog = {
        "characters": [{"key": "yui"}],
        "scenes": [{"id": "scene-yui", "character": "yui"}],
        "cards": [{"id": "card-yui", "character": "yui"}],
        "photos": [],
    }
    items = [
        {"spec": "text-master", "id": "master"},
        {"spec": "scene", "id": "scene-yui1", "scene_id": "scene-yui"},
        {"spec": "adult-icon", "id": "scene-yui"},
        {"spec": "card-full", "id": "card-yui"},
        {"spec": "photo-full", "id": "photo-yui"},
    ]

    selected = aoharu_task._select_items(
        items, catalog, {"characters": ["yui"], "categories": ["card"]},
    )

    assert [(item["spec"], item["id"]) for item in selected] == [
        ("text-master", "master"), ("card-full", "card-yui"),
    ]


def test_select_items_rejects_unknown_character():
    """选择不存在于当前派生目录的角色时报错。"""
    with pytest.raises(RuntimeError, match="没有所选角色"):
        aoharu_task._select_items(
            [{"spec": "text-master", "id": "master"}],
            {"characters": [{"key": "yui"}], "scenes": [], "cards": [], "photos": []},
            {"characters": ["unknown"], "categories": ["story"]},
        )


def test_select_items_always_keeps_text_and_rejects_empty_resource_range():
    """文本总是进入计划;所选角色与分类没有资源时按契约报错。"""
    catalog = {"characters": [{"key": "yui"}], "scenes": [], "cards": [], "photos": []}
    with pytest.raises(RuntimeError, match="^所选范围内没有可补齐的资源$"):
        aoharu_task._select_items(
            [
                {"spec": "text-master", "id": "master"},
                {"spec": "text-gametext-ja", "id": "gametext"},
            ],
            catalog,
            {"characters": ["yui"], "categories": ["story"]},
        )
