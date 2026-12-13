# -*- coding: utf-8 -*-
"""Aoharu 资源版本探测与增量更新对比。

本模块只做纯计算:解析资源版本号、按 catalog 指纹探测最新版本、把新旧资源
条目对比成「复用 / 新增 / 换包 / 缺文件 / 移除」几类。网络读取、硬链接与
建库由 ``tools/aoharu_update.py`` 完成,因此这里的规则可以离线测试。

判定以 Addressables 的 bundle 名为准:bundle 名带内容哈希,同名即同一份
字节;条目键存在但 bundle 名变了,按换包处理,不做内容猜测。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from . import classify as classify_keys
from . import parse as parse_text

#: ``appv`` 版本目录的唯一合法写法。
APPV_RE = re.compile(r"appv([0-9]+)\Z")

#: 自动探测的默认步长与上限:先看 10 个,顶端仍存在时继续扩到 50 个。
DEFAULT_PROBE_WINDOW = 10
DEFAULT_PROBE_LIMIT = 50

#: 需要角色前缀校验的资源族。
CARD_SPECS = frozenset({"card-full", "card-thumb"})
PHOTO_SPECS = frozenset({"photo-full", "photo-thumb"})
VOICE_SPECS = frozenset({"voice-normal", "voice-adult"})


class UpdateError(RuntimeError):
    """资源版本或条目不满足更新前提。"""


def parse_appv(value: str) -> int:
    """把 ``appv111`` 解析成整数 ``111``。

    Args:
        value: 版本目录名。

    Returns:
        int: 版本号。

    Raises:
        UpdateError: 不是 ``appv`` 加非负整数。

    复杂度:
        时间/空间 O(len(value))。
    """
    if not isinstance(value, str):
        raise UpdateError(f"appv 必须是字符串: {value!r}")
    match = APPV_RE.fullmatch(value)
    if match is None:
        raise UpdateError(f"appv 格式应为 appv 加数字: {value!r}")
    return int(match.group(1))


def format_appv(number: int) -> str:
    """把整数版本号写成 ``appv111``。

    Args:
        number: 非负整数版本号。

    Returns:
        str: 版本目录名。

    Raises:
        UpdateError: 不是非负整数。

    复杂度:
        时间/空间 O(1)。
    """
    if isinstance(number, bool) or not isinstance(number, int) or number < 0:
        raise UpdateError(f"appv 版本号必须是非负整数: {number!r}")
    return f"appv{number}"


def probe_latest(
    current: str,
    exists: Callable[[str], bool],
    *,
    window: int = DEFAULT_PROBE_WINDOW,
    limit: int = DEFAULT_PROBE_LIMIT,
) -> str:
    """从当前版本向上连续探测,返回最后一个存在的 ``appv``。

    先探测 ``current+1 .. current+window``;若窗口顶端仍存在,继续按同样步长
    向上扩,最多探测 ``limit`` 个候选。遇到第一个不存在的版本即停止,把
    「版本号连续」当作官方发布口径,不跳过空洞继续向上找。

    Args:
        current: 当前已安装的版本目录名。
        exists: 判断某个版本是否存在的回调;由调用方决定 403 与网络错误的语义。
        window: 每批探测的候选数,必须为正。
        limit: 最多探测多少个候选,必须不小于 ``window``。

    Returns:
        str: 最后一个存在的版本;一个都不存在时返回 ``current``。

    Raises:
        UpdateError: ``current`` 不合法或窗口参数不合法。

    复杂度:
        时间 O(探测次数),空间 O(1)。
    """
    if window < 1:
        raise ValueError("window 必须为正")
    if limit < window:
        raise ValueError("limit 不能小于 window")
    number = parse_appv(current)
    latest = number
    offset = 1
    while offset <= limit:
        end = min(offset + window - 1, limit)
        missing = False
        for candidate in range(offset, end + 1):
            appv = format_appv(number + candidate)
            if exists(appv):
                latest = number + candidate
            else:
                missing = True
                break
        if missing:
            break
        offset = end + 1
    return format_appv(latest)


def validate_items(
    items: Iterable[Mapping[str, Any]],
    *,
    classify: Callable[[str], Mapping[str, Any] | None] | None = None,
    tolerated: Iterable[str] = (),
) -> list[str]:
    """校验计划条目属于已知资源段,并返回无法归属的角色前缀。

    只校验**本次计划内的条目**:catalog 里还有背景、BGM、界面图等范围外
    资源,``classify`` 对它们返回 ``None`` 是预期的,不能因此拒绝整次更新。

    旧取回缓存里可能留着前缀匹配、分类器却不识别的历史键,建库一直跳过
    它们。``tolerated`` 传入这些旧键时沿用原口径;不在其中的未知段仍然
    报错,避免新资源被静默丢弃。按角色前缀命名的封面缩略图
    (``Thumbnail/3001.png`` 一类)是 catalog 里长期存在的范围外键,不发布
    入库,也不依赖旧缓存才被容忍,否则首次安装每次都会被它们拒绝。

    官方新增角色时,卡片与语音前缀会先于代码里的映射出现。这里只把无法
    归属的条目作为返回值报告,不再拒绝整次更新:页面可以把它们显示为
    「未归属」,等 ``fixed_talk.csv`` 提供显示名后自然归位。

    Args:
        items: ``plan_items`` 产出的条目。
        classify: 资源键分类函数;缺省用本模块的分类器。
        tolerated: 已存在于旧代际或旧缓存、允许继续跳过的资源键。

    Returns:
        list[str]: 无法归属到已知角色的资源说明;空列表表示全部可归属。

    Raises:
        UpdateError: 条目缺字段、资源键重复或资源段未识别。

    复杂度:
        时间 O(条目数 × 键长度),空间 O(条目数)。
    """
    classifier = classify or classify_keys.classify
    allowed_unknown = set(tolerated)
    seen: set[str] = set()
    unknown_sections: list[str] = []
    unknown_characters: list[str] = []
    for item in items:
        asset = item.get("asset")
        if not isinstance(asset, str) or not asset:
            raise UpdateError(f"更新条目缺少 asset: {item!r}")
        if asset in seen:
            raise UpdateError(f"更新计划存在重复资源键: {asset}")
        seen.add(asset)
        identifier = item.get("id")
        spec = item.get("spec")
        if not isinstance(identifier, str) or not identifier:
            raise UpdateError(f"更新条目缺少 id: {asset}")
        if not isinstance(spec, str) or not spec:
            raise UpdateError(f"更新条目缺少 spec: {asset}")
        classification = classifier(asset)
        if classification is None:
            if asset not in allowed_unknown and not classify_keys.is_character_thumb_key(asset):
                unknown_sections.append(asset)
            continue
        if spec in CARD_SPECS and parse_text.card_character(identifier) is None:
            if identifier[:4] not in parse_text.UNASSIGNED_CARD_PREFIXES:
                unknown_characters.append(f"卡片 {identifier}(前缀 {identifier[:4]})")
        elif spec in PHOTO_SPECS and parse_text.card_character(identifier[:9]) is None:
            if identifier[:4] not in parse_text.UNASSIGNED_CARD_PREFIXES:
                unknown_characters.append(f"スチル {identifier}(卡片 {identifier[:9]})")
        elif spec in VOICE_SPECS and parse_text.voice_character(identifier) is None:
            unknown_characters.append(f"语音 {identifier}(前缀 {identifier[:4]})")
    if unknown_sections:
        detail = ", ".join(unknown_sections[:10])
        raise UpdateError(f"未识别的资源段,拒绝发布: {detail}")
    return unknown_characters


def validate_text_characters(
    text: str,
    *,
    names: Mapping[str, str] | None = None,
) -> list[str]:
    """检查 ``h_episode.csv`` 里无法解析显示名的角色键。

    场景角色来自 CSV 的 ``COSTUME`` 标签,不在资源键里。代码内置映射落后于
    官方新增角色时,``fixed_talk.csv`` 已经给出显示名;``names`` 就是从那份
    文件推导出的映射。两边都没有的名字不再阻断更新,返回给调用方记录并让
    页面按原始键显示,避免一次新角色上线拖死整个资源库。

    Args:
        text: ``h_episode.csv`` 文本(UTF-8,可带 BOM)。
        names: 从 ``fixed_talk.csv`` 推导的 ``角色键 -> 显示名``;可省略。

    Returns:
        list[str]: 没有显示名的角色键;空列表表示全部可解析。

    复杂度:
        时间 O(CSV 字节数),空间 O(有效行数)。
    """
    dynamic = names or {}
    metadata = parse_text.parse_h_episode(text)
    return sorted({
        str(meta["character"])
        for meta in metadata.values()
        if meta.get("character")
        and meta["character"] not in parse_text.CHARACTER_NAMES
        and meta["character"] not in dynamic
    })


@dataclass(frozen=True)
class Decision:
    """一个计划条目的更新决定。

    Attributes:
        item: ``plan_items`` 产出的条目。
        action: ``reuse`` 或 ``download``。
        reason: ``unchanged`` / ``new`` / ``changed`` / ``missing``。
        previous: 可复用的旧记录;新增条目为 ``None``。
    """

    item: Mapping[str, Any]
    action: str
    reason: str
    previous: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class UpdatePlan:
    """一次更新对比的完整结果。

    Attributes:
        reuse: 直接复用旧文件的条目。
        download: 需要重新取回的条目。
        removed: 新 catalog 不再包含的旧资源键。
    """

    reuse: tuple[Decision, ...]
    download: tuple[Decision, ...]
    removed: tuple[str, ...]

    @property
    def stats(self) -> dict[str, int]:
        """返回按动作与原因拆分的计数,供命令行与报告使用。"""
        reasons = Counter(decision.reason for decision in self.download)
        return {
            "total": len(self.reuse) + len(self.download),
            "reuse": len(self.reuse),
            "download": len(self.download),
            "new": reasons.get("new", 0),
            "changed": reasons.get("changed", 0),
            "missing": reasons.get("missing", 0),
            "forced": reasons.get("forced", 0),
            "removed": len(self.removed),
        }


def plan_update(
    items: Iterable[Mapping[str, Any]],
    previous: Iterable[Mapping[str, Any]],
    *,
    available: Callable[[Mapping[str, Any]], bool] | None = None,
    published: Iterable[str] | None = None,
) -> UpdatePlan:
    """对比新旧条目,分成复用与下载两组,并列出移除项。

    Args:
        items: 新 catalog 展开的计划条目。
        previous: 旧取回记录或由旧索引合成的记录;每条至少含 ``asset`` 与
            ``bundle``。
        available: 判断旧记录对应文件能否复用;缺省视为都可复用。
        published: 旧代际索引里的资源键;给出时用它计算移除项,避免把旧缓存里
            从未入库的残留算成「已移除」。缺省用 ``previous`` 的键。

    Returns:
        UpdatePlan: 复用、下载与移除结果。

    Raises:
        UpdateError: 计划条目未通过 :func:`validate_items`。

    复杂度:
        时间 O(条目数),空间 O(条目数)。
    """
    planned = list(items)
    previous_by_asset: dict[str, Mapping[str, Any]] = {}
    for record in previous:
        asset = record.get("asset")
        if isinstance(asset, str) and asset:
            previous_by_asset[asset] = record
    validate_items(planned, tolerated=previous_by_asset)

    reuse: list[Decision] = []
    download: list[Decision] = []
    for item in planned:
        old = previous_by_asset.get(str(item["asset"]))
        if old is None:
            download.append(Decision(item, "download", "new"))
            continue
        if old.get("bundle") != item.get("bundle"):
            download.append(Decision(item, "download", "changed", old))
            continue
        if available is not None and not available(old):
            download.append(Decision(item, "download", "missing", old))
            continue
        reuse.append(Decision(item, "reuse", "unchanged", old))

    removed_pool = set(published) if published is not None else set(previous_by_asset)
    removed = tuple(sorted(removed_pool - {str(item["asset"]) for item in planned}))
    return UpdatePlan(tuple(reuse), tuple(download), removed)
