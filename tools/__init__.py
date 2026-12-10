"""Aoharu 开发工具及主程序共享工具的合并包。

插件仓只携带游戏专属工具；``LIOVAULT_ROOT`` 下的主程序 ``tools`` 仍提供
共享工具。把主程序目录追加到包搜索路径后，插件侧的专属模块优先解析，
未迁移的共享模块仍可按原导入路径使用。
"""

from __future__ import annotations

import sys
from pathlib import Path


_repo_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_repo_root))

from workspace_paths import main_root  # noqa: E402

_main_root = main_root(_repo_root)
_main_tools = _main_root / "tools"
if _main_tools.is_dir() and str(_main_tools) not in __path__:
    __path__.append(str(_main_tools))
if _main_root.is_dir() and str(_main_root) not in sys.path:
    # 允许从插件仓直接执行 ``python -m tools.aoharu_update``。
    sys.path.insert(1, str(_main_root))

if _main_root.is_dir():
    import games

    _plugin_root = Path(__file__).resolve().parents[1]
    if str(_plugin_root) not in games.__path__:
        games.__path__.insert(0, str(_plugin_root))
