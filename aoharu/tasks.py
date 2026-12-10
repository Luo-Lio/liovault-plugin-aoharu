# -*- coding: utf-8 -*-
"""把 Aoharu 更新接进主服务任务队列。

命令行入口 :mod:`tools.aoharu_update` 保留给维护者;网页任务走这里的
``run_update_task``:同样的探测、增量取回与建库流程,外加进度回调、协作式
取消和三种更新范围。

- ``light``:只取 ``h_episode.csv``、游戏文本、卡片与スチル缩略图、场景封面与场景图标,
  并把旧代际条目合并进新代际;场景视频、原图与语音保持原样。
- ``batch``:按角色与资源分类补全剧情、卡片或スチル,并保留未选择的旧条目。
- ``full``:与命令行更新一致,取回全部资源族并重建完整代际。

``runner`` 契约见 :mod:`collector.tasks`:成功返回新代际 id,失败抛异常,
取消抛 :class:`collector.pipeline.Cancelled`。
"""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from collector.fetch import no_proxy_opener
from core.paths import default_catalog_cache_root
from collector.pipeline import Cancelled, ProgressEvent, _overall_percent
from core.catalog.addressables import Catalog
from games.aoharu import update as aoharu_update
from .tools import aoharu_build_library as builder
from .tools import aoharu_fetch_cg as fetch
from .tools import aoharu_update as cli_update

#: 轻量更新只取回的 spec:角色键、游戏文本、卡片与スチル缩略图、场景封面与场景图标。
LIGHT_SPECS = frozenset({
    "text-master",
    "text-gametext-ja",
    "card-thumb",
    "photo-thumb",
    "adult-thumb",
    "adult-icon",
})

#: 更新模式。
MODES = ("light", "full", "batch")

TEXT_SPECS = frozenset({"text-master", "text-gametext-ja"})


def _notify(
    on_progress: Callable[[Any], None] | None,
    phase: str,
    done: int,
    total: int,
    message: str = "",
) -> None:
    """发一次进度事件(没有回调或总量非正时跳过)。"""
    if on_progress is None or total <= 0:
        return
    on_progress(ProgressEvent(
        phase, done, total, message, percent=_overall_percent(phase, done, total)
    ))


def _check_cancel(should_cancel: Callable[[], bool] | None) -> None:
    """取消检查点:命中即抛 :class:`Cancelled`。"""
    if should_cancel is not None and should_cancel():
        raise Cancelled()


def _filter_specs(items: Iterable[dict[str, Any]], mode: str) -> list[dict[str, Any]]:
    """按更新模式收窄取回条目。"""
    rows = [item for item in items if isinstance(item, dict)]
    if mode == "light":
        return [item for item in rows if str(item.get("spec")) in LIGHT_SPECS]
    return rows


def _latest_initial_appv(opener) -> str:
    """从默认 appv 起点向上找到首个官方版本,再探测其后的最新版本。"""
    start = fetch.DEFAULT_APPV
    start_number = aoharu_update.parse_appv(start)
    limit = aoharu_update.DEFAULT_PROBE_LIMIT
    for number in range(start_number, start_number + limit):
        candidate = aoharu_update.format_appv(number)
        if cli_update._appv_exists(opener, candidate):
            return cli_update.latest_appv(candidate, opener)
    raise RuntimeError(f"从 {start} 向上 {limit} 个版本都没有可用的 Aoharu 官方 appv")


def _select_items(
    items: Iterable[dict[str, Any]],
    catalog: Mapping[str, Any],
    selection: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """按当前派生目录中的角色关系收窄条目,并始终保留建库所需文本。"""
    if not isinstance(catalog, Mapping) or not isinstance(selection, Mapping):
        raise ValueError("selection 与当前派生目录必须是对象")
    selected_characters = selection.get("characters")
    selected_categories = selection.get("categories")
    if (
        not isinstance(selected_characters, list)
        or not selected_characters
        or any(not isinstance(value, str) or not value for value in selected_characters)
    ):
        raise ValueError("selection.characters 必须是非空字符串列表")
    if (
        not isinstance(selected_categories, list)
        or not selected_categories
        or any(
            not isinstance(value, str) or value not in {"story", "card", "photo"}
            for value in selected_categories
        )
    ):
        raise ValueError("selection.categories 必须是非空的 story/card/photo 列表")

    characters = catalog.get("characters")
    known_characters = {
        row.get("key")
        for row in characters if isinstance(row, dict) and isinstance(row.get("key"), str)
    } if isinstance(characters, list) else set()
    unknown = [key for key in dict.fromkeys(selected_characters) if key not in known_characters]
    if unknown:
        raise RuntimeError(f"当前 Aoharu 目录没有所选角色: {', '.join(unknown)}")

    chosen = set(selected_characters)
    categories = set(selected_categories)
    scenes = catalog.get("scenes")
    selected_scenes = [
        scene for scene in scenes
        if isinstance(scene, dict)
        and isinstance(scene.get("character"), str)
        and scene["character"] in chosen
    ] if isinstance(scenes, list) else []
    scene_ids = {
        scene["id"] for scene in selected_scenes
        if isinstance(scene.get("id"), str) and scene["id"]
    }
    voice_ids = {
        voice.get("id")
        for scene in selected_scenes
        for voice in (scene.get("voice1"), scene.get("voice2"))
        if isinstance(voice, dict) and isinstance(voice.get("id"), str) and voice["id"]
    }
    card_rows = catalog.get("cards")
    card_ids = {
        row.get("id") for row in card_rows
        if isinstance(row, dict) and isinstance(row.get("character"), str)
        and row["character"] in chosen
        and isinstance(row.get("id"), str)
    } if isinstance(card_rows, list) else set()
    photo_rows = catalog.get("photos")
    photo_ids = {
        row.get("id") for row in photo_rows
        if isinstance(row, dict) and isinstance(row.get("character"), str)
        and row["character"] in chosen
        and isinstance(row.get("id"), str)
    } if isinstance(photo_rows, list) else set()

    selected: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        spec = str(item.get("spec", ""))
        identifier = item.get("id")
        include = spec in TEXT_SPECS
        if "story" in categories:
            include = include or (
                spec == "scene" and item.get("scene_id") in scene_ids
            ) or (
                spec in {"adult-thumb", "adult-icon"} and identifier in scene_ids
            ) or (
                spec in {"voice-normal", "voice-adult"} and identifier in voice_ids
            )
        if "card" in categories:
            include = include or (
                spec in {"card-full", "card-thumb"} and identifier in card_ids
            )
        if "photo" in categories:
            include = include or (
                spec in {"photo-full", "photo-thumb"} and identifier in photo_ids
            )
        if include:
            selected.append(item)

    if not any(item.get("spec") not in TEXT_SPECS for item in selected):
        raise RuntimeError("所选范围内没有可补齐的资源")
    return selected


#: 下载并发上限，与服务设置的 1–32 保持同一范围。
MAX_CONCURRENCY = 32


def _concurrency(workers: int) -> int:
    """把任务并发压到 1..32。

    Args:
        workers: 全局下载并发设置或调用方传入的值。

    Returns:
        int: 1 到 32 之间的并发数。
    """
    return max(1, min(MAX_CONCURRENCY, int(workers)))


def run_update_task(
    *,
    library_root: str | Path,
    cache_root: str | Path | None = None,
    payload: dict | None = None,
    on_progress: Callable[[Any], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    workers: int = cli_update.DEFAULT_WORKERS,
    opener: Any | None = None,
    prune_keep: int = 0,
) -> str:
    """执行一次 Aoharu 更新任务,返回新代际 id。

    Args:
        library_root: 库根目录(含 ``manifest.json``)。
        cache_root: catalog 与取回目录的根;``None`` 用默认缓存目录。
        payload: 任务 payload;读 ``update_mode``(``light`` / ``full`` / ``batch``,缺省 full)。
        on_progress: 进度回调,接收 :class:`collector.pipeline.ProgressEvent`。
        should_cancel: 协作式取消谓词。
        workers: 取回并发数(1..32,与服务全局下载并发设置一致)。
        opener: 可注入 opener;测试用。
        prune_keep: 发布后保留的旧代际个数;``0`` 关闭旧索引与孤儿资产回收。

    Returns:
        str: 新激活的代际 id;已是最新时返回当前代际 id。

    Raises:
        UpdateError: 库状态或参数不满足更新前提。
        RuntimeError: 取回或建库失败。
        Cancelled: 取消请求命中。
    """
    library = Path(library_root)
    cache_dir = (
        Path(cache_root) if cache_root is not None
        else default_catalog_cache_root(cli_update.GAME)
    )
    mode = str((payload or {}).get("update_mode") or "full")
    if mode not in MODES:
        raise ValueError(f"update_mode 必须是 {'/'.join(MODES)}")
    concurrency = _concurrency(workers)

    try:
        installed = cli_update.load_installed(library)
    except aoharu_update.UpdateError as exc:
        if mode != "full":
            raise aoharu_update.UpdateError(
                f"Aoharu 的 {mode} 更新需要已安装代际;首次安装必须使用 full"
            ) from exc
        installed = None
    client = opener or no_proxy_opener()

    first_install = installed is None
    task_label = "首次安装" if first_install else "更新"
    _notify(on_progress, "select", 0, 1, f"{task_label}:检查 Aoharu 官方版本…")
    _check_cancel(should_cancel)
    if mode == "batch":
        assert installed is not None
        target = installed.appv
        _notify(on_progress, "select", 1, 1, f"补全当前版本 {target}")
    else:
        try:
            target = (
                _latest_initial_appv(client)
                if installed is None
                else cli_update.latest_appv(installed.appv, client)
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RuntimeError(f"无法判定 Aoharu 最新版本: {exc}") from None
        _notify(on_progress, "select", 1, 1, f"{task_label}目标版本 {target}")

        if installed is not None:
            current_number = aoharu_update.parse_appv(installed.appv)
            target_number = aoharu_update.parse_appv(target)
            if target_number < current_number:
                raise RuntimeError(f"不能把 Aoharu 从 {installed.appv} 回退到 {target}")
    _check_cancel(should_cancel)
    try:
        raw_content, content_hashes = fetch.load_catalog(target, cache_dir, client)
        raw_app, app_hashes = fetch.load_application_catalog(target, cache_dir, client)
        content_keys = Catalog(raw_content, f"{cli_update.GAME}-content").key_to_bundle()
        app_keys = Catalog(raw_app, f"{cli_update.GAME}-application").key_to_bundle()
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError,
            ValueError) as exc:
        raise RuntimeError(f"无法读取 {target} 的 catalog: {exc}") from None

    specs = fetch.family_specs(fetch.FAMILY_KEYS)
    content_specs = [spec for spec in specs if spec.source == "content"]
    app_specs = [spec for spec in specs if spec.source == "application"]
    items = fetch.plan_items(content_keys, content_specs) + fetch.plan_items(app_keys, app_specs)
    for item in items:
        item["cdn"] = fetch.cdn_base(target, str(item["source"]))
    if mode == "light":
        items = _filter_specs(items, mode)
    elif mode == "batch":
        derived_path = installed.game_root / "derived" / "catalog.json"
        try:
            derived_catalog = json.loads(derived_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"无法读取当前代际派生目录 {derived_path}: {exc}") from None
        if not isinstance(derived_catalog, dict):
            raise RuntimeError(f"当前代际派生目录不是 JSON 对象: {derived_path}")
        selection = (payload or {}).get("selection")
        if not isinstance(selection, dict):
            raise ValueError("batch 更新必须提供 selection 对象")
        items = _select_items(items, derived_catalog, selection)
    if not items:
        raise RuntimeError("本次更新范围内没有可取回的 Aoharu 资源")

    old_source = (
        cache_dir / f"{cli_update.SOURCE_PREFIX}{installed.appv}"
        if installed is not None else None
    )
    if old_source is not None and not old_source.is_dir():
        old_source = None
    old_entries = installed.index.get("entries") or [] if installed is not None else []
    previous = cli_update._previous_records(
        items,
        old_source=old_source,
        game_root=installed.game_root if installed is not None else library / cli_update.GAME,
        entries=old_entries,
    )
    published = {
        str(entry["key"])
        for entry in old_entries
        if isinstance(entry, dict) and isinstance(entry.get("key"), str)
    }
    plan = aoharu_update.plan_update(
        items, previous,
        available=lambda record: bool(record.get("_available")),
        published=published,
    )

    target_dir = cache_dir / f"{cli_update.SOURCE_PREFIX}{target}"
    if target_dir.is_dir():
        manifest_path = target_dir / builder.SOURCE_MANIFEST
        if manifest_path.is_file():
            try:
                existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                existing = None
            if isinstance(existing, dict) and existing.get("appv") not in (None, target):
                raise RuntimeError(
                    f"缓存目录 {target_dir} 属于 {existing.get('appv')},不是 {target}"
                )

    _check_cancel(should_cancel)
    cli_update.prepare_source(target_dir, items)
    for decision in plan.reuse:
        if decision.previous is not None:
            cli_update.reuse_item(decision.item, decision.previous, target_dir)

    if plan.download:
        _notify(on_progress, "download", 0, len(plan.download), f"{task_label}:准备下载…")
    fetched, failures = cli_update.download_items(
        [decision.item for decision in plan.download],
        target_dir,
        client,
        workers=concurrency,
        force=False,
        on_progress=lambda done, total: _notify(
            on_progress, "download", done, total, f"{done}/{total} 条"
        ),
        should_cancel=should_cancel,
    )
    if failures:
        first = failures[0]
        raise RuntimeError(
            f"取回失败 {len(failures)} 条,未发布新代际: "
            f"{first.get('asset')}: {first.get('error')}"
        )

    _notify(on_progress, "export", 1, 1, f"{task_label}:校验取回目录…")
    _check_cancel(should_cancel)
    try:
        records = builder.load_records(target_dir)
        expected = {str(item["asset"]) for item in items}
        actual = {str(record["asset"]) for record in records}
        if expected != actual:
            missing = sorted(expected - actual)[:10]
            extra = sorted(actual - expected)[:10]
            raise RuntimeError(f"新缓存条目与计划不一致;缺 {missing},多 {extra}")
        unknown = cli_update.validate_text(target_dir, items)
        if unknown:
            _notify(
                on_progress, "export", 1, 1,
                f"{len(unknown)} 个新角色没有显示名，先按原始键展示："
                + "、".join(unknown[:5]),
            )
        fetch.finalize_output(
            target_dir,
            appv=target,
            content_catalog=raw_content,
            content_hashes=content_hashes,
            application_catalog=raw_app,
            application_hashes=app_hashes,
            records=fetched,
            failures=[],
        )
        merge_message = (
            "首次安装:构建资源库并生成派生目录…"
            if first_install else "合并旧代际并重建派生目录…"
        )
        _notify(on_progress, "merge", 1, 1, merge_message)
        _check_cancel(should_cancel)
        summary = builder.build_library(
            target_dir, library,
            merge=installed is not None and mode in {"light", "batch"},
            # 更新与批量补全都以「本次取回结果」为准：同 appv 重跑也要发布
            # 新代际，否则刚补齐的条目会被 skip_if_unchanged 静默丢掉。
            skip_if_unchanged=False,
        )
    except (aoharu_update.UpdateError, builder.BuildError, RuntimeError,
            FileExistsError, OSError, ValueError) as exc:
        raise RuntimeError(f"建库失败,未发布新代际: {exc}") from None

    generation = summary.get("generation")
    if not isinstance(generation, str) or not generation:
        raise RuntimeError("建库完成但没有返回代际 id")

    try:
        removed = cli_update.prune_old_caches(cache_dir, target_dir)
    except OSError as exc:
        _notify(on_progress, "prune", 1, 1, f"旧缓存清理失败：{cache_dir}: {exc}")
    else:
        if removed:
            _notify(
                on_progress, "prune", 1, 1,
                f"已清理 {len(removed)} 个旧版本源缓存",
            )

    if prune_keep > 0:
        from core.library.prune import GcError, apply_gc, plan_gc
        from core.library.schema import IncompatibleLibrary

        try:
            plan = plan_gc(library, cli_update.GAME, keep_index=prune_keep)
            applied = apply_gc(library, plan)
        except (GcError, IncompatibleLibrary, OSError, ValueError) as exc:
            _notify(on_progress, "prune", 1, 1, f"旧代际回收失败：{exc}")
        else:
            if applied.indexes:
                _notify(
                    on_progress, "prune", len(applied.indexes), len(plan.indexes),
                    f"已清理 {len(applied.indexes)} 个旧索引",
                )

    publish_message = (
        f"首次安装已发布 {generation}"
        if first_install else
        f"源未变化，保留 {generation}" if summary.get("unchanged")
        else f"已发布 {generation}"
    )
    _notify(on_progress, "publish", 1, 1, publish_message)
    return generation
