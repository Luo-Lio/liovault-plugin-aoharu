"""Aoharu 独立构建器的离线测试:落盘方式、代际发布与失败回滚。"""

import hashlib
import json
import os
from pathlib import Path

import pytest

from core.library import manifest
from tools import aoharu_build_library as builder

CATALOG_HASH = "b" * 64
AA = "Assets/Hal.Unity/AA/"

H_EPISODE = (
    "chapter,prompt\n"
    '"1001100171","[COSTUME:yui|10010110010]\n'
    "[HMOVIE:1001100171]\n"
    '[VOICE1:30014102]\nシチュエーション：屋上・黄昏時"\n'
)


def _sidecar(
    source: Path,
    *,
    asset: str,
    dest: str,
    spec: str,
    data: bytes,
    bundle: str = "b.bundle",
) -> None:
    """在 ``source`` 下写入一份取回产物与它的 sidecar。

    Args:
        source: 取回目录。
        asset: Addressables 资源键。
        dest: 相对取回目录的落盘路径。
        spec: 资源族名。
        data: 文件字节。
        bundle: 来源 bundle 名。

    Returns:
        None

    复杂度:
        时间/空间 O(数据大小)。
    """
    target = source / dest
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    record = {
        "asset": asset,
        "id": Path(dest).stem,
        "bundle": bundle,
        "bundle_sha256": "c" * 64,
        "bytes": len(data),
        "dest": dest,
        "spec": spec,
        "scene_id": Path(dest).parent.name if spec == "scene" else None,
        "segment": Path(dest).stem if spec == "scene" else None,
    }
    meta = source / ".meta"
    meta.mkdir(exist_ok=True)
    digest = hashlib.sha1(asset.encode("utf-8")).hexdigest()[:24]
    (meta / f"{digest}.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )


def _source(root: Path, *, with_photo: bool = False, scenes: int = 2) -> Path:
    """铺设一份最小的 Aoharu 取回目录。

    Args:
        root: 取回目录。
        with_photo: 是否放入一条范围外的图片记录。
        scenes: 场景条数(每条 3 段)。

    Returns:
        Path: 取回目录。

    复杂度:
        时间/空间 O(文件大小)。
    """
    root.mkdir(parents=True, exist_ok=True)
    (root / "manifest.json").write_text(json.dumps({
        "schema": 2,
        "game": "aoharu",
        "appv": "appv110",
        "catalog_sha256": CATALOG_HASH,
    }), encoding="utf-8")
    scene_ids = ["1001100171", "1001100172", "1001100173"][:scenes]
    for scene_id in scene_ids:
        for segment in (1, 2, 3):
            _sidecar(
                root,
                asset=AA + f"Adult/SceneAnimationBytes/{scene_id}{segment}.bytes",
                dest=f"scene/{scene_id}/{segment}.mp4",
                spec="scene",
                data=f"{scene_id}-{segment}".encode(),
            )
        _sidecar(
            root,
            asset=AA + f"Adult/NSFW_Anime/Thumbnail/{scene_id}.png",
            dest=f"adult/thumb/{scene_id}.png",
            spec="adult-thumb",
            data=f"thumb-{scene_id}".encode(),
        )
        _sidecar(
            root,
            asset=AA + f"Adult/NSFW_Anime/Icon/{scene_id}.png",
            dest=f"adult/icon/{scene_id}.png",
            spec="adult-icon",
            data=f"icon-{scene_id}".encode(),
        )
    _sidecar(
        root,
        asset=AA + "Adult/Sound/Remote/Voice/30014102.wav",
        dest="voice/adult/30014102.m4a",
        spec="voice-adult",
        data=b"adult-voice",
    )
    _sidecar(
        root,
        asset=AA + "Normal/Sound/Remote/Voice/30014102.wav",
        dest="voice/normal/30014102.m4a",
        spec="voice-normal",
        data=b"normal-voice",
    )
    _sidecar(
        root,
        asset=AA + "Prompt/master/h_episode.csv",
        dest="text/master/h_episode.csv",
        spec="text-master",
        data=H_EPISODE.encode("utf-8"),
    )
    if with_photo:
        _sidecar(
            root,
            asset=AA + "Normal/Photo/FullScreen/1001100101.png",
            dest="photo/full/1001100101.png",
            spec="photo-full",
            data=b"photo",
        )
    return root


def test_build_publishes_live_tree_index_derived_catalog_and_pointer(tmp_path):
    """构建必须发布活树索引、派生目录并切换 manifest 指针。"""
    source = _source(tmp_path / "source")
    library = tmp_path / "library"

    summary = builder.build_library(source, library)

    assert summary["generation"] == "g0001"
    assert summary["appv"] == "appv110"
    assert summary["entries"] == 2 * 3 + 2 * 2 + 2 + 1
    assert summary["hardlinked"] == summary["entries"]
    assert summary["copied"] == 0
    assert summary["derived"]["totals"]["scenes"] == 2
    assert summary["derived"]["totals"]["segments"] == 6

    game_root = library / "aoharu"
    index = json.loads(
        (game_root / "index" / "g0001.json").read_text(encoding="utf-8")
    )
    assert index["game"] == "aoharu" and index["generation"] == "g0001"
    assert index["source"] == {"asset_version": "appv110", "catalog_hash": CATALOG_HASH}
    kinds = {}
    for entry in index["entries"]:
        kinds[entry["kind"]] = kinds.get(entry["kind"], 0) + 1
    assert kinds == {"anim": 6, "icon": 4, "voice": 2, "other": 1}

    catalog = json.loads(
        (game_root / "derived" / "catalog.json").read_text(encoding="utf-8")
    )
    assert catalog["generation"] == "g0001"
    assert catalog["source_mode"] == "offline_snapshot"
    assert len(catalog["scenes"]) == 2
    assert all(scene["missing_segments"] == [] for scene in catalog["scenes"])

    active = manifest.read_manifest(library)
    assert active is not None
    assert [game.generation for game in active.games] == ["g0001"]
    assert active.games[0].entry_count == summary["entries"]
    assert active.games[0].path == "aoharu"
    assert active.games[0].index == "aoharu/index/g0001.json"
    assert not (library / "generations").exists()

    # 暂存目录必须清干净,不留半成品。
    staging = library / ".staging"
    assert not staging.exists() or not any(staging.iterdir())


def _published_scene_file(library: Path, scene_id: str, segment: int) -> Path:
    """按代际索引找到某段场景的实际落盘路径。"""
    game_root = library / "aoharu"
    index = json.loads(
        (game_root / "index" / "g0001.json").read_text(encoding="utf-8")
    )
    key = AA + f"Adult/SceneAnimationBytes/{scene_id}{segment}.bytes"
    entry = next(item for item in index["entries"] if item["key"] == key)
    return game_root / entry["files"][0]["path"]


def test_build_hardlinks_by_default_and_copies_when_asked(tmp_path):
    """默认硬链接(不占额外空间);``copy_only`` 时不共享 inode。"""
    source = _source(tmp_path / "source")
    linked = tmp_path / "linked"
    builder.build_library(source, linked)
    source_file = source / "scene" / "1001100171" / "1.mp4"
    target_file = _published_scene_file(linked, "1001100171", 1)
    assert os.stat(source_file).st_ino == os.stat(target_file).st_ino
    assert os.stat(target_file).st_nlink == 2

    copied = tmp_path / "copied"
    summary = builder.build_library(source, copied, copy_only=True)
    assert summary["hardlinked"] == 0
    assert summary["copied"] == summary["entries"]
    copy_target = _published_scene_file(copied, "1001100171", 1)
    assert os.stat(source_file).st_ino != os.stat(copy_target).st_ino
    assert os.stat(copy_target).st_nlink == 1


def test_build_same_explicit_generation_is_idempotent(tmp_path):
    """同一版本的相同索引允许重跑,活树资产不重复。"""
    source = _source(tmp_path / "source")
    library = tmp_path / "library"
    builder.build_library(source, library, generation="g0001")
    before = sorted(
        path.relative_to(library / "aoharu").as_posix()
        for path in (library / "aoharu" / "assets").rglob("*")
        if path.is_file()
    )

    summary = builder.build_library(source, library, generation="g0001")

    after = sorted(
        path.relative_to(library / "aoharu").as_posix()
        for path in (library / "aoharu" / "assets").rglob("*")
        if path.is_file()
    )
    assert before == after
    assert summary["generation"] == "g0001"
    assert (library / "aoharu" / "index" / "g0001.json").is_file()


def test_skip_if_unchanged_keeps_active_generation(tmp_path):
    """相同源且开启跳过时，不重建也不新增代际。"""
    source = _source(tmp_path / "source")
    library = tmp_path / "library"
    first = builder.build_library(source, library)

    second = builder.build_library(source, library, merge=True, skip_if_unchanged=True)

    assert second["unchanged"] is True
    assert second["generation"] == first["generation"]
    assert sorted(
        path.name for path in (library / "aoharu" / "index").glob("*.json")
    ) == ["g0001.json"]
    active = manifest.read_manifest(library)
    assert active is not None
    assert active.games[0].generation == "g0001"


def test_skip_if_unchanged_applies_to_full_update(tmp_path):
    """网页自动更新走 full，源未变化时同样不重建。"""
    source = _source(tmp_path / "source")
    library = tmp_path / "library"
    builder.build_library(source, library)

    summary = builder.build_library(
        source, library, merge=False, skip_if_unchanged=True
    )

    assert summary["unchanged"] is True
    assert summary["generation"] == "g0001"
    assert sorted(
        path.name for path in (library / "aoharu" / "index").glob("*.json")
    ) == ["g0001.json"]


def test_skip_if_unchanged_rebuilds_when_library_file_is_missing(tmp_path):
    """相同源但活树缺文件时不能跳过，重建并把文件补回来。"""
    source = _source(tmp_path / "source")
    library = tmp_path / "library"
    builder.build_library(source, library)
    _published_scene_file(library, "1001100171", 1).unlink()

    summary = builder.build_library(
        source, library, merge=False, skip_if_unchanged=True
    )

    assert "unchanged" not in summary
    assert summary["generation"] == "g0002"
    assert _published_scene_file(library, "1001100171", 1).is_file()


def test_full_update_with_skip_does_not_carry_old_entries(tmp_path):
    """全量更新即使开启跳过，也不能把旧代际里源已删除的条目带进新代际。"""
    builder.build_library(_source(tmp_path / "two", scenes=2), tmp_path / "library")
    changed = _source(tmp_path / "one", scenes=1)
    document = json.loads((changed / "manifest.json").read_text(encoding="utf-8"))
    document["catalog_sha256"] = "d" * 64
    (changed / "manifest.json").write_text(json.dumps(document), encoding="utf-8")

    summary = builder.build_library(
        changed, tmp_path / "library", merge=False, skip_if_unchanged=True
    )

    assert "unchanged" not in summary
    assert summary["entries"] == 3 + 2 + 2 + 1
    index = json.loads(
        (tmp_path / "library" / "aoharu" / "index" / f"{summary['generation']}.json")
        .read_text(encoding="utf-8")
    )
    assert all("1001100172" not in entry["key"] for entry in index["entries"])


def test_skip_if_unchanged_rebuilds_when_source_changes(tmp_path):
    """源摘要变化时仍发布新代际。"""
    source = _source(tmp_path / "source")
    library = tmp_path / "library"
    builder.build_library(source, library)
    changed = _source(tmp_path / "changed")
    document = json.loads((changed / "manifest.json").read_text(encoding="utf-8"))
    document["catalog_sha256"] = "d" * 64
    (changed / "manifest.json").write_text(
        json.dumps(document), encoding="utf-8"
    )

    summary = builder.build_library(
        changed, library, merge=True, skip_if_unchanged=True
    )

    assert "unchanged" not in summary
    assert summary["generation"] == "g0002"


def test_rebuilding_same_source_adds_index_without_duplicate_assets(tmp_path):
    """相同源的后续构建发布新索引,复用现有活树资产。"""
    source = _source(tmp_path / "source")
    library = tmp_path / "library"

    first = builder.build_library(source, library)
    initial_assets = sorted(
        path.relative_to(library / "aoharu").as_posix()
        for path in (library / "aoharu" / "assets").rglob("*")
        if path.is_file()
    )
    second = builder.build_library(source, library)

    final_assets = sorted(
        path.relative_to(library / "aoharu").as_posix()
        for path in (library / "aoharu" / "assets").rglob("*")
        if path.is_file()
    )
    active = manifest.read_manifest(library)
    assert first["generation"] == "g0001"
    assert second["generation"] == "g0002"
    assert initial_assets == final_assets
    assert sorted(path.name for path in (library / "aoharu" / "index").glob("*.json")) == [
        "g0001.json", "g0002.json"
    ]
    assert active is not None
    assert active.games[0].path == "aoharu"
    assert active.games[0].index == "aoharu/index/g0002.json"
    assert second["derived"]["path"] == str(library / "aoharu" / "derived")


def test_generation_argument_keeps_existing_format_validation(tmp_path):
    """显式版本号仍需采用至少四位数字的 g 前缀格式。"""
    source = _source(tmp_path / "source")

    with pytest.raises(builder.BuildError, match="代际 id 不合法"):
        builder.build_library(source, tmp_path / "library", generation="g001")


def test_build_requires_at_least_one_scene_segment(tmp_path):
    """只有图片和文本的取回目录不能产出画廊代际。"""
    source = _source(tmp_path / "source", scenes=0)
    with pytest.raises(builder.BuildError, match="场景片段"):
        builder.build_library(source, tmp_path / "library")


@pytest.mark.parametrize("setup, needle", [
    ("missing", "manifest.json"),
    ("schema", "schema"),
    ("game", "游戏 id"),
    ("catalog", "catalog_sha256"),
])
def test_source_manifest_is_validated(tmp_path, setup, needle):
    """取回清单缺失或身份不对时明确报错。"""
    source = _source(tmp_path / "source")
    path = source / "manifest.json"
    if setup == "missing":
        path.unlink()
    else:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if setup == "schema":
            doc["schema"] = 3
        elif setup == "game":
            doc["game"] = "dotabyss"
        else:
            doc["catalog_sha256"] = "not-a-sha"
        path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(builder.BuildError, match=needle):
        builder.build_library(source, tmp_path / "library")


def test_missing_file_and_size_mismatch_are_reported(tmp_path):
    """sidecar 与盘上文件不一致时拒绝构建,并列出具体条目。"""
    source = _source(tmp_path / "source")
    (source / "scene" / "1001100171" / "2.mp4").unlink()
    with pytest.raises(builder.BuildError, match="文件缺失"):
        builder.build_library(source, tmp_path / "library")

    source = _source(tmp_path / "source2")
    (source / "scene" / "1001100171" / "3.mp4").write_bytes(b"longer-than-recorded")
    with pytest.raises(builder.BuildError, match="字节数不符"):
        builder.build_library(source, tmp_path / "library2")


def test_plan_rows_classifies_records_and_counts_out_of_scope(tmp_path):
    """スチル进入代际,背景等范围外资源计入 skipped。"""
    source = _source(tmp_path / "source", with_photo=True)
    _sidecar(
        source,
        asset=AA + "Normal/Background/100110010.png",
        dest="background/100110010.png",
        spec="background",
        data=b"background",
    )
    records = builder.load_records(source)
    rows, skipped = builder.plan_rows(records)

    assert skipped == {"background": 1}
    assert {row["kind"] for row in rows} == {"anim", "icon", "voice", "other"}
    assert all(row["original_name"] for row in rows)
    photo = next(row for row in rows if row["section"] == "photo")
    assert photo["group"] == "100110010" and photo["role"] == "photo"


def test_dry_run_prints_the_plan_without_touching_the_library(tmp_path, capsys):
    """``--dry-run`` 只打印计划,不创建库根。"""
    source = _source(tmp_path / "source", with_photo=True)
    _sidecar(
        source,
        asset=AA + "Normal/Background/100110010.png",
        dest="background/100110010.png",
        spec="background",
        data=b"background",
    )
    library = tmp_path / "library"

    code = builder.main(["--source", str(source), "--library", str(library), "--dry-run"])

    assert code == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["appv"] == "appv110"
    assert doc["scenes"] == 2
    assert doc["segments"] == 6
    assert doc["skipped"] == {"background": 1}
    assert not library.exists()


def test_identical_voice_in_both_families_shares_one_file(tmp_path):
    """两库同 ID 语音字节相同时复用同一落盘文件,两条条目都保留。"""
    source = _source(tmp_path / "source")
    adult = source / "voice" / "adult" / "30014102.m4a"
    normal = source / "voice" / "normal" / "30014102.m4a"
    shared = adult.read_bytes()
    normal.write_bytes(shared)
    for meta in (source / ".meta").glob("*.json"):
        record = json.loads(meta.read_text(encoding="utf-8"))
        if record.get("dest") == "voice/normal/30014102.m4a":
            record["bytes"] = len(shared)
            meta.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    library = tmp_path / "library"
    summary = builder.build_library(source, library)

    assert summary["deduplicated"] == 1
    index = json.loads(
        (library / "aoharu" / "index" / "g0001.json").read_text(
            encoding="utf-8"
        )
    )
    keys = {
        AA + "Adult/Sound/Remote/Voice/30014102.wav",
        AA + "Normal/Sound/Remote/Voice/30014102.wav",
    }
    entries = [entry for entry in index["entries"] if entry["key"] in keys]
    assert len(entries) == 2
    assert entries[0]["files"][0]["path"] == entries[1]["files"][0]["path"]
    assert (library / "aoharu" / entries[0]["files"][0]["path"]).is_file()


def test_same_path_with_different_content_is_refused(tmp_path, monkeypatch):
    """同桶同名但内容不同时拒绝构建,不静默覆盖。"""
    source = _source(tmp_path / "source")
    original = builder.paths.asset_relpath

    def forced(kind, digest, name):
        if kind == "voice":
            return "assets/voice/00000000/fixed.m4a"
        return original(kind, digest, name)

    monkeypatch.setattr(builder.paths, "asset_relpath", forced)
    with pytest.raises(builder.BuildError, match="落盘路径冲突"):
        builder.build_library(source, tmp_path / "library")


def test_live_tree_collision_preserves_existing_asset(tmp_path, monkeypatch):
    """同一活树路径出现不同完整摘要时拒绝合并且保留旧字节。"""
    source = _source(tmp_path / "source")
    changed_file = source / "scene" / "1001100171" / "1.mp4"
    original_bytes = changed_file.read_bytes()
    changed_bytes = b"changed scene bytes"
    original_digest = hashlib.sha256(original_bytes).hexdigest()
    changed_digest = hashlib.sha256(changed_bytes).hexdigest()
    original_asset_relpath = builder.paths.asset_relpath

    def forced(kind, digest, name):
        if kind == "anim" and digest in {original_digest, changed_digest}:
            return "assets/anim/deadbeef/1.mp4"
        return original_asset_relpath(kind, digest, name)

    monkeypatch.setattr(builder.paths, "asset_relpath", forced)
    library = tmp_path / "library"
    builder.build_library(source, library)
    target = library / "aoharu" / "assets" / "anim" / "deadbeef" / "1.mp4"
    assert target.read_bytes() == original_bytes

    changed_source = _source(tmp_path / "changed_source")
    changed_file = changed_source / "scene" / "1001100171" / "1.mp4"
    changed_file.write_bytes(changed_bytes)
    new_asset = AA + "Adult/NSFW_Anime/Icon/1001100199.png"
    _sidecar(
        changed_source,
        asset=new_asset,
        dest="adult/icon/1001100199.png",
        spec="adult-icon",
        data=b"new icon",
    )
    for metadata in (changed_source / ".meta").glob("*.json"):
        record = json.loads(metadata.read_text(encoding="utf-8"))
        if record.get("dest") == "scene/1001100171/1.mp4":
            record["bytes"] = len(changed_bytes)
            metadata.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    changed_rows, _ = builder.plan_rows(builder.load_records(changed_source))
    new_row = next(row for row in changed_rows if row["asset"] == new_asset)
    new_target = library / "aoharu" / original_asset_relpath(
        new_row["kind"], hashlib.sha256(b"new icon").hexdigest(), new_row["original_name"]
    )

    with pytest.raises(builder.BuildError, match="落盘路径冲突"):
        builder.build_library(changed_source, library)

    assert target.read_bytes() == original_bytes
    assert changed_file.read_bytes() == changed_bytes
    assert not new_target.exists()
    active = manifest.read_manifest(library)
    assert active is not None
    assert active.games[0].generation == "g0001"


def test_build_failure_cleans_staging_and_keeps_the_library_untouched(tmp_path, monkeypatch):
    """派生阶段失败时清掉暂存,活树与清单保持未发布状态。"""
    source = _source(tmp_path / "source")
    library = tmp_path / "library"

    def boom(*args, **kwargs):
        raise RuntimeError("派生失败")

    monkeypatch.setattr(builder.aoharu.MODULE, "build_derived", boom)
    with pytest.raises(RuntimeError):
        builder.build_library(source, library)

    assert not (library / "aoharu").exists()
    assert manifest.read_manifest(library) is None
    staging = library / ".staging"
    assert not staging.exists() or not any(staging.iterdir())


def test_merge_light_update_keeps_old_resources_and_rebuilds_derived(tmp_path):
    """轻量更新只带新卡片与角色表:旧场景、语音仍在新代际里,派生目录照常生成。"""
    full_source = _source(tmp_path / "full")
    library = tmp_path / "library"
    first = builder.build_library(full_source, library)

    light_source = tmp_path / "light"
    light_source.mkdir()
    (light_source / "manifest.json").write_text(json.dumps({
        "schema": 2,
        "game": "aoharu",
        "appv": "appv111",
        "catalog_sha256": "d" * 64,
    }), encoding="utf-8")
    _sidecar(
        light_source,
        asset=AA + "Prompt/master/h_episode.csv",
        dest="text/master/h_episode.csv",
        spec="text-master",
        data=H_EPISODE.encode("utf-8"),
    )
    _sidecar(
        light_source,
        asset=AA + "Normal/Card/Thumbnail/100110017.png",
        dest="card/thumb/100110017.png",
        spec="card-thumb",
        data=b"new-card",
    )

    second = builder.build_library(light_source, library, merge=True)

    assert second["generation"] == "g0002"
    assert second["entries"] == first["entries"] + 1
    index = json.loads(
        (library / "aoharu" / "index" / "g0002.json").read_text(encoding="utf-8")
    )
    keys = {entry["key"] for entry in index["entries"]}
    assert AA + "Adult/SceneAnimationBytes/10011001711.bytes" in keys
    assert AA + "Normal/Card/Thumbnail/100110017.png" in keys
    catalog = json.loads(
        (library / "aoharu" / "derived" / "catalog.json").read_text(encoding="utf-8")
    )
    assert catalog["generation"] == "g0002"
    assert len(catalog["scenes"]) == 2
