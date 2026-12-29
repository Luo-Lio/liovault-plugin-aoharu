/**
 * アオハル场景档案页的入口脚本。
 *
 * 数据只来自 `/config.json`、`/lib/manifest.json`、激活代际索引与
 * `/lib/derived/aoharu/<代际>/catalog.json`;页面不访问远端,不猜测缺失片段,
 * 也不把缺文件的语音做成可点按钮。
 *
 * 播放口径:一个场景按片段序号连播,常见三段,新场景可能更多;缺段在胶带上直接标出,
 * 不跳段冒充完整。场景播完后按播放模式决定下一步:单场景停住、连播走档案顺序、
 * 循环在最后一个场景之后回到第一个可播放场景。
 *
 * 卡片索引与剧照:派生目录的 `cards` / `photos` 都是 schema 1 的加法字段,旧目录
 * 没有时整块隐藏。两块网格只用缩略图(没有时退回原图),共用一个大图查看器;查看器
 * 只在自己的列表里前后走,卡片与剧照的筛选和位置互不影响。
 *
 * 预加载:开关落在 `localStorage` 的 `cg-preload`,默认开启。当前场景播放期间用
 * 同源 `fetch` 读完下一场景的首段与封面,交给浏览器缓存;省流量或慢速网络下跳过。
 * 页面不另建 blob 缓存(本页 CSP 的 `media-src` 只放行 `'self'`),失败只写控制台。
 *
 * @module viewer/app/games/aoharu/page
 */

import { createBatchDownload } from '../../core/batch-download.js'
import { fetchJson, loadConfig } from '../../core/config.js'
import { listTasks, startTask } from '../../core/downloads.js'
import { mountGameUpdateDock } from '../../core/game-update-dock.js'
import { loadGeneration, parseManifest } from '../../core/library.js'
import { mediaElementEntry, registerPausable } from '../../core/media-session.js'
import { showLaunchNoticeOnce } from '../../core/notice.js'
import { createResourceImport, readSessionLocal } from '../../core/resource-import.js'
import {
  GAME,
  archiveLabel,
  cardFullUrl,
  cardThumbUrl,
  findAoharuGeneration,
  gameAssetBase,
  groupCards,
  groupPhotos,
  groupScenes,
  loadAoharuCatalog,
  missingLabel,
  nextPlayableScene,
  photoFullUrl,
  photoThumbUrl,
  sceneSegmentUrls,
  sceneThumbUrl,
  situationText,
  voiceButton,
} from './aoharu-catalog.js'

/** 常见场景的片段数;实际格数以场景自身片段与缺段的最大序号为准。 */
const SEGMENT_COUNT = 3
const numberFormat = new Intl.NumberFormat('zh-CN')

/**
 * 场景在胶带与卡片上需要展示的片段格数。
 * @param {object} scene - 已校验场景。
 * @returns {number} 至少 SEGMENT_COUNT,并覆盖已下载或标缺的最大片段序号。
 */
function segmentSlotCount(scene) {
  let total = SEGMENT_COUNT
  for (const segment of scene.segments ?? []) total = Math.max(total, segment.n)
  for (const n of scene.missing_segments ?? []) total = Math.max(total, n)
  return total
}

/** 图集条数超过这个值才默认收起;少于此值时整块铺开,不留一个没用的按钮。 */
const FOLD_THRESHOLD = 36
/** 预加载设置的存储键。 */
export const PRELOAD_KEY = 'cg-preload'
/** 播放模式设置的存储键。 */
export const PLAY_MODE_KEY = 'cg-aoharu-play'
/** 播放模式:单场景停下、连播到末尾、循环回到开头。 */
export const PLAY_MODES = Object.freeze(['single', 'chain', 'loop'])
/** 播放模式的悬停说明,与下拉框里的三种文案一一对应。 */
const PLAY_MODE_HINTS = Object.freeze({
  single: '播完当前场景就停',
  chain: '当前场景播完后自动播放下一个场景',
  loop: '播到最后一个场景后回到第一个可播放场景',
})

/** @param {string} selector - CSS 选择器。 @returns {HTMLElement} 页面元素。 */
function $(selector) {
  const node = document.querySelector(selector)
  if (!node) throw new Error('页面缺少元素: ' + selector)
  return node
}

/** 页面元素引用;只有浏览器入口会填充,Node 测试导入模块时保持为空。 */
const dom = {}

/** @returns {void} 取页面元素引用。 */
function initDom() {
  dom.note = $('#ahNote')
  dom.totals = {
    characters: $('#ahTotalCharacters'),
    scenes: $('#ahTotalScenes'),
    segments: $('#ahTotalSegments'),
    cards: $('#ahTotalCards'),
    photos: $('#ahTotalPhotos'),
  }
  dom.rail = $('#ahRailList')
  dom.stage = $('#ahStage')
  dom.stageToggle = $('#ahStageToggle')
  dom.playMode = $('#ahPlayMode')
  dom.empty = $('#ahStageEmpty')
  dom.view = $('#ahStageView')
  dom.video = $('#ahVideo')
  dom.frameMark = $('#ahFrameMark')
  dom.strip = $('#ahStrip')
  dom.sceneId = $('#ahSceneId')
  dom.sceneTitle = $('#ahSceneTitle')
  dom.situation = $('#ahSituation')
  dom.logline = $('#ahLogline')
  dom.voices = $('#ahVoices')
  dom.facts = $('#ahFacts')
  dom.more = $('#ahMore')
  dom.act = $('#ahAct')
  dom.finish = $('#ahFinish')
  dom.groupName = $('#ahGroupName')
  dom.groupMeta = $('#ahGroupMeta')
  dom.deleteCharacter = $('#ahDeleteCharacter')
  dom.sceneList = $('#ahSceneList')
  dom.deleteDialog = $('#ahDeleteDialog')
  dom.deleteTitle = $('#ahDeleteTitle')
  dom.deleteCopy = $('#ahDeleteCopy')
  dom.deleteError = $('#ahDeleteError')
  dom.deleteCancel = $('#ahDeleteCancel')
  dom.deleteSubmit = $('#ahDeleteSubmit')
  dom.voice = $('#ahVoice')
  dom.preload = $('#ahPreload')
  dom.cards = $('#ahCards')
  dom.cardMeta = $('#ahCardMeta')
  dom.cardFilter = $('#ahCardFilter')
  dom.cardList = $('#ahCardList')
  dom.cardFold = $('#ahCardFold')
  dom.cardMore = $('#ahCardMore')
  dom.photos = $('#ahPhotos')
  dom.photoMeta = $('#ahPhotoMeta')
  dom.photoFilter = $('#ahPhotoFilter')
  dom.photoList = $('#ahPhotoList')
  dom.photoFold = $('#ahPhotoFold')
  dom.photoMore = $('#ahPhotoMore')
  dom.cardDialog = $('#ahCardDialog')
  dom.cardImage = $('#ahCardImage')
  dom.cardCaption = $('#ahCardCaption')
  dom.cardPrev = $('#ahCardPrev')
  dom.cardNext = $('#ahCardNext')
  dom.cardClose = $('#ahCardClose')
}

const state = {
  isLocal: false,
  libraryRoot: '',
  generation: '',
  assetBase: '',
  catalog: null,
  groups: [],
  groupIndex: 0,
  scene: null,
  segments: [],
  segmentIndex: 0,
  cardById: new Map(),
  voiceId: null,
  // 卡片区自己的筛选与查看位置,与场景选择无关。
  cardFilter: null,
  viewCards: [],
  cardCursor: 0,
  // 剧照区自己的筛选与查看位置,与卡片区互不影响。
  photoFilter: null,
  viewPhotos: [],
  photoCursor: 0,
  // 图集折叠:用户手动点过才记住选择,否则按条数默认收起。
  cardFoldTouched: false,
  photoFoldTouched: false,
  // 大图查看器当前在哪条列表上前后走:'card' 或 'photo'。
  viewerKind: null,
  // 默认开启;浏览器入口在 init 里按 localStorage 覆盖。
  preload: true,
  // 默认连播;浏览器入口在 init 里按 localStorage 覆盖。
  playMode: 'chain',
  stageManuallyCollapsed: false,
  deleteConfirm: { target: null, trigger: null, busy: false },
  deleteTaskIds: new Set(),
  deleteTaskPollTimer: null,
  deleteTaskPollBusy: false,
  // 资源更新坞与批量下载弹窗;前者在 init 里挂载,后者等目录就绪后创建。
  updateDock: null,
  batch: null,
  // 资源包导入弹窗;不要求本机已有代际,首次打开时创建。
  importDialog: null,
  // `?import=1` 在脚本启动时记下:导入不依赖目录,没有代际也能打开。
  importQueryPending: false,
}

/* ---------------- 预加载 ---------------- */

/** 已经完成预取的地址。预取只负责把响应读进浏览器缓存,同一地址不重复请求。 */
const prefetched = new Set()
/** 同址请求只发一次;失败后会移除,下一段播放时允许重试。 */
const mediaPending = new Map()
/** 当前预取任务:目标场景 id 与取消句柄。切换目标或关闭开关时取消旧请求。 */
let preloadTask = null

/** @returns {Storage|null} 可用的本地存储;禁用或不是浏览器时为 null。 */
function defaultStorage() {
  try {
    return globalThis.localStorage ?? null
  } catch {
    return null
  }
}

/**
 * 读取预加载设置。缺省开启;只把字符串 `"off"` 当作关闭,其余(含非法值与异常)都按开启。
 * @param {Storage|null} [storage] - 可注入的存储,测试用。
 * @returns {boolean} 是否在播放当前场景期间预取下一场景。
 */
export function readPreloadEnabled(storage) {
  try {
    const target = storage === undefined ? defaultStorage() : storage
    return target?.getItem?.(PRELOAD_KEY) !== 'off'
  } catch {
    return true
  }
}

/**
 * 写入预加载设置。
 * @param {boolean} enabled - 是否开启。
 * @param {Storage|null} [storage] - 可注入的存储,测试用。
 * @returns {boolean} 写入成功为 true;存储不可用或写入异常为 false。
 */
export function writePreloadEnabled(enabled, storage) {
  try {
    const target = storage === undefined ? defaultStorage() : storage
    if (typeof target?.setItem !== 'function') return false
    target.setItem(PRELOAD_KEY, enabled ? 'on' : 'off')
    return true
  } catch {
    return false
  }
}

/* ---------------- 播放模式 ---------------- */

/**
 * 读取播放模式。缺省或非法值一律按连播。
 * @param {Storage|null} [storage] - 可注入的存储,测试用。
 * @returns {'single'|'chain'|'loop'} 播放模式。
 */
export function readPlayMode(storage) {
  try {
    const target = storage === undefined ? defaultStorage() : storage
    const value = target?.getItem?.(PLAY_MODE_KEY)
    return PLAY_MODES.includes(value) ? value : 'chain'
  } catch {
    return 'chain'
  }
}

/**
 * 写入播放模式;只接受三种合法模式。
 * @param {string} mode - 播放模式。
 * @param {Storage|null} [storage] - 可注入的存储,测试用。
 * @returns {boolean} 写入成功为 true;模式非法、存储不可用或写入异常为 false。
 */
export function writePlayMode(mode, storage) {
  try {
    if (!PLAY_MODES.includes(mode)) return false
    const target = storage === undefined ? defaultStorage() : storage
    if (typeof target?.setItem !== 'function') return false
    target.setItem(PLAY_MODE_KEY, mode)
    return true
  } catch {
    return false
  }
}

/**
 * 按播放模式给出下一个要自动播放的场景。
 *
 * `chain` 沿用 `nextPlayableScene`(到末尾停下);`loop` 在没有下一个场景时回到
 * 第一个有片段的场景;`single` 永远返回 null。未知场景或未知模式都不猜。
 *
 * @param {object} catalog - 已校验目录。
 * @param {string} sceneId - 当前场景 id。
 * @param {string} mode - 播放模式。
 * @returns {string|null} 下一个场景 id。
 */
export function nextSceneId(catalog, sceneId, mode) {
  const normalized = PLAY_MODES.includes(mode) ? mode : 'chain'
  if (normalized === 'single') return null
  const next = nextPlayableScene(catalog, sceneId)
  if (next) return next.id
  if (normalized !== 'loop') return null
  const scenes = groupScenes(catalog).flatMap((group) => group.scenes)
  if (!scenes.some((scene) => scene.id === sceneId)) return null
  const first = scenes.find((scene) => Array.isArray(scene.segments) && scene.segments.length)
  return first ? first.id : null
}

/** @param {string} url - 失败地址。 @param {unknown} error - 失败原因。 @returns {void} 只写控制台,不打扰播放。 */
function warnMedia(url, error) {
  console.warn('Aoharu 预取失败:' + url, error)
}

/**
 * 读完响应正文;预取只关心字节进入浏览器缓存,不保留内容本身。
 * @param {Response} response - 成功的媒体响应。
 * @returns {Promise<void>}
 */
async function drainResponse(response) {
  if (response.body && typeof response.body.getReader === 'function') {
    const reader = response.body.getReader()
    while (!(await reader.read()).done) {
      // 分块丢弃,避免整段视频同时留在内存里。
    }
    return
  }
  if (typeof response.arrayBuffer === 'function') {
    await response.arrayBuffer()
    return
  }
  if (typeof response.blob === 'function') {
    await response.blob()
    return
  }
  throw new Error('响应正文不可读')
}

/**
 * 列出预取目标:下一个场景的首个视频片段与缩略图。
 * @param {string} assetBase - 游戏素材根。
 * @param {object|null} scene - 已校验场景。
 * @returns {string[]} 同源地址;没有场景时为空数组。
 */
export function prefetchUrls(assetBase, scene) {
  if (!scene) return []
  const firstSegment = sceneSegmentUrls(assetBase, scene)[0]
  const urls = firstSegment ? [firstSegment.url] : []
  const thumb = sceneThumbUrl(assetBase, scene)
  if (thumb) urls.push(thumb)
  return urls
}

/**
 * 判断网络条件是否应跳过预取。
 * @param {{saveData?: boolean, effectiveType?: string}|null|undefined} connection - Network Information API 状态。
 * @returns {boolean} 省流量或慢速网络时为 true。
 */
export function shouldSkipPreload(connection) {
  return connection?.saveData === true
    || ['slow-2g', '2g', '3g'].includes(connection?.effectiveType)
}

/**
 * 预取单个地址;失败只告警并返回失败结果,不向调用方抛出。
 * 主动取消(关闭开关)不算失败,不写告警。
 * @param {string} url - 同源地址。
 * @param {{fetchImpl: typeof fetch, done: Set<string>, signal: AbortSignal|undefined, onWarn: (url: string, error: unknown) => void}} options - 依赖。
 * @returns {Promise<{url: string, ok: boolean, cached?: boolean, aborted?: boolean, error?: unknown}>} 结果。
 */
async function prefetchUrl(url, { fetchImpl, done, signal, onWarn }) {
  if (done.has(url)) return { url, ok: true, cached: true }
  const pending = mediaPending.get(url)
  if (pending) return pending
  const task = (async () => {
    try {
      if (typeof fetchImpl !== 'function') throw new Error('当前环境没有 fetch')
      const response = await fetchImpl(url, { cache: 'force-cache', signal })
      const status = Number.isInteger(response?.status) ? response.status : 0
      if (!response || status < 200 || status >= 300) throw new Error('HTTP ' + status)
      await drainResponse(response)
      done.add(url)
      return { url, ok: true }
    } catch (error) {
      if (error?.name === 'AbortError') return { url, ok: false, aborted: true }
      if (typeof onWarn === 'function') onWarn(url, error)
      return { url, ok: false, error }
    } finally {
      mediaPending.delete(url)
    }
  })()
  mediaPending.set(url, task)
  return task
}

/**
 * 预取一组地址。全部尝试完成才返回;单个失败不影响其余地址。
 * @param {string[]} urls - 同源地址。
 * @param {{fetchImpl?: typeof fetch, done?: Set<string>, signal?: AbortSignal, onWarn?: (url: string, error: unknown) => void}} [options] - 可注入依赖。
 * @returns {Promise<Array<{url: string, ok: boolean, cached?: boolean, aborted?: boolean, error?: unknown}>>} 每个地址的结果。
 */
export async function prefetchMedia(urls, options = {}) {
  const {
    fetchImpl = globalThis.fetch,
    done = prefetched,
    signal,
    onWarn = warnMedia,
  } = options
  const unique = [...new Set((Array.isArray(urls) ? urls : []).filter((url) => typeof url === 'string' && url))]
  return Promise.all(unique.map((url) => prefetchUrl(url, { fetchImpl, done, signal, onWarn })))
}

/**
 * 预取一个场景的首段与缩略图;关闭、网络受限或没有场景时不发请求。
 * @param {{scene?: object|null, assetBase?: string, enabled?: boolean, connection?: object|null, fetchImpl?: typeof fetch, done?: Set<string>, signal?: AbortSignal, onWarn?: (url: string, error: unknown) => void}} [options] - 目标与依赖。
 * @returns {Promise<Array<object>>} 每项结果;关闭时为空数组。
 */
export async function prefetchSceneMedia({
  scene,
  assetBase,
  enabled = true,
  connection = globalThis.navigator?.connection,
  ...options
} = {}) {
  if (!enabled || !scene || shouldSkipPreload(connection)) return []
  let urls
  try {
    urls = prefetchUrls(assetBase, scene)
  } catch (error) {
    const onWarn = options.onWarn ?? warnMedia
    onWarn('(地址生成失败)', error)
    return []
  }
  return prefetchMedia(urls, options)
}

/* ---------------- 通用小工具 ---------------- */

/**
 * 设置顶部提示条;空消息隐藏。
 * @param {string} message - 提示文本。
 * @param {'info'|'error'} [tone='info'] - 语气。
 * @returns {void}
 */
function setNote(message, tone = 'info') {
  if (!message) {
    dom.note.hidden = true
    dom.note.textContent = ''
    dom.note.removeAttribute('data-tone')
    return
  }
  dom.note.hidden = false
  dom.note.textContent = message
  dom.note.dataset.tone = tone
}

/**
 * 显示舞台占位文案并隐藏播放器。
 * @param {string} message - 占位文案。
 * @param {'info'|'error'} [tone='info'] - 语气。
 * @returns {void}
 */
function showEmpty(message, tone = 'info') {
  dom.empty.hidden = false
  dom.empty.textContent = message
  if (tone === 'error') dom.empty.dataset.tone = 'error'
  else dom.empty.removeAttribute('data-tone')
  dom.view.hidden = true
}

/** @returns {void} 收起占位文案,露出播放器。 */
function showStage() {
  dom.empty.hidden = true
  dom.view.hidden = false
}

/**
 * 写入可复制的定位哈希。
 * @param {object|null} scene - 当前场景。
 * @returns {void}
 */
function writeHash(scene) {
  const hash = scene
    ? '#/scene/' + encodeURIComponent(scene.character) + '/' + encodeURIComponent(scene.id)
    : '#/'
  if (window.location.hash === hash) return
  window.history.replaceState(null, '', hash)
}

/**
 * 解析定位哈希。
 * @returns {{character: string|null, scene: string|null}} 目标场景坐标。
 */
function parseHash() {
  const raw = String(window.location.hash || '')
  const match = /^#\/scene\/([^/]+)\/([^/]+)$/u.exec(raw)
  if (!match) return { character: null, scene: null }
  try {
    return { character: decodeURIComponent(match[1]), scene: decodeURIComponent(match[2]) }
  } catch {
    return { character: null, scene: null }
  }
}

/** @returns {void} 按播放器形态同步切换按钮的可读状态。 */
function syncStageToggle() {
  const expanded = dom.stage.dataset.mode !== 'mini'
  const label = expanded ? '收起播放器' : '展开播放器'
  dom.stageToggle.textContent = label
  dom.stageToggle.setAttribute('aria-label', label)
  dom.stageToggle.setAttribute('aria-expanded', String(expanded))
}

/**
 * 切换完整舞台与 mini 窗口。只有用户手动操作会锁定自动收起；手动展开时回到播放器。
 * @param {'full'|'mini'} mode - 目标形态。
 * @param {{manual?: boolean, scroll?: boolean}} [options] - 用户操作与滚动选项。
 * @returns {void}
 */
function setStageMode(mode, { manual = false, scroll = false } = {}) {
  const nextMode = mode === 'mini' ? 'mini' : 'full'
  dom.stage.dataset.mode = nextMode
  document.body.dataset.stageMode = nextMode
  if (manual) state.stageManuallyCollapsed = nextMode === 'mini'
  syncStageToggle()
  if (scroll && nextMode === 'full') {
    const reducedMotion = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true
    dom.stage.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'start' })
  }
}

/** @returns {boolean} 完整播放器是否与当前视口相交。 */
function stageIsInViewport() {
  const rect = dom.stage.getBoundingClientRect()
  const viewport = globalThis.visualViewport
  const viewportTop = viewport?.offsetTop ?? 0
  const viewportBottom = viewportTop + (viewport?.height
    || globalThis.innerHeight
    || document.documentElement.clientHeight)
  return rect.bottom > viewportTop && rect.top < viewportBottom
}

/** 在改写播放器 DOM 前记下是否要自动缩为 mini。 */
function shouldAutoMinimizeStage() {
  return !state.stageManuallyCollapsed
    && dom.stage.dataset.mode === 'full'
    && !stageIsInViewport()
}

/* ---------------- 预加载开关 ---------------- */

/** @returns {void} 按当前状态同步按钮文案、按下态与可读标签。 */
function syncPreloadButton() {
  const on = state.preload
  dom.preload.setAttribute('aria-pressed', String(on))
  dom.preload.setAttribute('aria-label', on ? '关闭预加载' : '开启预加载')
  dom.preload.textContent = on ? '预加载:开' : '预加载:关'
  dom.preload.title = on ? '播放当前场景时预取下一场景' : '不预取下一场景'
}

/**
 * 在当前场景播放期间预取「按当前播放模式接下来要播的场景」;关闭、暂停、网络受限、
 * 没有目录、单场景模式或已到末尾时什么都不做。预取失败只在控制台留日志,
 * 不改提示条,也不重设当前视频源。
 * @returns {void}
 */
function schedulePreload() {
  if (!state.preload || dom.video.paused || shouldSkipPreload(globalThis.navigator?.connection)
    || !state.catalog || !state.scene || !state.assetBase) return
  let targetId = null
  try {
    targetId = nextSceneId(state.catalog, state.scene.id, state.playMode)
  } catch (error) {
    warnMedia('(目标计算失败)', error)
    return
  }
  if (!targetId) return
  const target = state.catalog.scenes.find((scene) => scene.id === targetId)
  if (!target) return
  if (preloadTask?.id === target.id) return
  preloadTask?.controller?.abort()
  const controller = typeof AbortController === 'function' ? new AbortController() : null
  const task = { id: target.id, controller }
  preloadTask = task
  void prefetchSceneMedia({
    scene: target,
    assetBase: state.assetBase,
    enabled: state.preload,
    signal: controller?.signal,
  }).catch((error) => {
    warnMedia('(预取失败)', error)
  }).finally(() => {
    if (preloadTask === task) preloadTask = null
  })
}

/** @returns {void} 切换开关:写存储、同步按钮;开启时只在播放期间排程,关闭时取消在途请求。 */
function togglePreload() {
  state.preload = !state.preload
  writePreloadEnabled(state.preload)
  syncPreloadButton()
  if (state.preload) {
    schedulePreload()
    return
  }
  preloadTask?.controller?.abort()
  preloadTask = null
}

/* ---------------- 播放模式 ---------------- */

/** @returns {void} 按下拉框当前模式同步选中值与悬停说明。 */
function syncPlayMode() {
  const hint = PLAY_MODE_HINTS[state.playMode] ?? PLAY_MODE_HINTS.chain
  dom.playMode.value = state.playMode
  dom.playMode.title = hint
}

/** @returns {void} 切换播放模式:只写存储与下拉框,当前场景与播放进度都不动。 */
function changePlayMode() {
  const raw = dom.playMode.value
  state.playMode = PLAY_MODES.includes(raw) ? raw : 'chain'
  writePlayMode(state.playMode)
  syncPlayMode()
  // 预取目标跟着新模式走;单场景模式在 schedulePreload 里自然不发请求。
  schedulePreload()
}

/* ---------------- 渲染 ---------------- */

/**
 * 同步图集折叠:条数够多才折叠并露出按钮,否则整块铺开。
 *
 * 用户手动点过之后记住选择,换筛选也不再弹回;没点过就按条数默认收起,
 * 免得三百多张剧照把首屏主任务挤到十几屏以下。
 *
 * @param {HTMLElement} fold - 折叠容器。
 * @param {HTMLButtonElement} more - 展开/收起按钮。
 * @param {number} count - 当前列表条数。
 * @param {boolean} touched - 用户是否手动操作过。
 * @returns {void}
 */
function syncFold(fold, more, count, touched) {
  const foldable = count > FOLD_THRESHOLD
  more.hidden = !foldable
  if (!foldable) {
    fold.dataset.open = 'true'
    more.setAttribute('aria-expanded', 'true')
    return
  }
  if (!touched) fold.dataset.open = 'false'
  const open = fold.dataset.open === 'true'
  more.setAttribute('aria-expanded', String(open))
  more.textContent = open ? '收起图集' : '展开全部 ' + numberFormat.format(count) + ' 张'
}

/** @returns {void} 按当前筛选结果同步卡片图集的折叠状态。 */
function syncCardFold() {
  syncFold(dom.cardFold, dom.cardMore, state.viewCards.length, state.cardFoldTouched)
}

/** @returns {void} 按当前筛选结果同步剧照图集的折叠状态。 */
function syncPhotoFold() {
  syncFold(dom.photoFold, dom.photoMore, state.viewPhotos.length, state.photoFoldTouched)
}

/** @returns {void} 头部统计。 */
function fillTotals() {
  const totals = state.catalog.totals
  dom.totals.characters.textContent = numberFormat.format(totals.characters)
  dom.totals.scenes.textContent = numberFormat.format(totals.scenes)
  dom.totals.segments.textContent = numberFormat.format(totals.segments)
  dom.totals.cards.textContent = numberFormat.format(totals.cards ?? 0)
  dom.totals.photos.textContent = numberFormat.format(totals.photos ?? 0)
}

/** @returns {void} 角色导航。 */
function renderRail() {
  dom.rail.textContent = ''
  state.groups.forEach((group, index) => {
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'aoharu-rail-item'
    button.dataset.character = group.character.key
    button.setAttribute('aria-pressed', String(index === state.groupIndex))

    const name = document.createElement('span')
    name.className = 'aoharu-rail-name'
    name.textContent = group.character.name

    const count = document.createElement('span')
    count.className = 'aoharu-rail-count'
    count.textContent = group.scenes.length + ' 段'

    button.append(name, count)
    button.addEventListener('click', () => {
      selectGroup(index)
      const firstScene = group.scenes.find(Boolean)
      if (firstScene) selectScene(firstScene.id, { autoplay: false })
    })
    dom.rail.append(button)
  })
}

/** @returns {void} 当前角色的场景联系表。 */
function renderArchive() {
  const group = state.groups[state.groupIndex]
  if (!group) return
  dom.groupName.textContent = group.character.name
  dom.groupMeta.textContent = group.scenes.length + ' 段 · 按片段序号播放 · 档案顺序(非解锁顺序)'

  dom.sceneList.textContent = ''
  state.cardById = new Map()
  for (const scene of group.scenes) {
    const item = document.createElement('li')
    item.className = 'aoharu-scene'
    item.append(createCard(scene))
    dom.sceneList.append(item)
  }
  syncDeleteAvailability()
  markSelected()
}

/**
 * 生成一张场景卡。
 * @param {object} scene - 已校验场景。
 * @returns {HTMLDivElement} 场景卡片与独立删除入口组成的行。
 */
function createCard(scene) {
  const row = document.createElement('div')
  row.className = 'aoharu-scene-row'
  const button = document.createElement('button')
  button.type = 'button'
  button.className = 'aoharu-card'
  button.dataset.scene = scene.id
  button.setAttribute('aria-pressed', 'false')
  button.setAttribute('aria-label', scene.title + ', ' + archiveLabel(scene))

  const thumb = document.createElement('span')
  thumb.className = 'aoharu-card-thumb'
  thumb.setAttribute('data-r18-cover', '')
  const thumbUrl = sceneThumbUrl(state.assetBase, scene)
  if (thumbUrl) {
    const image = document.createElement('img')
    image.src = thumbUrl
    image.alt = ''
    image.loading = 'lazy'
    image.decoding = 'async'
    thumb.append(image)
  } else {
    thumb.dataset.empty = 'true'
  }
  const index = document.createElement('span')
  index.className = 'aoharu-card-index'
  index.textContent = archiveLabel(scene)
  thumb.append(index)

  const body = document.createElement('span')
  body.className = 'aoharu-card-body'

  const title = document.createElement('span')
  title.className = 'aoharu-card-title'
  title.lang = 'ja'
  title.textContent = scene.title

  const situation = document.createElement('span')
  situation.className = 'aoharu-card-situation'
  situation.lang = 'ja'
  situation.textContent = situationText(scene)
  if (!scene.situation) situation.dataset.empty = 'true'

  const marks = document.createElement('span')
  marks.className = 'aoharu-card-marks'
  marks.setAttribute('aria-hidden', 'true')
  const present = new Set(scene.segments.map((segment) => segment.n))
  const slotCount = segmentSlotCount(scene)
  for (let n = 1; n <= slotCount; n += 1) {
    const mark = document.createElement('span')
    mark.className = 'aoharu-card-mark'
    mark.dataset.present = String(present.has(n))
    marks.append(mark)
  }
  const missing = missingLabel(scene)
  if (missing) {
    const warn = document.createElement('span')
    warn.className = 'aoharu-card-warn'
    warn.textContent = missing
    marks.append(warn)
  }

  body.append(title, situation, marks)
  button.append(thumb, body)
  button.addEventListener('click', () => {
    selectScene(scene.id, { autoplay: true })
  })
  state.cardById.set(scene.id, button)

  const remove = document.createElement('button')
  remove.type = 'button'
  remove.className = 'aoharu-scene-delete'
  remove.dataset.aoharuDeleteScene = 'true'
  remove.dataset.sceneId = scene.id
  remove.dataset.sceneTitle = scene.title
  remove.hidden = !state.isLocal
  remove.title = '删除该场景资源'
  remove.setAttribute('aria-label', '删除「' + scene.title + '」的场景资源')
  remove.setAttribute('aria-haspopup', 'dialog')
  remove.setAttribute('aria-controls', 'ahDeleteDialog')
  remove.setAttribute('aria-expanded', 'false')
  remove.append(deleteIcon())
  row.dataset.hasDelete = String(!remove.hidden)
  row.append(button, remove)
  return row
}

/** @returns {SVGElement} 删除入口使用的装饰图标。 */
function deleteIcon() {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('viewBox', '0 0 20 20')
  svg.setAttribute('fill', 'none')
  svg.setAttribute('stroke', 'currentColor')
  svg.setAttribute('stroke-width', '1.5')
  svg.setAttribute('stroke-linecap', 'round')
  svg.setAttribute('stroke-linejoin', 'round')
  svg.setAttribute('aria-hidden', 'true')
  const bin = document.createElementNS('http://www.w3.org/2000/svg', 'path')
  bin.setAttribute('d', 'M4.5 6h11M8 6V4.2h4V6m2.8 0-.7 10H5.9L5.2 6m3 3v4m3.6-4v4')
  svg.append(bin)
  return svg
}

/** @returns {void} 按本机会话状态同步资源删除入口。 */
function syncDeleteAvailability() {
  if (dom.deleteCharacter) {
    dom.deleteCharacter.hidden = !state.isLocal || (state.catalog?.characters.length ?? 0) <= 1
  }
  for (const button of dom.sceneList.querySelectorAll('[data-aoharu-delete-scene]')) {
    button.hidden = !state.isLocal || !button.dataset.sceneId
    const row = button.closest('.aoharu-scene-row')
    if (row) row.dataset.hasDelete = String(!button.hidden)
  }
}

/** @param {object} target - 待删除角色或场景。 @param {HTMLElement} trigger - 触发按钮。 @returns {void} */
function openDeleteConfirm(target, trigger) {
  if (!state.isLocal || state.deleteConfirm.busy || !target || !trigger) return
  const isCharacter = target.kind === 'character'
  const key = String(target.key ?? '')
  if (isCharacter && !state.catalog.characters.some((character) => character.key === key)) return
  if (!isCharacter && (target.kind !== 'scene' || !state.catalog.scenes.some((scene) => scene.id === key))) return

  const scene = isCharacter ? null : state.catalog.scenes.find((item) => item.id === key)
  const character = isCharacter ? state.catalog.characters.find((item) => item.key === key) : null
  const name = String(target.name || (isCharacter ? character?.name : scene?.title) || key)
  state.deleteConfirm.target = { kind: isCharacter ? 'character' : 'scene', key, name }
  state.deleteConfirm.trigger = trigger
  dom.deleteTitle.textContent = isCharacter ? '删除角色资源' : '删除场景资源'
  dom.deleteCopy.textContent = isCharacter
    ? `将删除「${name}」的全部场景片段、封面与图标、卡片和剧照，以及仅由该角色使用的语音。共享语音、文本条目、其他角色与其他内容不在删除范围。此操作不可撤销，但可以重新下载。`
    : `将删除「${name}」的场景片段、封面、图标与独占语音。共享语音、文本条目及其他内容不在删除范围。此操作不可撤销，但可以重新下载。`
  dom.deleteError.hidden = true
  dom.deleteError.textContent = ''
  dom.deleteSubmit.disabled = false
  dom.deleteSubmit.textContent = '确认删除'
  dom.deleteCancel.disabled = false
  trigger.setAttribute('aria-expanded', 'true')
  dom.deleteDialog.showModal()
  dom.deleteCancel.focus()
}

/** @param {object} target - 当前确认的删除范围。 @returns {Promise<string>} 新建任务 id。 */
async function submitDeleteRequest(target) {
  if (!state.isLocal || !target || !target.key) return ''
  const payload = target.kind === 'character'
    ? { game: GAME, action: 'delete', delete_characters: [target.key] }
    : target.kind === 'scene'
      ? { game: GAME, action: 'delete', delete_stories: [target.key] }
      : null
  if (!payload) return ''
  return startTask(payload)
}

/** @returns {void} 安排已提交删除任务的下一次状态检查。 */
function scheduleDeleteTaskPoll() {
  if (!state.deleteTaskIds.size || state.deleteTaskPollTimer !== null) return
  state.deleteTaskPollTimer = window.setTimeout(() => {
    state.deleteTaskPollTimer = null
    void pollDeleteTasks()
  }, 2000)
}

/** @param {string} taskId - 已提交任务 id。 @returns {void} 开始跟踪任务完成状态。 */
function trackDeleteTask(taskId) {
  if (!taskId) return
  state.deleteTaskIds.add(String(taskId))
  scheduleDeleteTaskPoll()
}

/** @returns {void} 打开共享任务面板;展示异常不改变已提交任务的状态。 */
function openDeleteTasks() {
  try {
    state.updateDock?.openTasks?.()
  } catch (error) {
    console.error('Aoharu 任务面板打开失败:', error)
  }
}

/** @returns {Promise<void>} 删除任务完成后沿用 boot() 重读当前目录。 */
async function pollDeleteTasks() {
  if (!state.isLocal || state.deleteTaskPollBusy || !state.deleteTaskIds.size) return
  state.deleteTaskPollBusy = true
  let refresh = false
  try {
    const tasks = await listTasks()
    const byId = new Map(tasks
      .filter((task) => task && task.id !== undefined && task.id !== null)
      .map((task) => [String(task.id), task]))
    for (const id of state.deleteTaskIds) {
      const task = byId.get(id)
      if (!task) continue
      if (task.state === 'done') refresh = true
      if (['done', 'failed', 'cancelled', 'canceled'].includes(task.state)) state.deleteTaskIds.delete(id)
    }
  } catch (error) {
    console.error('Aoharu 删除任务状态读取失败:', error)
  } finally {
    state.deleteTaskPollBusy = false
    scheduleDeleteTaskPoll()
  }
  if (refresh) await boot(Promise.resolve(state.isLocal), { openQueryActions: false })
}

/** @returns {void} 关闭确认并复原触发器焦点。 */
function cancelDeleteConfirm() {
  if (state.deleteConfirm.busy || !dom.deleteDialog.open) return
  dom.deleteDialog.close()
}

/** @returns {void} 关闭确认并同步处理焦点,避免稍后的 close 事件抢走任务面板焦点。 */
function closeDeleteDialog() {
  dom.deleteDialog.close()
  handleDeleteDialogClose()
}

/** @returns {Promise<boolean>} 提交当前删除确认。 */
async function confirmDelete() {
  const target = state.deleteConfirm.target
  if (!state.isLocal || !target || state.deleteConfirm.busy) return false
  state.deleteConfirm.busy = true
  dom.deleteSubmit.disabled = true
  dom.deleteSubmit.textContent = '正在提交…'
  dom.deleteCancel.disabled = true
  dom.deleteError.hidden = true
  dom.deleteError.textContent = ''
  try {
    const taskId = await submitDeleteRequest(target)
    if (!taskId) throw new Error('没有可提交的删除范围。')
    trackDeleteTask(taskId)
    setNote('已提交删除' + (target.kind === 'character' ? '角色「' + target.name + '」' : '场景「' + target.name + '」') + '资源。')
    closeDeleteDialog()
    openDeleteTasks()
    return true
  } catch (error) {
    const message = typeof error?.message === 'string' && error.message
      ? error.message : '提交失败，请稍后再试。'
    if (/HTTP 409\b[\s\S]*已有任务/u.test(message)) {
      setNote('相同范围的删除任务已在任务队列中，可在任务面板查看。')
      closeDeleteDialog()
      openDeleteTasks()
      return true
    }
    dom.deleteError.textContent = message
    dom.deleteError.hidden = false
    return false
  } finally {
    state.deleteConfirm.busy = false
    if (dom.deleteDialog.open) {
      dom.deleteSubmit.disabled = false
      dom.deleteSubmit.textContent = '确认删除'
      dom.deleteCancel.disabled = false
    }
  }
}

/** @param {Event} event - 场景卡片行的委托点击事件。 @returns {boolean} 是否命中删除按钮。 */
function handleSceneDeleteClick(event) {
  const button = event.target.closest('[data-aoharu-delete-scene]')
  if (!button) return false
  event.preventDefault()
  event.stopPropagation()
  if (!state.isLocal || !button.dataset.sceneId) return true
  openDeleteConfirm({ kind: 'scene', key: button.dataset.sceneId, name: button.dataset.sceneTitle }, button)
  return true
}

/** @param {Event} event - 原生对话框的关闭事件。 @returns {void} 清理目标并恢复焦点。 */
function handleDeleteDialogClose() {
  const { trigger } = state.deleteConfirm
  trigger?.setAttribute('aria-expanded', 'false')
  state.deleteConfirm.target = null
  state.deleteConfirm.trigger = null
  dom.deleteError.hidden = true
  dom.deleteError.textContent = ''
  trigger?.focus()
}

/** @param {Event} event - 原生对话框的 Escape 请求。 @returns {void} 提交中阻止关闭。 */
function handleDeleteDialogCancel(event) {
  if (state.deleteConfirm.busy) event.preventDefault()
}

/** @param {MouseEvent} event - 原生对话框点击。 @returns {void} 点击遮罩时关闭。 */
function handleDeleteDialogClick(event) {
  if (event.target !== dom.deleteDialog) return
  const rect = dom.deleteDialog.getBoundingClientRect()
  const inside = event.clientX >= rect.left && event.clientX <= rect.right
    && event.clientY >= rect.top && event.clientY <= rect.bottom
  if (!inside) cancelDeleteConfirm()
}

/** @returns {void} 更新卡片选中态。 */
function markSelected() {
  for (const [id, card] of state.cardById) {
    card.setAttribute('aria-pressed', String(state.scene?.id === id))
  }
}

/**
 * 渲染舞台上的场景信息、胶带与语音按钮。
 * @param {object} scene - 已校验场景。
 * @returns {void}
 */
function renderStage(scene) {
  showStage()
  dom.sceneId.textContent = '场景 ' + scene.id
  dom.sceneTitle.textContent = scene.title
  dom.situation.textContent = situationText(scene)
  if (scene.situation) dom.situation.removeAttribute('data-empty')
  else dom.situation.dataset.empty = 'true'
  dom.logline.textContent = scene.logline ?? ''
  dom.act.textContent = scene.act ?? '未记录'
  dom.finish.textContent = scene.finish ?? '未记录'
  dom.act.dataset.empty = String(!scene.act)
  dom.finish.dataset.empty = String(!scene.finish)
  // 换场景一律回到折叠状态:行为与结束方式默认不展开。
  dom.more.open = false

  renderStrip(scene)
  renderVoices(scene)
  renderFacts(scene)
  stopVoice()

  state.segments = sceneSegmentUrls(state.assetBase, scene)
  state.segmentIndex = 0
  dom.video.poster = sceneThumbUrl(state.assetBase, scene) ?? ''
  if (!state.segments.length) {
    clearVideoSource()
    return
  }
  loadSegment(0)
}

/**
 * @param {object} scene - 已校验场景。
 * @returns {void}
 */
function renderStrip(scene) {
  dom.strip.textContent = ''
  const present = new Map(scene.segments.map((segment) => [segment.n, segment]))
  const slotCount = segmentSlotCount(scene)
  for (let n = 1; n <= slotCount; n += 1) {
    const cell = document.createElement('button')
    cell.type = 'button'
    cell.className = 'aoharu-cell'
    cell.dataset.n = String(n)
    cell.dataset.state = present.has(n) ? 'idle' : 'empty'
    cell.style.setProperty('--aoharu-progress', '0')

    const label = document.createElement('span')
    label.className = 'aoharu-cell-n'
    label.textContent = '第 ' + n + ' 段'

    const status = document.createElement('span')
    status.className = 'aoharu-cell-state'
    status.textContent = present.has(n) ? '就绪' : '缺'

    cell.append(label, status)
    if (!present.has(n)) {
      cell.disabled = true
      cell.setAttribute('aria-label', '第 ' + n + ' 段缺失')
    } else {
      cell.setAttribute('aria-label', '播放第 ' + n + ' 段')
      cell.addEventListener('click', () => playSegment(state.segments.findIndex((item) => item.n === n)))
    }
    dom.strip.append(cell)
  }
}

/**
 * @param {object} scene - 已校验场景。
 * @returns {void}
 */
function renderVoices(scene) {
  dom.voices.textContent = ''
  for (const slot of [1, 2]) {
    const voice = voiceButton(state.assetBase, scene, slot)
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'aoharu-voice'
    button.dataset.slot = String(slot)
    button.setAttribute('aria-pressed', 'false')
    button.disabled = !voice.playable
    if (voice.playable) {
      button.title = '播放 ' + voice.label + (voice.id ? ' ' + voice.id : '')
      button.setAttribute('aria-label', '播放 ' + voice.label + ' ' + (voice.id ?? ''))
    } else {
      button.title = voice.reason ?? '不可用'
      button.setAttribute('aria-label', voice.label + ' 不可用:' + (voice.reason ?? '缺少文件'))
    }

    const label = document.createElement('span')
    label.className = 'aoharu-voice-label'
    label.textContent = voice.label

    const id = document.createElement('span')
    id.className = 'aoharu-voice-id'
    id.textContent = voice.id ?? '无'

    button.append(label, id)
    if (voice.playable) button.addEventListener('click', () => toggleVoice(button, voice))
    dom.voices.append(button)
  }
}

/**
 * @param {object} scene - 已校验场景。
 * @returns {void}
 */
function renderFacts(scene) {
  dom.facts.textContent = ''
  const missing = missingLabel(scene)
  const playable = [scene.voice1, scene.voice2].filter((voice) => voice?.file).length
  const slotCount = segmentSlotCount(scene)
  const rows = [
    ['档案', archiveLabel(scene)],
    ['片段', scene.segments.length + ' / ' + slotCount + ' 段' + (missing ? ' · ' + missing : '')],
    ['语音', playable + ' / 2 段可播'],
    ['封面', scene.thumb ? '有' : '无'],
  ]
  for (const [label, value] of rows) {
    const dt = document.createElement('dt')
    dt.textContent = label
    const dd = document.createElement('dd')
    dd.textContent = value
    if (label === '片段' && (missing || scene.segments.length < slotCount)) dd.dataset.tone = 'warn'
    dom.facts.append(dt, dd)
  }
}

/* ---------------- 卡片索引 ---------------- */

/**
 * 角色名;目录里没有这个键时退回键本身,未标注角色时返回 null。
 * @param {string|null} key - 角色键。
 * @returns {string|null} 角色名。
 */
function characterName(key) {
  if (!key) return null
  return state.catalog.characters.find((character) => character.key === key)?.name ?? key
}

/** @returns {void} 卡片区:旧库没有卡片时整块隐藏,不摆空网格。 */
function renderCards() {
  const cards = state.catalog.cards ?? []
  if (!cards.length) {
    dom.cards.hidden = true
    dom.cardFilter.textContent = ''
    dom.cardList.textContent = ''
    state.viewCards = []
    return
  }
  dom.cards.hidden = false
  renderCardMeta(cards)
  renderCardFilter(cards)
  renderCardGrid()
}

/**
 * 数量说明按实际条目数,不按 totals 的口径,保证和网格一致。
 * @param {object[]} cards - 全部卡片。
 * @returns {void}
 */
function renderCardMeta(cards) {
  const thumbs = cards.filter((card) => card.thumb).length
  const fulls = cards.filter((card) => card.full).length
  dom.cardMeta.textContent = '缩略图 ' + numberFormat.format(thumbs)
    + ' · 原图 ' + numberFormat.format(fulls)
}

/**
 * 角色筛选按钮:「全部」加有卡片的角色。这一行只筛卡片,不碰场景导航。
 * @param {object[]} cards - 全部卡片。
 * @returns {void}
 */
function renderCardFilter(cards) {
  dom.cardFilter.textContent = ''
  const options = [{ key: null, label: '全部', count: cards.length }]
  for (const character of state.catalog.characters) {
    const owned = cards.filter((card) => card.character === character.key).length
    if (owned) options.push({ key: character.key, label: character.name, count: owned })
  }
  for (const option of options) {
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'aoharu-card-filter-button'
    button.dataset.character = option.key ?? ''
    button.setAttribute('aria-pressed', String(state.cardFilter === option.key))
    button.setAttribute('aria-label', option.label + ', ' + numberFormat.format(option.count) + ' 张卡片')

    const name = document.createElement('span')
    name.className = 'aoharu-card-filter-name'
    name.textContent = option.label
    const count = document.createElement('span')
    count.className = 'aoharu-card-filter-count'
    count.textContent = numberFormat.format(option.count)

    button.append(name, count)
    button.addEventListener('click', () => {
      if (state.cardFilter === option.key) return
      state.cardFilter = option.key
      markCardFilter()
      renderCardGrid()
    })
    dom.cardFilter.append(button)
  }
}

/** @returns {void} 只改按下态,不重建按钮,键盘焦点留在原处。 */
function markCardFilter() {
  for (const button of dom.cardFilter.children) {
    button.setAttribute('aria-pressed', String((button.dataset.character || null) === state.cardFilter))
  }
}

/** @returns {void} 按当前筛选重绘网格;顺序与目录一致。 */
function renderCardGrid() {
  const cards = groupCards(state.catalog, state.cardFilter)
  state.viewCards = cards
  state.cardCursor = 0
  dom.cardList.textContent = ''
  cards.forEach((card, index) => {
    const item = document.createElement('li')
    item.className = 'aoharu-card-grid-item'
    item.append(createCardTile(card, index))
    dom.cardList.append(item)
  })
  syncCardFold()
}

/**
 * 生成一张卡片;网格用缩略图,没有缩略图时退回原图。
 * @param {object} card - 已校验卡片。
 * @param {number} index - 在已筛选列表里的位置。
 * @returns {HTMLButtonElement} 可点击的卡片。
 */
function createCardTile(card, index) {
  const label = characterName(card.character)
  const button = document.createElement('button')
  button.type = 'button'
  button.className = 'aoharu-card-tile'
  button.dataset.card = card.id
  button.setAttribute('aria-label', '查看卡片 ' + card.id + (label ? ', ' + label : ''))
  button.setAttribute('aria-haspopup', 'dialog')

  const frame = document.createElement('span')
  frame.className = 'aoharu-card-tile-frame'
  const url = cardThumbUrl(state.assetBase, card) ?? cardFullUrl(state.assetBase, card)
  if (url) {
    const image = document.createElement('img')
    image.className = 'aoharu-card-tile-image'
    image.src = url
    image.alt = ''
    image.width = 512
    image.height = 512
    image.loading = 'lazy'
    image.decoding = 'async'
    // 文件缺失时保留格子,给出「无图」占位,而不是留一个破图标。
    image.addEventListener('error', () => {
      image.remove()
      frame.dataset.empty = 'true'
    })
    frame.append(image)
  } else {
    frame.dataset.empty = 'true'
  }

  const id = document.createElement('span')
  id.className = 'aoharu-card-tile-id'
  id.textContent = card.id
  // 编号是资源标识,不参与任何自动翻译。
  id.translate = false

  button.append(frame, id)
  button.addEventListener('click', () => openCardViewer(index))
  return button
}

/* ---------------- 剧照 ---------------- */

/** @returns {void} 剧照区:旧库没有剧照时整块隐藏,不摆空网格。 */
function renderPhotos() {
  const photos = state.catalog.photos ?? []
  if (!photos.length) {
    dom.photos.hidden = true
    dom.photoFilter.textContent = ''
    dom.photoList.textContent = ''
    state.viewPhotos = []
    state.photoCursor = 0
    return
  }
  dom.photos.hidden = false
  dom.photoMeta.textContent = photoMetaText(photos)
  renderPhotoFilter()
  renderPhotoGrid()
}

/**
 * 剧照数量说明:缩略图、原图与卡片组数都按实际条目算,不读 totals。
 * @param {object[]} photos - 全部剧照。
 * @returns {string} 例如 `缩略图 389 · 原图 389 · 62 组`。
 */
export function photoMetaText(photos) {
  const items = Array.isArray(photos) ? photos : []
  const thumbs = items.filter((photo) => photo?.thumb).length
  const fulls = items.filter((photo) => photo?.full).length
  const groups = new Set(items.map((photo) => photo?.card)).size
  return '缩略图 ' + numberFormat.format(thumbs)
    + ' · 原图 ' + numberFormat.format(fulls)
    + ' · ' + numberFormat.format(groups) + ' 组'
}

/**
 * 筛选胶囊:「全部」加有剧照的角色,张数按实际条目算。
 * @param {object} catalog - 已校验目录。
 * @returns {Array<{key: string|null, label: string, count: number}>} 选项。
 */
export function photoFilterOptions(catalog) {
  const photos = groupPhotos(catalog, null)
  const options = [{ key: null, label: '全部', count: photos.length }]
  for (const character of catalog.characters) {
    const owned = photos.filter((photo) => photo.character === character.key).length
    if (owned) options.push({ key: character.key, label: character.name, count: owned })
  }
  return options
}

/** @returns {void} 剧照筛选行;只筛剧照,不碰卡片与场景导航。 */
function renderPhotoFilter() {
  dom.photoFilter.textContent = ''
  for (const option of photoFilterOptions(state.catalog)) {
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'aoharu-photo-filter-button'
    button.dataset.character = option.key ?? ''
    button.setAttribute('aria-pressed', String(state.photoFilter === option.key))
    button.setAttribute('aria-label', option.label + ', ' + numberFormat.format(option.count) + ' 张剧照')

    const name = document.createElement('span')
    name.className = 'aoharu-photo-filter-name'
    name.textContent = option.label
    const count = document.createElement('span')
    count.className = 'aoharu-photo-filter-count'
    count.textContent = numberFormat.format(option.count)

    button.append(name, count)
    button.addEventListener('click', () => {
      if (state.photoFilter === option.key) return
      state.photoFilter = option.key
      markPhotoFilter()
      renderPhotoGrid()
    })
    dom.photoFilter.append(button)
  }
}

/** @returns {void} 只改按下态,不重建按钮,键盘焦点留在原处。 */
function markPhotoFilter() {
  for (const button of dom.photoFilter.children) {
    button.setAttribute('aria-pressed', String((button.dataset.character || null) === state.photoFilter))
  }
}

/** @returns {void} 按当前筛选重绘网格;顺序与目录一致。 */
function renderPhotoGrid() {
  const photos = groupPhotos(state.catalog, state.photoFilter)
  state.viewPhotos = photos
  state.photoCursor = 0
  dom.photoList.textContent = ''
  photos.forEach((photo, index) => {
    const item = document.createElement('li')
    item.className = 'aoharu-photo-grid-item'
    item.append(createPhotoTile(photo, index))
    dom.photoList.append(item)
  })
  syncPhotoFold()
}

/**
 * 生成一张剧照;网格用缩略图,没有缩略图时退回原图。
 * @param {object} photo - 已校验剧照。
 * @param {number} index - 在已筛选列表里的位置。
 * @returns {HTMLButtonElement} 可点击的图版。
 */
function createPhotoTile(photo, index) {
  const label = characterName(photo.character)
  const button = document.createElement('button')
  button.type = 'button'
  button.className = 'aoharu-photo-tile'
  button.dataset.photo = photo.id
  button.setAttribute('aria-label', '查看剧照 ' + photo.id + (label ? ', ' + label : ''))
  button.setAttribute('aria-haspopup', 'dialog')

  const frame = document.createElement('span')
  frame.className = 'aoharu-photo-tile-frame'
  const url = photoThumbUrl(state.assetBase, photo) ?? photoFullUrl(state.assetBase, photo)
  if (url) {
    const image = document.createElement('img')
    image.className = 'aoharu-photo-tile-image'
    image.src = url
    image.alt = ''
    image.width = 512
    image.height = 512
    image.loading = 'lazy'
    image.decoding = 'async'
    // 文件缺失时保留格子,给出「无图」占位,而不是留一个破图标。
    image.addEventListener('error', () => {
      image.remove()
      frame.dataset.empty = 'true'
    })
    frame.append(image)
  } else {
    frame.dataset.empty = 'true'
  }

  const id = document.createElement('span')
  id.className = 'aoharu-photo-tile-id'
  id.textContent = photo.id
  // 编号是资源标识,不参与任何自动翻译。
  id.translate = false

  button.append(frame, id)
  button.addEventListener('click', () => openPhotoViewer(index))
  return button
}

/* ---------------- 大图查看器 ---------------- */

/** @returns {void} 打开原生 dialog;已经打开时只把焦点交给关闭按钮。 */
function showViewer() {
  if (typeof dom.cardDialog.showModal === 'function' && !dom.cardDialog.open) {
    dom.cardDialog.showModal()
  }
  dom.cardClose.focus()
}

/**
 * 打开大图查看器并从卡片列表取图;当前位置按已筛选列表取模,越界也落在列表内。
 * @param {number} index - 在已筛选列表里的位置。
 * @returns {void}
 */
function openCardViewer(index) {
  const total = state.viewCards.length
  if (!total) return
  state.viewerKind = 'card'
  state.cardCursor = ((index % total) + total) % total
  paintViewer()
  showViewer()
}

/**
 * 打开大图查看器并从剧照列表取图;卡片列表的位置保持不变。
 * @param {number} index - 在已筛选列表里的位置。
 * @returns {void}
 */
function openPhotoViewer(index) {
  const total = state.viewPhotos.length
  if (!total) return
  state.viewerKind = 'photo'
  state.photoCursor = ((index % total) + total) % total
  paintViewer()
  showViewer()
}

/** @returns {void} 按当前列表种类重绘查看器。 */
function paintViewer() {
  if (state.viewerKind === 'photo') paintPhotoViewer()
  else paintCardViewer()
}

/**
 * 写入查看器标题:种类、编号、角色名与当前位置。
 * @param {string} kind - 列表种类(卡片 / 剧照)。
 * @param {string} id - 资源编号。
 * @param {string|null} label - 角色名;未标注时为 null。
 * @param {number} position - 从 1 开始的位置。
 * @param {number} total - 当前列表长度。
 * @returns {void}
 */
function paintViewerCaption(kind, id, label, position, total) {
  const kindNode = document.createElement('span')
  kindNode.className = 'aoharu-viewer-kind'
  kindNode.textContent = kind
  const idNode = document.createElement('span')
  idNode.className = 'aoharu-viewer-id'
  idNode.textContent = id
  idNode.translate = false
  const nameNode = document.createElement('span')
  nameNode.className = 'aoharu-viewer-name'
  nameNode.textContent = label ?? '未标注角色'
  const countNode = document.createElement('span')
  countNode.className = 'aoharu-viewer-count'
  countNode.textContent = position + ' / ' + total

  dom.cardCaption.textContent = ''
  // 分隔符写成文本节点,读屏拿到的标题同样是「种类 编号 · 角色 · 位置」。
  dom.cardCaption.append(kindNode, ' ', idNode, ' · ', nameNode, ' · ', countNode)
}

/**
 * 把当前卡片写进查看器;大图用原图,没有原图时退回缩略图。
 * @returns {void}
 */
function paintCardViewer() {
  const cards = state.viewCards
  const card = cards[state.cardCursor]
  if (!card) return
  const label = characterName(card.character)
  const url = cardFullUrl(state.assetBase, card) ?? cardThumbUrl(state.assetBase, card)
  if (url) dom.cardImage.src = url
  else dom.cardImage.removeAttribute('src')
  dom.cardImage.alt = '卡片 ' + card.id + (label ? ', ' + label : '')
  paintViewerCaption('卡片', card.id, label, state.cardCursor + 1, cards.length)
}

/**
 * 把当前剧照写进查看器;大图用原图,没有原图时退回缩略图。
 * @returns {void}
 */
function paintPhotoViewer() {
  const photos = state.viewPhotos
  const photo = photos[state.photoCursor]
  if (!photo) return
  const label = characterName(photo.character)
  const url = photoFullUrl(state.assetBase, photo) ?? photoThumbUrl(state.assetBase, photo)
  if (url) dom.cardImage.src = url
  else dom.cardImage.removeAttribute('src')
  dom.cardImage.alt = '剧照 ' + photo.id + (label ? ', ' + label : '')
  paintViewerCaption('剧照', photo.id, label, state.photoCursor + 1, photos.length)
}

/**
 * 上一张/下一张:只在打开查看器的那条列表里走,到头回绕。
 * @param {number} delta - -1 或 1。
 * @returns {void}
 */
function stepViewer(delta) {
  if (state.viewerKind === 'photo') {
    const total = state.viewPhotos.length
    if (!total) return
    state.photoCursor = (state.photoCursor + delta + total) % total
    paintPhotoViewer()
    return
  }
  const total = state.viewCards.length
  if (!total) return
  state.cardCursor = (state.cardCursor + delta + total) % total
  paintCardViewer()
}

/** @returns {void} 关掉查看器并释放图片引用。 */
function closeCardViewer() {
  clearCardViewer()
  if (dom.cardDialog.open && typeof dom.cardDialog.close === 'function') dom.cardDialog.close()
}

/** @returns {void} 清空大图 src,避免关掉之后仍占着图片内存。 */
function clearCardViewer() {
  dom.cardImage.removeAttribute('src')
  dom.cardImage.alt = ''
  state.viewerKind = null
}

/* ---------------- 播放 ---------------- */

/**
 * 载入并播放某一段;越界时收尾。
 * @param {number} index - 片段下标。
 * @returns {void}
 */
function playSegment(index) {
  if (!state.segments.length) {
    clearVideoSource()
    return
  }
  if (index < 0) return
  if (index >= state.segments.length) {
    finishPlayback()
    return
  }
  const segment = state.segments[index]
  state.segmentIndex = index
  dom.video.src = segment.url
  dom.video.load()
  dom.frameMark.textContent = '片段 ' + segment.n + ' / ' + currentSlotCount()
  updateStrip()
  startVideo()
  // 预取等 `playing` 事件:换源后立刻排程会与当前视频的首帧缓冲抢带宽。
}

/** @returns {void} 尝试播放当前片段;被浏览器拦截时给出可操作提示。 */
function startVideo() {
  const playing = dom.video.play()
  if (playing && typeof playing.catch === 'function') {
    playing.catch(() => {
      setNote('浏览器阻止了自动播放,点播放键或再点一次片段即可继续。')
    })
  }
}

/**
 * 只换源,不自动播放(首次载入用)。
 * @param {number} index - 片段下标。
 * @returns {void}
 */
function loadSegment(index) {
  if (!state.segments.length) {
    clearVideoSource()
    return
  }
  const segment = state.segments[Math.min(index, state.segments.length - 1)]
  state.segmentIndex = Math.min(index, state.segments.length - 1)
  dom.video.src = segment.url
  dom.video.load()
  dom.frameMark.textContent = '片段 ' + segment.n + ' / ' + currentSlotCount()
  updateStrip()
}

/** @returns {number} 当前场景应显示的片段格数;无场景时退回常见段数。 */
function currentSlotCount() {
  return state.scene ? segmentSlotCount(state.scene) : SEGMENT_COUNT
}

/** @returns {void} 停止并卸载旧视频;用于空场景与无片段保护分支。 */
function clearVideoSource() {
  dom.video.pause()
  dom.video.removeAttribute('src')
  dom.video.load()
  state.segmentIndex = 0
  dom.frameMark.textContent = '片段 0 / ' + currentSlotCount()
  updateStrip()
}

/** @returns {void} 更新胶带的高亮、完成与进度。 */
function updateStrip() {
  const current = state.segments[state.segmentIndex]
  const currentN = current?.n ?? null
  const hasCurrent = state.segmentIndex >= 0 && state.segmentIndex < state.segments.length
  for (const cell of dom.strip.querySelectorAll('.aoharu-cell')) {
    const n = Number(cell.dataset.n)
    if (cell.dataset.state === 'empty') continue
    if (!hasCurrent) {
      cell.dataset.state = 'done'
    } else if (n === currentN) {
      cell.dataset.state = 'active'
    } else if (n < (currentN ?? 0)) {
      cell.dataset.state = 'done'
    } else {
      cell.dataset.state = 'idle'
    }
    if (n !== currentN) cell.style.setProperty('--aoharu-progress', '0')
  }
}

/** @returns {void} 三段播完的收尾状态。 */
function finishPlayback() {
  state.segmentIndex = state.segments.length
  dom.frameMark.textContent = '播放完毕'
  updateStrip()
}

/**
 * 当前场景最后一段播完后按播放模式换场景。
 *
 * 换场景一律走 `selectScene(..., { autoplay: true })`,让角色导航、场景卡选中态、
 * URL 哈希与预加载都跟着更新;没有下一个场景时停在「播放完毕」。
 * @returns {void}
 */
function advanceScene() {
  if (!state.catalog || !state.scene) {
    finishPlayback()
    return
  }
  let nextId = null
  try {
    nextId = nextSceneId(state.catalog, state.scene.id, state.playMode)
  } catch (error) {
    console.warn('Aoharu 下一场景计算失败:', error)
  }
  if (!nextId) {
    finishPlayback()
    return
  }
  selectScene(nextId, { autoplay: true })
}

/**
 * 切换语音播放;同一个按钮再点一次即停止。
 * @param {HTMLButtonElement} button - 语音按钮。
 * @param {object} voice - 按钮状态(含 url)。
 * @returns {void}
 */
function toggleVoice(button, voice) {
  if (!voice.url) return
  if (state.voiceId === voice.id && !dom.voice.paused) {
    stopVoice()
    return
  }
  stopVoice()
  state.voiceId = voice.id
  dom.voice.src = voice.url
  const playing = dom.voice.play()
  if (playing && typeof playing.catch === 'function') {
    playing.catch(() => {
      setNote('这段语音无法播放:' + voice.label + ' ' + (voice.id ?? ''), 'error')
      stopVoice()
    })
  }
  button.setAttribute('aria-pressed', 'true')
}

/** @returns {void} 停止语音并清掉按下态。 */
function stopVoice() {
  state.voiceId = null
  dom.voice.pause()
  dom.voice.removeAttribute('src')
  dom.voice.load()
  for (const button of dom.voices.querySelectorAll('.aoharu-voice')) {
    button.setAttribute('aria-pressed', 'false')
  }
}

/* ---------------- 选择与路由 ---------------- */

/**
 * 切换角色分组并重绘联系表。
 * @param {number} index - 分组下标。
 * @returns {void}
 */
function selectGroup(index) {
  if (index < 0 || index >= state.groups.length) return
  state.groupIndex = index
  renderRail()
  renderArchive()
  const group = state.groups[index]
  if (!group.scenes.length) {
    state.scene = null
    state.segments = []
    clearVideoSource()
    dom.video.poster = ''
    stopVoice()
    showEmpty('本角色本代际还没有场景')
    writeHash(null)
  }
}

/**
 * 选中一个场景:切到所属分组、渲染舞台,并按需自动播放。
 * @param {string} sceneId - 场景 id。
 * @param {{autoplay?: boolean}} [options] - 是否自动播放。
 * @returns {void}
 */
function selectScene(sceneId, { autoplay = false } = {}) {
  const scene = state.catalog.scenes.find((item) => item.id === sceneId)
  if (!scene) {
    setNote('本代际没有这个场景: ' + sceneId, 'error')
    return
  }
  const minimizeStage = shouldAutoMinimizeStage()
  const groupIndex = state.groups.findIndex((group) => group.character.key === scene.character)
  if (groupIndex !== state.groupIndex) selectGroup(groupIndex)
  state.scene = scene
  renderStage(scene)
  if (minimizeStage) setStageMode('mini')
  markSelected()
  writeHash(scene)
  if (state.segments.length) {
    setNote('')
    if (autoplay) startVideo()
  } else {
    setNote('本代际尚未取回该场景的视频')
  }
}

/** @returns {void} 按 URL 恢复选择(刷新、前进后退都走这里)。 */
function applyRoute() {
  if (!state.catalog) return
  const route = parseHash()
  if (route.scene && state.catalog.scenes.some((scene) => scene.id === route.scene)) {
    selectScene(route.scene, { autoplay: false })
    return
  }
  selectGroup(0)
  const firstScene = state.groups[0]?.scenes.find(Boolean)
  if (firstScene) selectScene(firstScene.id, { autoplay: false })
}

/* ---------------- 批量下载 ---------------- */

/** 批量下载的三个分类;每类提交一个任务,顺序与这里一致。 */
const BATCH_CATEGORIES = Object.freeze([
  { id: 'story', label: '剧情', description: '场景片段与固定语音' },
  { id: 'card', label: '卡片', description: '卡片索引里的卡面' },
  { id: 'photo', label: '剧照', description: '剧照原图与缩略图' },
])

/**
 * 角色的资源数量;用于角色行备注与分类可用性。
 * @returns {Map<string, {scenes: number, cards: number, photos: number}>} 角色键到数量。
 */
function batchResources() {
  const resources = new Map()
  if (!state.catalog) return resources
  for (const group of groupScenes(state.catalog)) {
    const key = group.character.key
    resources.set(key, {
      scenes: group.scenes.length,
      cards: groupCards(state.catalog, key).length,
      photos: groupPhotos(state.catalog, key).length,
    })
  }
  return resources
}

/**
 * @param {object|null|undefined} resources - 角色资源计数。
 * @param {string} categoryId - 分类 id。
 * @returns {boolean} 本代有该类资源时为 true。
 */
export function batchCategoryAvailable(resources, categoryId) {
  if (!resources) return false
  if (categoryId === 'story') return resources.scenes > 0
  if (categoryId === 'card') return resources.cards > 0
  if (categoryId === 'photo') return resources.photos > 0
  return false
}

/**
 * 把选择翻译成批量更新 payload;每个分类一个任务。
 * @param {Array<{id: string, categories: string[]}>} picks - 弹窗给出的选择。
 * @returns {object[]} payload 数组。
 */
function batchPayloads(picks) {
  const payloads = []
  for (const category of BATCH_CATEGORIES) {
    const characters = (Array.isArray(picks) ? picks : [])
      .filter((pick) => Array.isArray(pick.categories) && pick.categories.includes(category.id))
      .map((pick) => pick.id)
    if (!characters.length) continue
    payloads.push({
      game: GAME,
      action: 'update',
      update_mode: 'batch',
      selection: { characters, categories: [category.id] },
      limit: 0,
      quality: 'all',
      layer: 'all',
      allow_version_change: true,
    })
  }
  return payloads
}

/**
 * 顺序提交任务;部分失败时保留已提交数量,让用户知道哪些已经生效。
 * @param {object[]} payloads - 待提交任务。
 * @returns {Promise<void>}
 */
async function submitBatch(payloads) {
  if (!state.isLocal) return
  let started = 0
  for (const payload of payloads) {
    try {
      await startTask(payload)
      started += 1
    } catch (error) {
      const reason = error instanceof Error && error.message
        ? error.message
        : '提交失败，请稍后再试。'
      throw new Error((started ? '已提交 ' + started + ' 个任务；' : '') + reason)
    }
  }
  if (state.updateDock && typeof state.updateDock.openTasks === 'function') {
    try {
      state.updateDock.openTasks()
    } catch {
      // 任务已经提交;任务面板打不开不影响下载本身。
    }
  }
}

/**
 * 打开批量下载;目录未就绪时只提示,不抛错。
 * @returns {void}
 */
function openBatch() {
  if (!state.isLocal) return
  if (!state.catalog) {
    setNote('资源目录还没有载入，等加载完成后再打开批量下载。', 'error')
    return
  }
  if (!state.batch) {
    const resources = batchResources()
    state.batch = createBatchDownload({
      title: '批量下载资源',
      note: '按角色挑选剧情、卡片与剧照。每个分类各提交一个更新任务，只取本机缺少的资源。',
      characters: state.catalog.characters.map((character) => {
        const own = resources.get(character.key) ?? { scenes: 0, cards: 0, photos: 0 }
        return {
          id: character.key,
          name: character.name,
          meta: own.scenes + ' 段场景 · ' + own.cards + ' 张卡片 · ' + own.photos + ' 张剧照',
        }
      }),
      categories: BATCH_CATEGORIES,
      available: (character, categoryId) => {
        const own = resources.get(String(character.id))
        return batchCategoryAvailable(own, categoryId)
      },
      buildPayloads: batchPayloads,
      onStart: submitBatch,
    })
  }
  state.batch?.open()
}

/**
 * 打开资源包导入;不要求本机已有代际,新库也能先导入再浏览。
 * @returns {void}
 */
function openImport() {
  if (!state.isLocal) return
  if (!state.importDialog) {
    state.importDialog = createResourceImport({
      game: GAME,
      onStarted: () => {
        try {
          state.updateDock?.openTasks?.()
        } catch {
          // 任务已经提交;任务面板打不开不影响导入本身。
        }
      },
    })
  }
  state.importDialog?.open()
}

/** 按 `?import=1` 打开导入;数据加载完成与启动失败都会走这里。 @returns {void} */
function openImportFromQuery() {
  if (!state.importQueryPending) return
  state.importQueryPending = false
  openImport()
}

/* ---------------- 启动 ---------------- */

/** 读取资源库并渲染，再按会话权限处理管理入口。 */
async function boot(sessionReady, { openQueryActions = true } = {}) {
  try {
    const config = await loadConfig()
    state.libraryRoot = config.libraryRoot
    const manifest = parseManifest(
      await fetchJson(state.libraryRoot.replace(/\/$/u, '') + '/manifest.json'),
    )
    const active = findAoharuGeneration(manifest)
    if (!active) {
      showEmpty('本机库还没有 Aoharu 代际。先把场景片段构建成代际,再回到这一页。')
      if (openQueryActions && await sessionReady) openImportFromQuery()
      return
    }
    state.generation = active.generation
    const index = await loadGeneration(state.libraryRoot, GAME, active.generation)
    if (!index.source) throw new Error('代际索引缺少来源身份,无法校验场景目录。')
    state.catalog = await loadAoharuCatalog({
      libraryRoot: state.libraryRoot,
      generation: state.generation,
      source: index.source,
    })
    state.assetBase = gameAssetBase(state.libraryRoot)
    state.groups = groupScenes(state.catalog)
    syncDeleteAvailability()
    fillTotals()
    renderCards()
    renderPhotos()
    applyRoute()
    // 只导入卡片或剧照时没有场景:给可读空态,不把「正在读取」留在台上。
    if (!state.catalog.scenes.length) {
      const group = state.groups[state.groupIndex]
      if (!group?.scenes.length) {
        showEmpty('本角色本代际还没有场景')
      }
    }
    if (openQueryActions && await sessionReady) {
      if (new URLSearchParams(window.location.search).get('batch') === '1') openBatch()
      openImportFromQuery()
    }
  } catch (error) {
    console.error(error)
    showEmpty('读取本机库失败:' + (error instanceof Error ? error.message : String(error)), 'error')
    setNote('场景档案没有载入。检查资源库是否包含 Aoharu 代际,或查看控制台。', 'error')
    // 导入不要求本机已有代际:目录坏了仍按 `?import=1` 打开导入。
    if (openQueryActions && await sessionReady) openImportFromQuery()
  }
}

/** @returns {void} 绑定播放器、播放模式、大图查看器、开关与路由事件。 */
function bindEvents() {
  dom.video.addEventListener('ended', () => {
    if (!state.segments.length) return
    if (state.segmentIndex + 1 < state.segments.length) {
      playSegment(state.segmentIndex + 1)
      return
    }
    advanceScene()
  })

  dom.video.addEventListener('playing', () => {
    schedulePreload()
  })

  dom.video.addEventListener('timeupdate', () => {
    const cell = dom.strip.querySelector('.aoharu-cell[data-state="active"]')
    if (!cell) return
    const duration = dom.video.duration
    const ratio = Number.isFinite(duration) && duration > 0 ? dom.video.currentTime / duration : 0
    cell.style.setProperty('--aoharu-progress', String(Math.min(1, Math.max(0, ratio))))
  })

  dom.video.addEventListener('error', () => {
    const segment = state.segments[state.segmentIndex]
    if (!segment) return
    setNote('第 ' + segment.n + ' 段无法播放;文件可能缺失或格式不受支持。', 'error')
  })

  dom.voice.addEventListener('ended', () => {
    stopVoice()
  })

  dom.preload.addEventListener('click', togglePreload)
  dom.stageToggle.addEventListener('click', () => {
    const nextMode = dom.stage.dataset.mode === 'mini' ? 'full' : 'mini'
    setStageMode(nextMode, { manual: true, scroll: true })
  })
  dom.playMode.addEventListener('change', changePlayMode)

  dom.deleteCharacter.addEventListener('click', () => {
    const character = state.groups[state.groupIndex]?.character
    if (character) openDeleteConfirm({ kind: 'character', key: character.key, name: character.name }, dom.deleteCharacter)
  })
  dom.sceneList.addEventListener('click', handleSceneDeleteClick)
  dom.deleteCancel.addEventListener('click', cancelDeleteConfirm)
  dom.deleteSubmit.addEventListener('click', () => { void confirmDelete() })
  dom.deleteDialog.addEventListener('close', handleDeleteDialogClose)
  dom.deleteDialog.addEventListener('cancel', handleDeleteDialogCancel)
  dom.deleteDialog.addEventListener('click', handleDeleteDialogClick)

  dom.cardMore.addEventListener('click', () => {
    state.cardFoldTouched = true
    dom.cardFold.dataset.open = dom.cardFold.dataset.open === 'true' ? 'false' : 'true'
    syncCardFold()
  })
  dom.photoMore.addEventListener('click', () => {
    state.photoFoldTouched = true
    dom.photoFold.dataset.open = dom.photoFold.dataset.open === 'true' ? 'false' : 'true'
    syncPhotoFold()
  })

  dom.cardPrev.addEventListener('click', () => stepViewer(-1))
  dom.cardNext.addEventListener('click', () => stepViewer(1))
  dom.cardClose.addEventListener('click', closeCardViewer)
  dom.cardDialog.addEventListener('close', clearCardViewer)
  dom.cardDialog.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowLeft') {
      event.preventDefault()
      stepViewer(-1)
      return
    }
    if (event.key === 'ArrowRight') {
      event.preventDefault()
      stepViewer(1)
    }
  })
  // 点背景关闭;点对话框内部不关。
  dom.cardDialog.addEventListener('click', (event) => {
    if (event.target !== dom.cardDialog) return
    const rect = dom.cardDialog.getBoundingClientRect()
    const inside = event.clientX >= rect.left && event.clientX <= rect.right
      && event.clientY >= rect.top && event.clientY <= rect.bottom
    if (!inside) closeCardViewer()
  })

  window.addEventListener('hashchange', applyRoute)
}

/** @returns {void} 浏览器入口。Node 测试只导入纯函数,不构造 DOM。 */
function init() {
  initDom()
  setStageMode('full')
  if (dom.video) registerPausable(mediaElementEntry(dom.video))
  if (dom.voice) registerPausable(mediaElementEntry(dom.voice))
  state.importQueryPending = new URLSearchParams(window.location.search).get('import') === '1'
  state.preload = readPreloadEnabled()
  state.playMode = readPlayMode()
  bindEvents()
  syncPreloadButton()
  syncPlayMode()
  const sessionReady = readSessionLocal().then((local) => {
    state.isLocal = local
    document.documentElement.dataset.remote = local ? '0' : '1'
    syncDeleteAvailability()
    if (local) {
      state.updateDock = mountGameUpdateDock({
        game: GAME,
        container: document.querySelector('#ahUpdateDock'),
        onBatch: openBatch,
        onImport: openImport,
        local,
      })
    }
    return local
  })
  void boot(sessionReady).then(() => {
    void showLaunchNoticeOnce('aoharu', {
      title: 'アオハル',
      message: '本页只读取本机场景档案；每段场景按片段序号顺序播放，缺段会直接标出。卡片与剧照可点开看原图。',
      tone: 'info',
      timeout: 10000,
    })
  })
}

if (typeof document !== 'undefined') init()
