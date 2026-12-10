# LioVault 插件：アオハル（Aoharu）

Aoharu 的 LioVault 游戏插件。插件提供游戏模块、清单与观看层页面，主程序通过 `plugin.json` 加载；页面依赖的共享模块由主程序 `/app/core/` 提供。

游戏资源格式、分类规则与解析边界见 [docs/game.md](docs/game.md)。

## 目录

```text
aoharu/                         Python 包，含 plugin.json、game.json
aoharu/tools/                   随插件包分发的 Aoharu 更新工具
aoharu/tasks.py                 主服务任务队列使用的更新任务适配器
viewer/app/games/aoharu/        游戏页面与目录模块
viewer/app/assets/games/aoharu/ 游戏品牌图（icon、cover）
tests/                          Python 测试与合成清单夹具
tools/                          Aoharu 数据构建、取回、监控与更新开发入口
tests/tools/                    上述工具的离线测试
tests/viewer/                   Node 观看层测试
conftest.py                     把本仓测试接入主程序共享契约
```

## 开发环境

需要 Python 3.12、Node.js 22 与 LioVault 主程序源码。测试默认从本仓向上查找 `LioVault/`；独立检出或主程序不在相邻位置时，把 `LIOVAULT_ROOT` 指向它的 `LioVault/` 目录：

```powershell
$env:LIOVAULT_ROOT = "<主程序源码>/LioVault"
```

如果本仓检出在主程序工作区内，通常不需要设置。

运行 Python 测试：

```powershell
python -B -m pytest
```

观看层测试会先把主程序的共享 `viewer/app/core` 复制到本仓，再交给 Node。该副本只用于测试，不会进入插件包：

```powershell
npm test
```

直接从工作目录加载插件，不打包、不签名：

```powershell
cd <主程序源码>/LioVault
python -B -m collector.cli serve --library <库路径> --port 10724 --no-browser --no-tray --plugin-dir <本仓根>
```

打开 `http://127.0.0.1:10724/`，设置 → 插件里应显示 Aoharu 的来源为「开发目录」。开发插件优先于同 id 的已安装版本，不参与移除。

## 构建与安装

构建未签名包，用于检查包内布局：

```powershell
python -B "$env:LIOVAULT_ROOT\tools\build_plugin.py" --plugin aoharu --source aoharu --viewer viewer/app/games/aoharu --no-sign --out dist
```

正式包由维护者用插件仓库私钥签名，不使用 `--no-sign`。构建工具会读取 `aoharu/plugin.json` 与 `aoharu/game.json`，把 Python 包放到 zip 的 `aoharu/`，把页面放到 `viewer/app/games/aoharu/`，品牌图放到 `viewer/app/assets/games/aoharu/`，并写入 `files.json` 与签名。品牌图按 `--viewer` 目录的相邻位置自动发现，不需要额外参数。私钥不进入仓库，也不通过 PR 传递。

安装正式包走主程序的「设置 → 插件」：在线仓库是主入口，离线导入只接受同源签名包。

## 版本与贡献

- 改游戏模块或页面后，更新 `aoharu/plugin.json` 的 `version`；兼容的主程序最低版本写在 `minAppVersion`。
- 插件加载 API 当前为 `apiVersion: 1`。改变入口、依赖或页面契约时先确认主程序仍兼容。
- PR 需要同时通过 Python 与 Node 测试；不要提交游戏资源、密钥、日志或本机路径。
- Aoharu 专属数据构建、取回、监控与更新实现位于本仓 `aoharu/tools/`，可从仓库根目录的 `tools/` 开发入口运行；插件包会把 `aoharu/` 整体打包，因此已安装插件也包含这些运行时代码。
- `aoharu/tasks.py` 提供服务端更新任务适配器，并由 `aoharu.module:MODULE` 的可选能力 `run_update_task` 暴露；更新任务测试与资源包导入测试位于本仓 `tests/`。
