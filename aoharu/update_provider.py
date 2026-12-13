# -*- coding: utf-8 -*-
"""Aoharu 的更新范围与官方 appv 检查。"""

from __future__ import annotations

import time
from typing import Any

from core.game_update_contract import (
    UpdateContext,
    UpdateMode,
    base_item,
    readable_error,
    short_version,
    timeout_opener,
)


MODES = (
    UpdateMode(
        id="light",
        label="基础资料",
        description="只取角色文本、场景设定与卡片缩略图,刷新角色名与剧情列表;视频、原图与语音保持原样。",
    ),
    UpdateMode(
        id="full",
        label="完整资源",
        description="探测最新版本，取回全部角色、剧情、卡片、スチル与语音，并重建资源库。",
    ),
)

_PROBE_CACHE_TTL_SECONDS = 300.0
_PROBE_CACHE: dict[str, tuple[float, str]] = {}


class AoharuUpdateProvider:
    """Aoharu 的更新 provider。"""

    modes = MODES
    uses_manifest = False
    manifest_rules_version = None
    light_payload: dict[str, Any] = {}

    def default_manifest_cdn(self) -> str:
        """Aoharu 不使用通用下载清单，没有清单 CDN。"""
        return ""

    def check(self, ctx: UpdateContext) -> dict[str, Any]:
        """探测 Aoharu 最新 ``appv``,给出自动更新范围。"""
        current_version = str(ctx.pointer.get("source_asset_version") or "")
        try:
            from collector.fetch import no_proxy_opener
            from .tools.aoharu_update import latest_appv, load_installed

            installed = load_installed(ctx.library_root)
            active_opener = ctx.opener if ctx.opener is not None else no_proxy_opener()
            active_opener = timeout_opener(active_opener, ctx.network_timeout)
            now = time.monotonic()
            cached = _PROBE_CACHE.get(installed.appv)
            if (
                not ctx.refresh
                and cached is not None
                and now - cached[0] < _PROBE_CACHE_TTL_SECONDS
            ):
                latest = cached[1]
            else:
                latest = latest_appv(
                    installed.appv,
                    active_opener,
                    timeout=ctx.network_timeout,
                )
                _PROBE_CACHE[installed.appv] = (time.monotonic(), latest)
        except Exception as exc:  # noqa: BLE001 - 检查失败只影响该游戏状态
            return base_item(
                "aoharu",
                ctx.name,
                True,
                "unknown",
                ctx.checked_at,
                current_version=short_version(current_version),
                title="暂时无法检查更新",
                reason=f"检查 Aoharu 官方版本失败：{readable_error(exc)}",
            )

        if latest == installed.appv:
            return base_item(
                "aoharu",
                ctx.name,
                True,
                "current",
                ctx.checked_at,
                current_version=short_version(current_version),
                latest_version=short_version(latest),
                title="已是最新",
                notes="当前资源版本与官方目录一致。",
            )
        return base_item(
            "aoharu",
            ctx.name,
            True,
            "available",
            ctx.checked_at,
            current_version=short_version(current_version),
            latest_version=short_version(latest),
            title="有更新",
            notes=(
                "启动时会自动更新基础资料(角色名、场景设定与卡片缩略图);"
                "场景视频、原图与语音可在本页手动下载。"
            ),
            applyable=True,
        )


PROVIDER = AoharuUpdateProvider()
