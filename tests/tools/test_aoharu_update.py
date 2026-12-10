"""Aoharu 增量更新工具的离线测试:检查模式、缓存复用、失败不发布与旧缓存清理。"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
from pathlib import Path

import pytest

from games.aoharu.update import UpdateError
from tools import aoharu_fetch_cg as fetch
from tools import aoharu_update

AA = "Assets/Hal.Unity/AA/"
CARD_A = AA + "Normal/Card/FullScreen/100110001.png"
CARD_B = AA + "Normal/Card/FullScreen/100110002.png"
CARD_C = AA + "Normal/Card/FullScreen/100110099.png"
CARD_D = AA + "Normal/Card/FullScreen/100110003.png"
H_EPISODE = AA + "Prompt/master/h_episode.csv"
EPISODE = (
    "chapter,prompt\n"
    '"1","[COSTUME:yui|10010110010]\n[HMOVIE:1001100171]\n'
    'シチュエーション：屋上・黄昏時"\n'
)


def _entry(asset: str, *, bundle: str, path: str, data: bytes, kind: str = "icon") -> dict:
    """构造一条旧索引条目。"""
    return {
        "key": asset,
        "kind": kind,
        "group": "100110001",
        "tags": [],
        "files": [{
            "path": path,
            "role": kind,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }],
        "source_bundles": [{"name": bundle, "sha256": "f" * 64}],
        "depends_on": [],
        "complete": True,
        "ext": {},
        "closure_issues": [],
    }


def _library(root: Path, *, appv: str = "appv111", entries: list[dict] | None = None) -> Path:
    """铺设一份只含 Aoharu 指针的库清单。"""
    entries = entries or []
    game_root = root / "aoharu"
    (game_root / "index").mkdir(parents=True, exist_ok=True)
    generation = "g0001"
    index = {
        "schema": 1,
        "game": "aoharu",
        "generation": generation,
        "source": {"asset_version": appv, "catalog_hash": "0" * 64},
        "entries": entries,
    }
    (game_root / "index" / f"{generation}.json").write_text(
        json.dumps(index, ensure_ascii=False), encoding="utf-8"
    )
    manifest = {
        "schema": 1,
        "tool_version": "test",
        "generated_at": "2026-01-01T00:00:00Z",
        "games": [{
            "id": "aoharu",
            "generation": generation,
            "path": "aoharu",
            "source_asset_version": appv,
            "entry_count": len(entries),
            "complete": True,
            "index": f"aoharu/index/{generation}.json",
        }],
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return game_root


def _sidecar(
    root: Path,
    *,
    asset: str,
    dest: str,
    spec: str,
    bundle: str,
    data: bytes,
    identifier: str,
    kind: str = "icon",
    scene_id: str | None = None,
    segment: str | None = None,
) -> dict:
    """在取回目录写入文件与 sidecar。"""
    target = root / dest
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    record = {
        "asset": asset,
        "id": identifier,
        "dest": dest,
        "spec": spec,
        "bundle": bundle,
        "kind": kind,
        "source": "content",
        "scene_id": scene_id,
        "segment": segment,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "width": None,
        "height": None,
        "bundle_sha256": "b" * 64,
        "bundle_bytes": 1,
    }
    fetch.write_sidecar(root, asset, record)
    return record


def _old_cache(root: Path) -> Path:
    """铺设一份 appv111 取回目录:A 未变、B 换包、C 将被移除、文本未变。"""
    _sidecar(
        root, asset=CARD_A, dest="card/full/100110001.png", spec="card-full",
        bundle="a.bundle", data=b"card-a", identifier="100110001",
    )
    _sidecar(
        root, asset=CARD_B, dest="card/full/100110002.png", spec="card-full",
        bundle="old-b.bundle", data=b"card-b-old", identifier="100110002",
    )
    _sidecar(
        root, asset=CARD_C, dest="card/full/100110099.png", spec="card-full",
        bundle="c.bundle", data=b"card-c", identifier="100110099",
    )
    _sidecar(
        root, asset=H_EPISODE, dest="text/master/h_episode.csv", spec="text-master",
        bundle="text.bundle", data=EPISODE.encode(), identifier="h_episode", kind="text",
    )
    return root


def _old_entries() -> list[dict]:
    """旧索引里的四条资源;文件路径只用于移除口径,侧车存在时不会读取。"""
    return [
        _entry(CARD_A, bundle="a.bundle", path="assets/icon/aaaaaaaa/100110001.png", data=b"card-a"),
        _entry(CARD_B, bundle="old-b.bundle", path="assets/icon/bbbbbbbb/100110002.png", data=b"card-b-old"),
        _entry(CARD_C, bundle="c.bundle", path="assets/icon/cccccccc/100110099.png", data=b"card-c"),
        _entry(H_EPISODE, bundle="text.bundle", path="assets/other/dddddddd/h_episode.csv",
               data=EPISODE.encode(), kind="other"),
    ]


def test_check_reports_up_to_date_update_and_unknown(tmp_path, monkeypatch, capsys):
    library = tmp_path / "library"
    _library(library)

    monkeypatch.setattr(aoharu_update, "_appv_exists", lambda opener, appv: False)
    assert aoharu_update.run_update(
        library_root=library, cache_root=tmp_path / "cache", check=True, opener=object(),
    ) == 0
    assert "已是最新" in capsys.readouterr().out

    monkeypatch.setattr(
        aoharu_update, "_appv_exists",
        lambda opener, appv: appv == "appv112",
    )
    assert aoharu_update.run_update(
        library_root=library, cache_root=tmp_path / "cache", check=True, opener=object(),
    ) == 1
    assert "有更新" in capsys.readouterr().out

    def offline(opener, appv):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(aoharu_update, "_appv_exists", offline)
    assert aoharu_update.run_update(
        library_root=library, cache_root=tmp_path / "cache", check=True, opener=object(),
    ) == 2
    assert "无法判定" in capsys.readouterr().err


def test_prepare_source_removes_stale_sidecars_and_orphans(tmp_path):
    target = tmp_path / "library-appv112"
    keep_asset = CARD_A
    item = {
        "asset": keep_asset,
        "id": "100110001",
        "dest": "card/full/100110001.png",
        "bundle": "a.bundle",
        "spec": "card-full",
    }
    _sidecar(
        target, asset=keep_asset, dest=item["dest"], spec="card-full",
        bundle="a.bundle", data=b"keep", identifier="100110001",
    )
    _sidecar(
        target, asset=CARD_B, dest="card/full/100110002.png", spec="card-full",
        bundle="b.bundle", data=b"stale-asset", identifier="100110002",
    )
    (target / "orphan.png").write_bytes(b"orphan")
    (target / "manifest.json").write_text("{}", encoding="utf-8")

    result = aoharu_update.prepare_source(target, [item])

    assert result == {"sidecars": 1, "files": 2}
    assert (target / item["dest"]).read_bytes() == b"keep"
    assert (target / ".meta").is_dir()
    assert (target / "manifest.json").is_file()
    assert not (target / "orphan.png").exists()
    assert len(list((target / ".meta").glob("*.json"))) == 1


def test_prepare_source_remove_all_keeps_planned_files(tmp_path):
    target = tmp_path / "library-appv112"
    item = {
        "asset": CARD_A,
        "id": "100110001",
        "dest": "card/full/100110001.png",
        "bundle": "a.bundle",
        "spec": "card-full",
    }
    _sidecar(
        target, asset=CARD_A, dest=item["dest"], spec="card-full",
        bundle="a.bundle", data=b"keep", identifier="100110001",
    )

    assert aoharu_update.prepare_source(target, [item], remove_all=True) == {
        "sidecars": 1, "files": 0,
    }
    assert (target / item["dest"]).read_bytes() == b"keep"
    assert list((target / ".meta").glob("*.json")) == []


def test_reuse_item_hardlinks_and_writes_clean_sidecar(tmp_path):
    old = tmp_path / "old"
    target = tmp_path / "target"
    record = _sidecar(
        old, asset=CARD_A, dest="card/full/100110001.png", spec="card-full",
        bundle="a.bundle", data=b"reuse-me", identifier="100110001",
    )
    source = old / record["dest"]
    item = {
        "asset": CARD_A,
        "id": "100110001",
        "dest": "card/full/100110001.png",
        "bundle": "a.bundle",
        "spec": "card-full",
        "kind": "icon",
        "source": "content",
        "scene_id": None,
        "segment": None,
    }
    previous = {**record, "_available": True, "_source": str(source)}

    assert aoharu_update.reuse_item(item, previous, target) is True
    dest = target / item["dest"]
    assert dest.read_bytes() == b"reuse-me"
    assert os.path.samefile(source, dest)
    written = json.loads(
        (target / ".meta" / next((target / ".meta").glob("*.json")).name).read_text(
            encoding="utf-8"
        )
    )
    assert written["dest"] == item["dest"]
    assert written["bundle"] == "a.bundle"
    assert not any(key.startswith("_") for key in written)


def test_prune_old_caches_keeps_target_and_skips_junctions(tmp_path, monkeypatch, capsys):
    cache = tmp_path / "cache"
    old = cache / "library-appv110"
    keep = cache / "library-appv111"
    other = cache / "catalog"
    for path, body in ((old / "a.bin", b"old"), (old / "b.bin", b"old2"), (keep / "k.bin", b"k")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    other.mkdir()
    (cache / "library-notes.txt").write_text("keep", encoding="utf-8")

    monkeypatch.setattr(
        aoharu_update.os.path, "isjunction",
        lambda path: Path(path).name == "library-appv109",
    )
    junction = cache / "library-appv109"
    junction.mkdir()

    removed = aoharu_update.prune_old_caches(cache, keep)

    assert [Path(row["path"]).name for row in removed] == ["library-appv110"]
    assert removed[0]["files"] == 2
    assert removed[0]["bytes"] == 7
    assert not old.exists()
    assert keep.is_dir() and other.is_dir()
    assert (cache / "library-notes.txt").is_file()
    assert junction.is_dir()
    assert "跳过链接目录" in capsys.readouterr().err


class _FakeCatalog:
    """按构造名返回预设键表,替代真实 Addressables 解析。"""

    content: dict[str, str] = {}
    application: dict[str, str] = {}

    def __init__(self, raw, name):
        self._keys = self.content if name.endswith("content") else self.application

    def key_to_bundle(self) -> dict[str, str]:
        return dict(self._keys)


def _install_fake_fetch(monkeypatch, *, fail_assets: set[str] | None = None) -> list[str]:
    """替换 catalog、Catalog 与 fetch_item,返回实际下载的资源键列表。"""
    fetched: list[str] = []
    fail_assets = fail_assets or set()

    monkeypatch.setattr(
        aoharu_update.fetch, "load_catalog",
        lambda appv, cache, opener: (b'{"m_BuildResultHash":"fixture"}', {"content": "x"}),
    )
    monkeypatch.setattr(
        aoharu_update.fetch, "load_application_catalog",
        lambda appv, cache, opener: (b'{"m_BuildResultHash":"fixture"}', {"application": "y"}),
    )
    monkeypatch.setattr(aoharu_update, "Catalog", _FakeCatalog)
    _FakeCatalog.content = {
        CARD_A: "a.bundle",
        CARD_B: "b.bundle",
        CARD_D: "d.bundle",
    }
    _FakeCatalog.application = {H_EPISODE: "text.bundle"}

    def fake_fetch_item(item, out_dir, cache_dir, cdn, opener, *, force=False):
        if item["asset"] in fail_assets:
            raise RuntimeError("fixture failure")
        fetched.append(item["asset"])
        dest = out_dir / item["dest"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = EPISODE.encode() if item["asset"] == H_EPISODE else f"new-{item['id']}".encode()
        dest.write_bytes(data)
        record = {
            **item,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "width": None,
            "height": None,
            "bundle_sha256": "e" * 64,
            "bundle_bytes": 1,
        }
        fetch.write_sidecar(out_dir, item["asset"], record)
        return record

    monkeypatch.setattr(aoharu_update.fetch, "fetch_item", fake_fetch_item)
    return fetched


def test_finalize_output_manifest_is_accepted_by_real_builder(tmp_path):
    """更新写出的 manifest 必须能被真实建库器直接消费。"""
    source = tmp_path / "source"
    library = tmp_path / "library"
    scene = "1001100171"
    for segment in (1, 2, 3):
        _sidecar(
            source,
            asset=AA + f"Adult/SceneAnimationBytes/{scene}{segment}.bytes",
            dest=f"scene/{scene}/{segment}.mp4",
            spec="scene",
            bundle=f"scene-{segment}.bundle",
            data=f"mp4-{segment}".encode(),
            identifier=f"{scene}{segment}",
            kind="anim",
            scene_id=scene,
            segment=str(segment),
        )
    _sidecar(
        source,
        asset=AA + f"Adult/NSFW_Anime/Thumbnail/{scene}.png",
        dest=f"adult/thumb/{scene}.png",
        spec="adult-thumb",
        bundle="thumb.bundle",
        data=b"thumb",
        identifier=scene,
    )
    _sidecar(
        source,
        asset=AA + f"Adult/NSFW_Anime/Icon/{scene}.png",
        dest=f"adult/icon/{scene}.png",
        spec="adult-icon",
        bundle="icon.bundle",
        data=b"icon",
        identifier=scene,
    )
    _sidecar(
        source,
        asset=H_EPISODE,
        dest="text/master/h_episode.csv",
        spec="text-master",
        bundle="text.bundle",
        data=EPISODE.encode(),
        identifier="h_episode",
        kind="other",
    )

    fetch.finalize_output(
        source,
        appv="appv111",
        content_catalog=b'{"m_BuildResultHash":"fixture"}',
        content_hashes={"content": "x"},
        application_catalog=b'{"m_BuildResultHash":"fixture"}',
        application_hashes={"application": "y"},
    )
    summary = aoharu_update.builder.build_library(source, library)

    assert summary["generation"] == "g0001"
    assert summary["entries"] == 6
    derived = json.loads(
        (library / "aoharu" / "derived" / "catalog.json").read_text(encoding="utf-8")
    )
    assert derived["totals"]["scenes"] == 1
    assert derived["totals"]["segments"] == 3


def test_run_update_reuses_unchanged_downloads_delta_and_reports(tmp_path, monkeypatch):
    library = tmp_path / "library"
    _library(library, entries=_old_entries())
    cache = tmp_path / "cache"
    old = _old_cache(cache / "library-appv111")
    fetched = _install_fake_fetch(monkeypatch)
    builds: list[tuple[Path, Path]] = []

    def fake_build(source, target):
        builds.append((Path(source), Path(target)))
        return {"generation": "g0002", "entries": 4, "files": 4, "bytes": 100}

    monkeypatch.setattr(aoharu_update.builder, "build_library", fake_build)
    report_path = tmp_path / "report.json"

    code = aoharu_update.run_update(
        library_root=library,
        cache_root=cache,
        appv="appv112",
        download="changed",
        workers=2,
        out=report_path,
        opener=object(),
    )

    assert code == 0
    assert set(fetched) == {CARD_B, CARD_D}
    assert builds == [(cache / "library-appv112", library)]
    target = cache / "library-appv112"
    assert (target / "card/full/100110001.png").read_bytes() == b"card-a"
    assert os.path.samefile(old / "card/full/100110001.png", target / "card/full/100110001.png")
    assert (target / "card/full/100110002.png").read_bytes() == b"new-100110002"
    assert (target / "text/master/h_episode.csv").read_bytes() == EPISODE.encode()
    assert old.is_dir()
    assert not (target / "card/full/100110099.png").exists()
    assert (target / "manifest.json").is_file()
    assert (target / "gallery-data.js").is_file()

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["from"] == "appv111"
    assert report["to"] == "appv112"
    assert report["plan"] == {
        "total": 4, "reuse": 2, "download": 2, "new": 1, "changed": 1,
        "missing": 0, "forced": 0, "removed": 1,
    }
    assert report["removed"] == [CARD_C]
    assert report["generation"] == "g0002"


def test_run_update_download_all_forces_every_item(tmp_path, monkeypatch):
    """``--download all`` 不复用旧文件,全部重下。"""
    library = tmp_path / "library"
    _library(library, entries=_old_entries())
    cache = tmp_path / "cache"
    old = _old_cache(cache / "library-appv111")
    fetched = _install_fake_fetch(monkeypatch)
    monkeypatch.setattr(
        aoharu_update.builder, "build_library",
        lambda source, target: {"generation": "g0002", "entries": 4},
    )
    report_path = tmp_path / "report.json"

    code = aoharu_update.run_update(
        library_root=library,
        cache_root=cache,
        appv="appv112",
        download="all",
        workers=2,
        out=report_path,
        opener=object(),
    )

    assert code == 0
    assert set(fetched) == {CARD_A, CARD_B, CARD_D, H_EPISODE}
    target = cache / "library-appv112"
    assert (target / "card/full/100110001.png").read_bytes() == b"new-100110001"
    assert not os.path.samefile(old / "card/full/100110001.png", target / "card/full/100110001.png")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["plan"] == {
        "total": 4, "reuse": 0, "download": 4, "new": 0, "changed": 0,
        "missing": 0, "forced": 4, "removed": 1,
    }


def test_run_update_does_not_build_when_download_fails(tmp_path, monkeypatch):
    library = tmp_path / "library"
    _library(library)
    cache = tmp_path / "cache"
    _old_cache(cache / "library-appv111")
    _install_fake_fetch(monkeypatch, fail_assets={CARD_D})
    builds: list[Path] = []
    monkeypatch.setattr(
        aoharu_update.builder, "build_library",
        lambda source, target: builds.append(Path(source)),
    )

    code = aoharu_update.run_update(
        library_root=library,
        cache_root=cache,
        appv="appv112",
        download="changed",
        workers=1,
        out=tmp_path / "report.json",
        opener=object(),
    )

    assert code == 1
    assert builds == []
    assert (cache / "library-appv112" / "card/full/100110001.png").is_file()


def test_run_update_falls_back_to_library_files_when_old_cache_is_gone(tmp_path, monkeypatch):
    card_data = b"library-card"
    text_data = EPISODE.encode()
    game_root = tmp_path / "library" / "aoharu"
    card_path = "assets/icon/11111111/100110001.png"
    text_path = "assets/other/22222222/h_episode.csv"
    for relative, body in ((card_path, card_data), (text_path, text_data)):
        target = game_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    library = tmp_path / "library"
    entries = [
        _entry(CARD_A, bundle="a.bundle", path=card_path, data=card_data),
        _entry(H_EPISODE, bundle="text.bundle", path=text_path, data=text_data, kind="other"),
    ]
    _library(library, entries=entries)
    fetched = _install_fake_fetch(monkeypatch)
    monkeypatch.setattr(
        aoharu_update.builder, "build_library",
        lambda source, target: {"generation": "g0002", "entries": 2},
    )

    code = aoharu_update.run_update(
        library_root=library,
        cache_root=tmp_path / "cache",
        appv="appv112",
        download="changed",
        workers=1,
        out=tmp_path / "report.json",
        opener=object(),
    )

    assert code == 0
    assert set(fetched) == {CARD_B, CARD_D}
    target = tmp_path / "cache" / "library-appv112"
    assert os.path.samefile(game_root / card_path, target / "card/full/100110001.png")
    assert (target / "card/full/100110001.png").read_bytes() == card_data
    assert (target / "text/master/h_episode.csv").read_bytes() == text_data


def test_run_update_download_none_only_plans(tmp_path, monkeypatch, capsys):
    library = tmp_path / "library"
    _library(library)
    cache = tmp_path / "cache"
    _old_cache(cache / "library-appv111")
    _install_fake_fetch(monkeypatch)

    code = aoharu_update.run_update(
        library_root=library,
        cache_root=cache,
        appv="appv112",
        download="none",
        opener=object(),
    )

    assert code == 1
    assert "只对比" in capsys.readouterr().out
    assert not (cache / "library-appv112").exists()


def test_run_update_rejects_reuse_from_that_is_not_a_directory(tmp_path):
    library = tmp_path / "library"
    _library(library)
    with pytest.raises(UpdateError, match="--reuse-from"):
        aoharu_update.run_update(
            library_root=library,
            cache_root=tmp_path / "cache",
            appv="appv112",
            reuse_from=tmp_path / "missing",
            opener=object(),
        )
