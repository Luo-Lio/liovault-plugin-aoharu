# アオハル

## 观看形态

Aoharu 客户端里没有场景脚本：每段场景通常由三个 MP4 片段组成，官方新场景已出现第四段；容器只有一条视频流，没有音轨也没有字幕，H 场景台词由客户端在运行时用 AI 生成。因此本作不提供 TSKX 或 DOTABYSS 那种按句回放，观看层做的是场景档案：按角色分组浏览场景，按片段序号顺序播放，并展示 `h_episode.csv` 里的场景设定与两条固定语音。剧情页上方默认显示完整播放器，场景联系表在其后。完整播放器离开视口后选择场景会自动缩为 mini，保持列表位置；用户手动收起后在当前页面会话内维持 mini。桌面 mini 固定在右下角，900px 以下变为底部整宽条，620px 以下贴底；手动展开会滚回播放器，启用减少动态偏好时使用即时滚动。另做卡片与剧照画册，按角色筛选缩略图，点开看原图。只有场景设定、片段还没下载的场景也会进入档案，显示「片段 0 / 3」并列出待补片段；没有场景但已有卡片或剧照的角色同样保留在角色列表，用空态说明本机暂无场景。

`games/aoharu/module.py` 相应声明十一个资源段：场景片段 `scene`、场景封面 `scene-thumb`、场景图标 `scene-icon`、卡片原图 `card`、卡片缩略图 `card-thumb`、剧照原图 `photo`、剧照缩略图 `photo-thumb`、成人库语音 `voice-adult`、Normal 库语音 `voice-normal`、主数据 `text-master` 与游戏文本 `text-gametext`。背景、BGM 和界面图不在本期范围；卡片与剧照都已入库，页面用缩略图网格、点开看原图。`classify` 对范围外资源返回 `None`，让这些键在采集计划里显式缺席，而不是归进 `other` 后悄悄入库。

## 资源分类

`games/aoharu/classify.py` 按 Addressables location key 的前缀分类：

| 资源 | 键前缀 | 形态 |
| --- | --- | --- |
| 场景片段 | `Assets/Hal.Unity/AA/Adult/SceneAnimationBytes/` | 键为 10 位场景 ID 加 1 位数字；官方现有数据为 1 到 4，观看层接受到 16，超出会导致目录校验失败 |
| 场景缩略图 | `.../Adult/NSFW_Anime/Thumbnail/` | 以 10 位场景 ID 命名的 PNG；同目录下按角色前缀命名的四位缩略图（如 `3001.png`）不在发布范围，取回计划直接排除，更新校验也不再把它们当未知段拒绝 |
| 场景图标 | `.../Adult/NSFW_Anime/Icon/` | 以 10 位场景 ID 命名的 PNG |
| 卡片原图 | `.../Normal/Card/FullScreen/` | 以 9 位卡片 ID 命名的 PNG |
| 卡片缩略图 | `.../Normal/Card/Thumbnail/` | 以 9 位卡片 ID 命名的 PNG |
| 剧照原图 | `.../Normal/Photo/FullScreen/` | 9 位卡片 ID 加 1–3 位序号命名的 PNG |
| 剧照缩略图 | `.../Normal/Photo/Thumbnail/` | 与剧照原图同名 |
| 语音 | `.../Adult/Sound/Remote/Voice/`、`.../Normal/Sound/Remote/Voice/` | 键名为 `<8 位语音 ID>.wav`，bundle 内为 AAC/M4A，导出为 `.m4a` |
| 静态文本 | `Assets/Hal.Unity/AA/Prompt/master/` 与 `Assets/Goat.Unity/AA/GameText/JA/GameText.csv` | CSV |

成人库与 Normal 库共用的语音 ID 字节完全相同，构建时按同内容复用，内容不同仍拒绝落盘。

## 导出

场景片段以 `video` 角色出现，MP4 字节存在 TextAsset 里，通用导出器不认这个角色，所以 `AoharuModule.export_bundle` 单独取出 MP4 并按资源键命名，其余角色交给 `collector.unity.export_entries`。`convert`、`build_story` 和 `native_ui` 一律显式抛 `NotImplementedError`，不伪装成已接入通用转换协议。

## 场景、卡片与剧照目录

`AoharuModule.build_derived` 只读当前索引与游戏目录内文件，不访问网络、不修改素材，产出 `catalog.json`：角色、场景、片段、卡片、剧照、语音解析结果，以及缺段、缺缩略图、缺图标、缺卡片缩略图、缺剧照缩略图计数。场景集合取已入库片段与 `h_episode.csv` 场景设定的并集：只有设定没有片段的场景照常列出，`segments` 为空，`missing_segments` 为 1 到 3（实际片段序号超过 3 时按最大序号顺延）；角色集合取场景、卡片、剧照与场景设定的并集，因此零场景角色也能进总览并显示 `scene_count: 0`。`h_episode.csv` 必须在当前索引里，否则整份派生数据拒绝生成：没有场景设定的画廊会把 ID 当作标题，不如直接报缺件。卡片与剧照的角色归属先按卡片 ID 规则解析，解析不到时用同一代 `h_episode` 场景 ID 前四位中唯一对应的角色补齐；前缀有冲突时不猜。剧照按图 ID 排序，`card` 字段取前 9 位挂回所属卡片。

## 构建与取回

正式索引由 `tools/aoharu_build_library.py` 生成：复用模块的 `classify` 与 `build_derived`，把 `tools/aoharu_fetch_cg.py` 的输出硬链接进游戏目录。`tools/aoharu_monitor.py` 只做 catalog 版本与资源可达性监测，不下载正文。

## 更新

命令行增量更新由 `tools/aoharu_update.py` 完成，入口是 `dsv update --game aoharu`：

```text
python -m collector.cli update --game aoharu --library ..\data\library-root
python -m collector.cli update --game aoharu --library ..\data\library-root --check
```

命令从当前代际的 `appv` 向上探测官方 `catalog_<appv>.hash`，目标与当前相同时直接返回，不重建代际。拉取两份 catalog 后按资源键与 bundle 名对比现有取回缓存。未变条目从 `data/cache/aoharu/library-appv<旧版本>` 硬链接到新缓存，新增或换包的条目才下载；旧缓存被删时退回代际索引登记的文件。`--download none` 只对比，`--reuse-from` 指定别的取回目录，`--prune-old` 在建库成功后删除旧缓存。取回失败不发布新代际，重跑会按 sidecar 续传。

角色显示名优先从本代 `fixed_talk.csv` 的 `キャラキー` 与第 16 列 `フルネーム` 配对生成，`episode` 键用同一行左侧的 `キャラ` 补名；代码内置的 `CHARACTER_NAMES` 只作兜底。两边都没有名字的新角色按原始键展示并在进度中列出，不再阻断整次更新。现有 spec 前缀下出现 `classify.py` 不认识的新键形，会在对比阶段报错；全新资源前缀还要同时加进取回 spec，否则不会进入计划。

网页更新走 `tools/aoharu_task.py`，由 `POST /api/update/games/aoharu/apply` 以任务形式启动。更新坞只提供「完整资源」一档：基础资料由服务启动发现新版本时自动执行，不再有手动入口，它只取 `text-master`、`text-gametext-ja`、`card-thumb`、`photo-thumb`、`adult-thumb` 与 `adult-icon`，刷新角色名、剧情列表、卡片与剧照缩略图及场景封面；「完整资源」拉取两份 catalog 并比较资源键与包名，只下载新增或换包的条目，再用全部资源族重建完整代际。两档都不做 `catalog_sha256` 预比较；任务按目标 `appv` 拉取 catalog 并对比取回源，建库强制 `skip_if_unchanged=False`，同版本重跑也会合并补洞。显式更新与批量补全都以本次取回结果为准，建库不再因「版本未变」跳过发布，刚下载的条目不会被丢弃。`batch` 不经过 apply 接口，由游戏页按角色与分类直接向 `/api/tasks` 提交 `update_mode="batch"` 与 `selection`：任务固定使用当前已安装 `appv`，按派生目录筛出所选角色的场景、卡片与剧照，两个文本包始终保留，建库用 `merge=True` 保留未选条目。新代际发布成功后，任务清理缓存根下除本次 `appv` 以外的 `library-appv*` 源目录；链接目录跳过，清理失败只记进度消息，不影响已发布的结果。Aoharu 没有通用下载清单，不走 `refresh_index`，检查项里也不提供刷新清单入口。任务支持取消，取回或建库失败时不发布新代际。

## 资源包导入

维护者可以分发完整库树资源包。导入包要求 `index/gNNNN.json` 与 `derived/catalog.json`，选择逻辑在 `games/aoharu/import_package.py`。扫描按 `catalog.characters` 列出角色，分类为剧情、卡片与剧照，没有剧情分组，也没有界面素材。剧情带场景片段、场景封面与图标、场景语音；卡片与剧照各带原图与缩略图。`character` 为 `null` 的剧照不属于任何角色，按角色导入时不会选中。索引里的 `text-master` 与 `text-gametext` 条目始终导入，`h_episode.csv` 缺失会让下一轮目录重建失败。

导入后按新代际裁剪目录：场景只保留仍有片段的条目，卡片与剧照至少保留一张图，角色只保留仍有资源的条目，场景档案序号与统计块重算。只导入卡片或剧照时 `catalog.scenes` 为空数组，观看层接受这种形态。格式与事务细节见[资源包导入](../../technical/resource-import.md)。

## 资源删除

选择性删除由 `games/aoharu/deletion.py` 实现主程序要求的四个能力，请求体为 `{game: aoharu, action: delete, delete_characters, delete_stories}`。页面在角色详情提供「删除该角色资源」，在场景行提供单场景删除；两个入口只在本地会话显示，目录里只剩一个角色时整角入口隐藏，避免删空。角色键是目录里的 slug（`yui` 一类），场景键是 10 位场景 ID。角色选择删掉该角色的全部场景、卡片与スチル；场景选择只删该场景的片段、封面与图标，角色级立绘和卡片不动。スチル带 `card` 字段且前 9 位命中被删卡片时连带删除，`character` 为空的差分图也按此处理。语音按引用关系判定：一份语音还被任何存活场景的 `voice1` 或 `voice2` 引用就保留，同一 ID 在 adult 与 normal 双库并存时只删 `resolve_voice` 实际解析到的那一份。`text-master` 与 `text-gametext` 是全局共享，任何选择都不删。

计划形状是 `keys/story_keys/character_ids/art_ids` 四组字符串集合，`story_keys` 放场景 ID，`art_ids` 放被删卡片 ID。`build_derived` 不在删除后重跑整代重建，`catalog.json` 的残留行由 `filter_delete_artifacts` 摘除并重算角色场景数、档案序号与统计块。会删空全部角色的选择在校验期拒绝，整游戏删除走设置页的卸载入口。

## 游戏专属规则

资源路径、片段命名、角色键到显示名的映射只适用于 Aoharu。跨游戏的模块边界与资源库格式见[公共架构文档](../../technical/architecture.md)和[资源库格式](../../technical/library-format.md)。
