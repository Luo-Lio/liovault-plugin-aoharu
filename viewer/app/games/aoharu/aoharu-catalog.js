/**
 * Aoharu 场景档案的派生目录读取层。
 *
 * 这一层只做纯数据:校验目录身份与形状、把相对路径拼成同源地址、把场景按角色
 * 分组、给出语音按钮的可用状态、列出卡片索引。DOM、播放时序与版式都不在这里。
 *
 * 失败关闭的边界:
 * - 目录必须同时匹配激活代际的 `generation` 与 `source`;
 * - 场景只能引用目录里声明过的角色,组内档案序号必须是 1..N 且不重复;
 * - 角色必须非空;`scenes` 可以为空(只导入卡片或スチル的库);
 * - 卡片与スチル必须至少有一种图,且原图/缩略图路径同样按 POSIX 段校验;
 * - スチル编号是 10–12 位数字,挂靠的卡片编号是它的前 9 位;
 * - 所有相对路径按 POSIX 段校验,拒绝点段、反斜杠、绝对地址与控制字符。
 *
 * @module viewer/app/games/aoharu/aoharu-catalog
 */

import { fetchJson, normalizeLibraryRoot } from '../../core/config.js'

/** 本模块只服务这一个游戏。 */
export const GAME = 'aoharu'
/** 派生目录的排序口径:档案顺序,不是解锁顺序。 */
export const ORDER = 'archive'

const SCHEMA = 1
/** 派生数据允许的来源模式:本机快照与官方 CDN。 */
const SOURCE_MODES = Object.freeze(['offline_snapshot', 'official_cdn'])
/** 片段序号上限:官方常见三段,新场景已出现第四段,留出余量防止坏数据无限扩张。 */
const MAX_SEGMENT = 16
/** 语音库的两种来源。 */
const VOICE_FAMILIES = Object.freeze(['adult', 'normal'])

const TOTALS_FIELDS = Object.freeze([
  'characters', 'scenes', 'segments', 'voices', 'voices_resolved',
  'scenes_missing_segments', 'scenes_missing_thumb', 'scenes_missing_icon',
])

/**
 * schema 1 的加法字段:旧目录没有这些项,读成 0;其余统计项仍然必填。
 * @type {readonly string[]}
 */
const TOTALS_OPTIONAL_FIELDS = Object.freeze([
  'cards', 'cards_missing_thumb', 'photos', 'photos_missing_thumb',
])

/** @param {unknown} value - 待校验值。 @param {string} label - 字段名。 @returns {object} 非数组对象。 */
function record(value, label) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(label + ' 必须是对象')
  return value
}

/** @param {unknown} value - 待校验值。 @param {string} label - 字段名。 @returns {Array} 数组。 */
function list(value, label) {
  if (!Array.isArray(value)) throw new Error(label + ' 必须是数组')
  return value
}

/** @param {unknown} value - 待校验值。 @param {string} label - 字段名。 @returns {string} 非空且无控制字符的字符串。 */
function text(value, label) {
  if (typeof value !== 'string' || !value.trim() || /[\u0000-\u001f\u007f]/u.test(value)) {
    throw new Error(label + ' 必须是非空字符串')
  }
  return value
}

/** @param {unknown} value - 待校验值。 @param {string} label - 字段名。 @returns {string|null} 允许缺省或 null。 */
function optionalText(value, label) {
  if (value === undefined || value === null) return null
  if (typeof value !== 'string' || !value.trim()) return null
  if (/[\u0000-\u001f\u007f]/u.test(value)) throw new Error(label + ' 含控制字符')
  return value
}

/** @param {unknown} value - 待校验值。 @param {string} label - 字段名。 @returns {number} 非负安全整数。 */
function count(value, label) {
  if (!Number.isSafeInteger(value) || value < 0) throw new Error(label + ' 必须是非负安全整数')
  return value
}

/**
 * 校验代际内相对路径并切成段;任何越界形态都拒绝。
 * @param {unknown} value - 待校验路径。
 * @param {string} label - 字段名。
 * @returns {string[]} POSIX 路径段。
 */
function relativePath(value, label) {
  const path = text(value, label)
  if (path.startsWith('/') || path.includes('\\')) throw new Error(label + ' 必须是代际内相对路径')
  const parts = path.split('/')
  for (const part of parts) {
    if (!part || part === '.' || part === '..') throw new Error(label + ' 含空段或点段')
  }
  return parts
}

/**
 * 可选路径:缺省与 null 读成 null,出现的值仍按代际内相对路径校验。
 * @param {unknown} value - 待校验值。
 * @param {string} label - 字段名。
 * @returns {string|null} POSIX 相对路径;没有文件时 null。
 */
function optionalPath(value, label) {
  if (value === undefined || value === null) return null
  return relativePath(value, label).join('/')
}

/**
 * 可选的字节数:缺省与 null 读成 null,出现的值必须是非负安全整数。
 * @param {unknown} value - 待校验值。
 * @param {string} label - 字段名。
 * @returns {number|null} 字节数。
 */
function optionalSize(value, label) {
  if (value === undefined || value === null) return null
  return count(value, label)
}

/** @param {object} input - 已解析目录。 @param {string} label - 字段名。 @returns {{asset_version: string, catalog_hash: string}} 白名单来源。 */
function sourceOf(input, label = 'source') {
  const source = record(input, label)
  const catalogHash = text(source.catalog_hash, label + '.catalog_hash')
  if (!/^[a-f0-9]{64}$/u.test(catalogHash)) throw new Error(label + '.catalog_hash 必须是 SHA-256')
  return { asset_version: text(source.asset_version, label + '.asset_version'), catalog_hash: catalogHash }
}

/**
 * @param {unknown} value - 待校验值。
 * @param {string} label - 字段名。
 * @returns {object} 角色声明。
 */
function characterOf(value, label) {
  const item = record(value, label)
  const sceneCount = count(item.scene_count, label + '.scene_count')
  return {
    key: text(item.key, label + '.key'),
    name: text(item.name, label + '.name'),
    order: count(item.order, label + '.order'),
    scene_count: sceneCount,
  }
}

/**
 * @param {unknown} value - 待校验值。
 * @param {string} label - 字段名。
 * @returns {{id: string, family: string|null, file: string|null}} 语音引用。
 */
function voiceOf(value, label) {
  const item = record(value, label)
  const family = item.family === undefined || item.family === null ? null : text(item.family, label + '.family')
  if (family !== null && !VOICE_FAMILIES.includes(family)) throw new Error(label + '.family 未知: ' + family)
  const file = item.file === undefined || item.file === null ? null : relativePath(item.file, label + '.file').join('/')
  return { id: text(item.id, label + '.id'), family, file }
}

/**
 * @param {unknown} value - 待校验值。
 * @param {string} label - 字段名。
 * @returns {Array} 片段列表(升序、序号唯一、1..MAX_SEGMENT);尚未取回时可以为空。
 */
function segmentsOf(value, label) {
  const seen = new Set()
  const segments = list(value, label).map((raw, index) => {
    const item = record(raw, `${label}[${index}]`)
    const n = count(item.n, `${label}[${index}].n`)
    if (n < 1 || n > MAX_SEGMENT) throw new Error(`${label}[${index}].n 超出 1..${MAX_SEGMENT}`)
    if (seen.has(n)) throw new Error(label + ' 片段序号重复: ' + n)
    seen.add(n)
    return { n, file: relativePath(item.file, `${label}[${index}].file`).join('/') }
  })
  segments.sort((left, right) => left.n - right.n)
  return segments
}

/**
 * @param {unknown} value - 待校验值。
 * @param {string} label - 字段名。
 * @param {Set<number>} present - 已有片段序号。
 * @returns {number[]} 缺失片段序号(升序)。
 */
function missingOf(value, label, present) {
  const missing = list(value, label).map((raw, index) => {
    const n = count(raw, `${label}[${index}]`)
    if (n < 1 || n > MAX_SEGMENT) throw new Error(`${label}[${index}] 超出 1..${MAX_SEGMENT}`)
    if (present.has(n)) throw new Error(`${label} 与已有片段冲突: ${n}`)
    return n
  })
  if (new Set(missing).size !== missing.length) throw new Error(label + ' 有重复项')
  return [...missing].sort((left, right) => left - right)
}

/**
 * @param {unknown} value - 待校验值。
 * @param {string} label - 字段名。
 * @param {Set<string>} characters - 已声明角色键。
 * @returns {object} 场景条目。
 */
function sceneOf(value, label, characters) {
  const item = record(value, label)
  const character = text(item.character, label + '.character')
  if (!characters.has(character)) throw new Error(label + '.character 未在角色表里声明: ' + character)
  const segments = segmentsOf(item.segments, label + '.segments')
  const present = new Set(segments.map((segment) => segment.n))
  const archiveIndex = count(item.archive_index, label + '.archive_index')
  const archiveTotal = count(item.archive_total, label + '.archive_total')
  if (archiveIndex < 1 || archiveTotal < 1 || archiveIndex > archiveTotal) {
    throw new Error(label + ' 档案序号不合法: ' + archiveIndex + '/' + archiveTotal)
  }
  const scene = {
    id: text(item.id, label + '.id'),
    character,
    title: text(item.title, label + '.title'),
    situation: optionalText(item.situation, label + '.situation'),
    logline: optionalText(item.logline, label + '.logline'),
    act: optionalText(item.act, label + '.act'),
    finish: optionalText(item.finish, label + '.finish'),
    segments,
    missing_segments: missingOf(item.missing_segments, label + '.missing_segments', present),
    thumb: item.thumb === undefined || item.thumb === null ? null : relativePath(item.thumb, label + '.thumb').join('/'),
    icon: item.icon === undefined || item.icon === null ? null : relativePath(item.icon, label + '.icon').join('/'),
    voice1: item.voice1 === undefined || item.voice1 === null ? null : voiceOf(item.voice1, label + '.voice1'),
    voice2: item.voice2 === undefined || item.voice2 === null ? null : voiceOf(item.voice2, label + '.voice2'),
    archive_index: archiveIndex,
    archive_total: archiveTotal,
  }
  return scene
}

/**
 * @param {unknown} value - 待校验值。
 * @param {string} label - 字段名。
 * @returns {{id: string, character: string|null, full: string|null, thumb: string|null, bytes: number|null, thumb_bytes: number|null}} 卡片条目。
 */
function cardOf(value, label) {
  const item = record(value, label)
  const full = optionalPath(item.full, label + '.full')
  const thumb = optionalPath(item.thumb, label + '.thumb')
  // 两种图都没有的条目没有任何可显示内容,当作坏目录拒绝。
  if (!full && !thumb) throw new Error(label + ' 的原图与缩略图至少要有一张')
  return {
    id: text(item.id, label + '.id'),
    character: optionalText(item.character, label + '.character'),
    full,
    thumb,
    bytes: optionalSize(item.bytes, label + '.bytes'),
    thumb_bytes: optionalSize(item.thumb_bytes, label + '.thumb_bytes'),
  }
}

/**
 * @param {unknown} value - 待校验值。
 * @param {string} label - 字段名。
 * @returns {{id: string, card: string, character: string|null, full: string|null, thumb: string|null, bytes: number|null, thumb_bytes: number|null}} スチル条目。
 */
function photoOf(value, label) {
  const item = record(value, label)
  const id = text(item.id, label + '.id')
  if (!/^[0-9]{10,12}$/u.test(id)) throw new Error(label + '.id 必须是 10–12 位数字')
  const card = text(item.card, label + '.card')
  if (!/^[0-9]{9}$/u.test(card)) throw new Error(label + '.card 必须是 9 位数字')
  // スチル按前 9 位挂回所属卡片;不一致说明派生目录的口径已经坏了。
  if (!id.startsWith(card)) throw new Error(label + '.card 必须是 id 的前 9 位')
  const character = item.character === undefined || item.character === null
    ? null
    : text(item.character, label + '.character')
  const full = optionalPath(item.full, label + '.full')
  const thumb = optionalPath(item.thumb, label + '.thumb')
  // 与卡片同口径:两种图都没有的条目没有任何可显示内容。
  if (!full && !thumb) throw new Error(label + ' 的原图与缩略图至少要有一张')
  return {
    id,
    card,
    character,
    full,
    thumb,
    bytes: optionalSize(item.bytes, label + '.bytes'),
    thumb_bytes: optionalSize(item.thumb_bytes, label + '.thumb_bytes'),
  }
}

/**
 * @param {unknown} value - 待校验值。
 * @param {string} label - 字段名。
 * @returns {object} 统计块(只保留已声明字段)。
 */
function totalsOf(value, label) {
  const item = record(value, label)
  const totals = {}
  for (const field of TOTALS_FIELDS) totals[field] = count(item[field], `${label}.${field}`)
  for (const field of TOTALS_OPTIONAL_FIELDS) {
    const raw = item[field]
    totals[field] = raw === undefined || raw === null ? 0 : count(raw, `${label}.${field}`)
  }
  return totals
}

/**
 * 校验目录文档;身份或形状不符时抛错,绝不把坏目录降级成空目录。
 * @param {unknown} doc - `catalog.json` 解析结果。
 * @param {{generation: string, source: object}} expected - 激活代际的坐标与来源。
 * @returns {object} 白名单目录。
 */
export function parseCatalog(doc, expected) {
  const input = record(doc, '场景目录')
  const identity = record(expected, '目录期望身份')
  if (input.schema !== SCHEMA) throw new Error('场景目录格式不兼容: schema=' + input.schema)
  if (input.game !== GAME) throw new Error('场景目录不是 ' + GAME + ': ' + input.game)
  const generation = text(identity.generation, 'expected.generation')
  if (input.generation !== generation) throw new Error('场景目录代际不一致')
  const source = sourceOf(input.source, '场景目录.source')
  const expectedSource = sourceOf(identity.source, 'expected.source')
  if (source.asset_version !== expectedSource.asset_version || source.catalog_hash !== expectedSource.catalog_hash) {
    throw new Error('场景目录来源身份与代际索引不一致')
  }
  const sourceMode = text(input.source_mode, '场景目录.source_mode')
  if (!SOURCE_MODES.includes(sourceMode)) throw new Error('场景目录来源模式未知: ' + sourceMode)
  if (input.order !== ORDER) throw new Error('场景目录排序口径不是档案顺序: ' + input.order)

  const characters = list(input.characters, '场景目录.characters').map((raw, index) => (
    characterOf(raw, `characters[${index}]`)
  ))
  if (!characters.length) throw new Error('场景目录没有任何角色')
  const keys = new Set()
  for (const character of characters) {
    if (keys.has(character.key)) throw new Error('角色重复: ' + character.key)
    keys.add(character.key)
  }

  const scenes = list(input.scenes, '场景目录.scenes').map((raw, index) => (
    sceneOf(raw, `scenes[${index}]`, keys)
  ))
  // 只导入卡片或スチル的库没有场景,属于合法形态;角色仍必须非空。

  // 卡片索引是 schema 1 的加法字段:旧目录没有 `cards` 时读成空数组,页面整块隐藏。
  const cards = input.cards === undefined || input.cards === null
    ? []
    : list(input.cards, '场景目录.cards').map((raw, index) => cardOf(raw, `cards[${index}]`))

  // スチル同样是加法字段;条目自身的编号必须唯一,重复会让查看器的定位失去意义。
  const photoIds = new Set()
  const photos = input.photos === undefined || input.photos === null
    ? []
    : list(input.photos, '场景目录.photos').map((raw, index) => {
      const photo = photoOf(raw, `photos[${index}]`)
      if (photoIds.has(photo.id)) throw new Error(`photos[${index}] 的 id 与前面的スチル重复: ${photo.id}`)
      photoIds.add(photo.id)
      return photo
    })

  // 组内档案序号必须是 1..N 且不重复 —— 缺号意味着派生目录与页面口径不一致。
  const grouped = new Map(characters.map((character) => [character.key, []]))
  for (const scene of scenes) grouped.get(scene.character).push(scene)
  for (const character of characters) {
    const owned = grouped.get(character.key)
    if (owned.length !== character.scene_count) {
      throw new Error(`角色 ${character.key} 声明 ${character.scene_count} 段,目录里有 ${owned.length} 段`)
    }
    const indexes = owned.map((scene) => scene.archive_index).sort((left, right) => left - right)
    indexes.forEach((value, position) => {
      if (value !== position + 1) throw new Error(`角色 ${character.key} 的档案序号不连续`)
    })
    for (const scene of owned) {
      if (scene.archive_total !== owned.length) throw new Error(`场景 ${scene.id} 的 archive_total 与角色段数不符`)
    }
  }

  return {
    schema: SCHEMA,
    game: GAME,
    generation,
    source,
    source_mode: sourceMode,
    order: ORDER,
    characters,
    scenes,
    cards,
    photos,
    totals: totalsOf(input.totals, '场景目录.totals'),
  }
}

/**
 * 按角色分组,组内按档案序号排序;角色顺序取目录声明。
 * @param {object} catalog - 已校验目录。
 * @returns {Array<{character: object, scenes: object[]}>} 分组。
 */
export function groupScenes(catalog) {
  const input = record(catalog, '场景目录')
  const groups = list(input.characters, 'characters').map((character) => ({ character, scenes: [] }))
  const byKey = new Map(groups.map((group) => [group.character.key, group]))
  for (const scene of list(input.scenes, 'scenes')) {
    const group = byKey.get(scene.character)
    if (!group) throw new Error('场景角色未分组: ' + scene.character)
    group.scenes.push(scene)
  }
  for (const group of groups) group.scenes.sort((left, right) => left.archive_index - right.archive_index)
  return groups
}

/**
 * 按角色筛选卡片索引;`characterKey` 为 null 时给出全部,顺序与目录一致。
 * @param {object} catalog - 已校验目录。
 * @param {string|null} [characterKey=null] - 角色键;null 表示不过滤。
 * @returns {object[]} 卡片列表(不排序)。
 */
export function groupCards(catalog, characterKey = null) {
  const input = record(catalog, '场景目录')
  const cards = list(input.cards, 'cards')
  if (characterKey === null || characterKey === undefined) return cards.slice()
  return cards.filter((card) => card?.character === characterKey)
}

/**
 * 按角色筛选スチル;`characterKey` 为 null 时给出全部。
 *
 * 顺序沿用目录顺序。库里按图 ID 排过序,同一张卡的差分因此落在一起;这里不再
 * 排序,免得把分组顺序打乱。
 *
 * @param {object} catalog - 已校验目录。
 * @param {string|null} [characterKey=null] - 角色键;null 表示不过滤。
 * @returns {object[]} スチル列表(不排序)。
 */
export function groupPhotos(catalog, characterKey = null) {
  const input = record(catalog, '场景目录')
  const photos = list(input.photos, 'photos')
  if (characterKey === null || characterKey === undefined) return photos.slice()
  return photos.filter((photo) => photo?.character === characterKey)
}

/**
 * 按角色顺序与档案顺序,找当前场景之后的下一个可播放场景。
 *
 * 可播放指至少有一个视频片段;没有片段的场景只可能是坏目录,这里跳过而不是
 * 预取它。到末尾返回 null,不绕回开头。预取只关心片段与封面,不判断语音。
 *
 * @param {object} catalog - 已校验目录。
 * @param {string|object} current - 当前场景或其 id。
 * @returns {object|null} 下一个场景;没有时返回 null。
 */
export function nextPlayableScene(catalog, current) {
  const id = typeof current === 'string' ? current : current?.id
  if (!id) return null
  const scenes = groupScenes(catalog).flatMap((group) => group.scenes)
  const index = scenes.findIndex((scene) => scene.id === id)
  if (index < 0) return null
  for (let cursor = index + 1; cursor < scenes.length; cursor += 1) {
    const scene = scenes[cursor]
    if (Array.isArray(scene.segments) && scene.segments.length) return scene
  }
  return null
}

/** @param {unknown} value - 待校验值。 @param {string} label - 字段名。 @returns {string} 单段路径文本。 */
function segment(value, label) {
  const part = text(value, label)
  if (part === '.' || part === '..' || /[/\\]/u.test(part)) throw new Error(label + ' 不合法')
  return part
}

/** @param {string} libraryRoot - 同源库根路径。 @returns {string} 去掉尾斜杠的库根。 */
function rootBase(libraryRoot) {
  return normalizeLibraryRoot(libraryRoot).replace(/\/$/u, '')
}

/**
 * 当前派生目录地址;代际身份在目录正文中校验,不进入 URL。
 * @param {string} libraryRoot - 同源库根路径。
 * @param {string} generation - 代际 id。
 * @returns {string} `/lib/derived/aoharu/catalog.json`。
 */
export function catalogUrl(libraryRoot, generation) {
  segment(generation)
  return `${rootBase(libraryRoot)}/derived/${GAME}/catalog.json`
}

/**
 * 当前游戏的稳定素材根。
 * @param {string} libraryRoot - 同源库根路径。
 * @returns {string} 无尾斜杠的游戏素材根。
 */
export function gameAssetBase(libraryRoot) {
  return `${rootBase(libraryRoot)}/${GAME}`
}

/**
 * 把代际内相对路径拼成同源地址。
 * @param {string} assetBase - 代际资源根。
 * @param {string} path - 相对路径(目录里已校验)。
 * @returns {string} 按段编码的同源地址。
 */
export function assetUrl(assetBase, path) {
  const parts = relativePath(path, 'asset_path')
  return String(assetBase).replace(/\/$/u, '') + '/' + parts.map(encodeURIComponent).join('/')
}

/**
 * 场景片段的播放地址,按序号升序。
 * @param {string} assetBase - 代际资源根。
 * @param {object} scene - 已校验场景。
 * @returns {Array<{n: number, url: string}>} 片段地址。
 */
export function sceneSegmentUrls(assetBase, scene) {
  const item = record(scene, 'scene')
  return list(item.segments, 'scene.segments')
    .map((segment) => ({ n: segment.n, url: assetUrl(assetBase, segment.file) }))
    .sort((left, right) => left.n - right.n)
}

/**
 * 语音按钮状态;缺文件时 `playable=false` 且说明原因。
 * @param {string} assetBase - 代际资源根。
 * @param {object} scene - 已校验场景。
 * @param {1|2} slot - 第几段语音。
 * @returns {{label: string, id: string|null, family: string|null, playable: boolean, url: string|null, reason: string|null}} 按钮状态。
 */
export function voiceButton(assetBase, scene, slot) {
  const label = slot === 2 ? 'VOICE2' : 'VOICE1'
  const ref = slot === 2 ? scene.voice2 : scene.voice1
  if (!ref) return { label, id: null, family: null, playable: false, url: null, reason: '场景未标注这一段语音' }
  if (!ref.file) return { label, id: ref.id, family: ref.family, playable: false, url: null, reason: '本代际没有这份语音' }
  return { label, id: ref.id, family: ref.family, playable: true, url: assetUrl(assetBase, ref.file), reason: null }
}

/**
 * 场景封面地址;没有封面时返回 null(页面显示占位)。
 * @param {string} assetBase - 代际资源根。
 * @param {object} scene - 已校验场景。
 * @returns {string|null} 图片地址。
 */
export function sceneThumbUrl(assetBase, scene) {
  return scene.thumb ? assetUrl(assetBase, scene.thumb) : null
}

/**
 * 卡片原图地址;没有原图时返回 null(页面退回缩略图)。
 * @param {string} assetBase - 代际资源根。
 * @param {object} card - 已校验卡片。
 * @returns {string|null} 图片地址。
 */
export function cardFullUrl(assetBase, card) {
  const item = record(card, 'card')
  return item.full ? assetUrl(assetBase, item.full) : null
}

/**
 * 卡片缩略图地址;没有缩略图时返回 null(页面退回原图)。
 * @param {string} assetBase - 代际资源根。
 * @param {object} card - 已校验卡片。
 * @returns {string|null} 图片地址。
 */
export function cardThumbUrl(assetBase, card) {
  const item = record(card, 'card')
  return item.thumb ? assetUrl(assetBase, item.thumb) : null
}

/**
 * スチル原图地址;没有原图时返回 null(页面退回缩略图)。
 * @param {string} assetBase - 代际资源根。
 * @param {object} photo - 已校验スチル。
 * @returns {string|null} 图片地址。
 */
export function photoFullUrl(assetBase, photo) {
  const item = record(photo, 'photo')
  return item.full ? assetUrl(assetBase, item.full) : null
}

/**
 * スチル缩略图地址;没有缩略图时返回 null(页面退回原图)。
 * @param {string} assetBase - 代际资源根。
 * @param {object} photo - 已校验スチル。
 * @returns {string|null} 图片地址。
 */
export function photoThumbUrl(assetBase, photo) {
  const item = record(photo, 'photo')
  return item.thumb ? assetUrl(assetBase, item.thumb) : null
}

/**
 * 档案序号文案(明确是档案顺序,不是解锁顺序)。
 * @param {object} scene - 已校验场景。
 * @returns {string} 例如 `档案 3 / 28`。
 */
export function archiveLabel(scene) {
  return `档案 ${scene.archive_index} / ${scene.archive_total}`
}

/**
 * 缺段提示;不缺时为 null。
 * @param {object} scene - 已校验场景。
 * @returns {string|null} 例如 `缺第 2 段`。
 */
export function missingLabel(scene) {
  const missing = scene.missing_segments ?? []
  return missing.length ? '缺第 ' + missing.join('、') + ' 段' : null
}

/**
 * @param {object} scene - 已校验场景。
 * @returns {string} 情境文本;未记录时给出明确文案而不是空白。
 */
export function situationText(scene) {
  return scene.situation || '情境未记录'
}

/**
 * 从已解析的 manifest 里定位 Aoharu 的激活代际。
 * @param {object} manifest - `parseManifest` 的结果。
 * @returns {object|null} 激活记录;没有时返回 null。
 */
export function findAoharuGeneration(manifest) {
  const input = record(manifest, 'manifest')
  const games = list(input.games, 'manifest.games')
  return games.find((game) => game?.id === GAME) ?? null
}

/**
 * 读取并校验场景目录。
 * @param {{libraryRoot: string, generation: string, source: object, fetchImpl?: typeof fetch}} options - 坐标与可注入 fetch。
 * @returns {Promise<object>} 已校验目录。
 */
export async function loadAoharuCatalog({ libraryRoot, generation, source, fetchImpl }) {
  const doc = await fetchJson(catalogUrl(libraryRoot, generation), { fetchImpl })
  return parseCatalog(doc, { generation, source })
}
