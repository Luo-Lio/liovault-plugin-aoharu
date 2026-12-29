import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import {
  GAME,
  archiveLabel,
  assetUrl,
  cardFullUrl,
  cardThumbUrl,
  catalogUrl,
  findAoharuGeneration,
  gameAssetBase,
  groupCards,
  groupPhotos,
  groupScenes,
  loadAoharuCatalog,
  missingLabel,
  nextPlayableScene,
  parseCatalog,
  photoFullUrl,
  photoThumbUrl,
  sceneSegmentUrls,
  sceneThumbUrl,
  situationText,
  voiceButton,
} from '../../viewer/app/games/aoharu/aoharu-catalog.js'
import {
  batchCategoryAvailable,
  PLAY_MODES,
  PLAY_MODE_KEY,
  PRELOAD_KEY,
  nextSceneId,
  photoFilterOptions,
  photoMetaText,
  prefetchSceneMedia,
  prefetchUrls,
  readPlayMode,
  readPreloadEnabled,
  writePlayMode,
  writePreloadEnabled,
  shouldSkipPreload,
} from '../../viewer/app/games/aoharu/page.js'
import { res } from './helpers.mjs'

const SOURCE = { asset_version: 'appv110', catalog_hash: 'a'.repeat(64) }
const HTML = readFileSync(new URL('../../viewer/app/games/aoharu/index.html', import.meta.url), 'utf8')
const CSS = readFileSync(new URL('../../viewer/app/games/aoharu/page.css', import.meta.url), 'utf8')
const JS = readFileSync(new URL('../../viewer/app/games/aoharu/page.js', import.meta.url), 'utf8')

/** @returns {object} 一条形状完整的场景。 */
function sceneDoc(overrides = {}) {
  return {
    id: '1001100171',
    character: 'yui',
    title: '学校の屋上・黄昏時',
    situation: '学校の屋上・黄昏時・晴れ・制服(春)',
    logline: '放課後、屋上で。',
    act: '騎乗位で挿入',
    finish: 'おなかに射精する',
    segments: [
      { n: 1, file: 'assets/anim/aa/1.mp4' },
      { n: 2, file: 'assets/anim/aa/2.mp4' },
      { n: 3, file: 'assets/anim/aa/3.mp4' },
    ],
    missing_segments: [],
    thumb: 'assets/icon/aa/thumb.png',
    icon: 'assets/icon/aa/icon.png',
    voice1: { id: '30014102', family: 'adult', file: 'assets/voice/aa/30014102.m4a' },
    voice2: { id: '30014103', family: null, file: null },
    archive_index: 1,
    archive_total: 2,
    ...overrides,
  }
}

/** @returns {object} 一条形状完整的卡片。 */
function cardDoc(overrides = {}) {
  return {
    id: '100110010',
    character: 'yui',
    full: 'assets/icon/aa/100110010.png',
    thumb: 'assets/icon/aa/100110010.png',
    bytes: 1040252,
    thumb_bytes: 55240,
    ...overrides,
  }
}

/** @returns {object} 一条形状完整的剧照。 */
function photoDoc(overrides = {}) {
  return {
    id: '1001100101',
    card: '100110010',
    character: 'yui',
    full: 'assets/icon/aa/1001100101.png',
    thumb: 'assets/icon/ab/1001100101.png',
    bytes: 1889804,
    thumb_bytes: 41000,
    ...overrides,
  }
}

/** @returns {object} 一份身份与形状都合法的场景目录。 */
function catalogDoc(overrides = {}) {
  const second = sceneDoc({
    id: '1001100172',
    archive_index: 2,
    segments: [{ n: 1, file: 'assets/anim/bb/1.mp4' }],
    missing_segments: [2, 3],
    thumb: null,
    icon: null,
    voice1: null,
    voice2: null,
    situation: null,
    logline: null,
    act: null,
    finish: null,
  })
  const rio = sceneDoc({
    id: '1002100171',
    character: 'rio',
    archive_index: 1,
    archive_total: 1,
    thumb: null,
    voice1: { id: '30024102', family: 'normal', file: 'assets/voice/cc/30024102.m4a' },
    voice2: null,
  })
  return {
    schema: 1,
    game: GAME,
    generation: 'g0001',
    source: { ...SOURCE },
    source_mode: 'offline_snapshot',
    order: 'archive',
    characters: [
      { key: 'yui', name: '春花 ユイ', order: 1, scene_count: 2 },
      { key: 'rio', name: '秋倉 リオ', order: 2, scene_count: 1 },
    ],
    scenes: [sceneDoc(), second, rio],
    cards: [
      cardDoc(),
      cardDoc({
        id: '100110011',
        full: null,
        thumb: 'assets/icon/bb/100110011.png',
        bytes: null,
        thumb_bytes: 4132,
      }),
      cardDoc({
        id: '100210010',
        character: 'rio',
        full: 'assets/icon/cc/100210010.png',
        thumb: null,
        thumb_bytes: null,
      }),
      cardDoc({
        id: '100310010',
        character: null,
        full: 'assets/icon/dd/100310010.png',
        thumb: 'assets/icon/dd/100310010.png',
        bytes: 51200,
        thumb_bytes: 51200,
      }),
    ],
    photos: [
      photoDoc(),
      photoDoc({ id: '1001100102', full: null, bytes: null }),
      photoDoc({
        id: '100210010001',
        card: '100210010',
        character: 'rio',
        full: 'assets/icon/cc/100210010001.png',
        thumb: null,
        thumb_bytes: null,
      }),
      photoDoc({
        id: '1800900101',
        card: '180090010',
        character: null,
        full: 'assets/icon/dd/1800900101.png',
        thumb: 'assets/icon/de/1800900101.png',
      }),
    ],
    totals: {
      characters: 2,
      scenes: 3,
      segments: 7,
      voices: 3,
      voices_resolved: 2,
      scenes_missing_segments: 1,
      scenes_missing_thumb: 2,
      scenes_missing_icon: 2,
      cards: 4,
      cards_missing_thumb: 1,
      photos: 4,
      photos_missing_thumb: 1,
    },
    ...overrides,
  }
}

/** @returns {object} 期望坐标。 */
function expected() {
  return { generation: 'g0001', source: { ...SOURCE } }
}

/** @param {object} doc - 原始目录。 @returns {object} 深拷贝，便于逐例改坏。 */
function copy(doc) {
  return JSON.parse(JSON.stringify(doc))
}

/** @returns {{values: Map<string, string>, getItem: (key: string) => string|null, setItem: (key: string, value: string) => void}} 内存存储。 */
function memoryStorage() {
  const values = new Map()
  return {
    values,
    getItem(key) { return values.get(key) ?? null },
    setItem(key, value) { values.set(key, String(value)) },
  }
}

/** @param {string} [body='media'] - 正文。 @param {number} [status=200] - HTTP 状态。 @returns {object} 带 blob() 的媒体响应。 */
function mediaRes(body = 'media', status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    blob: async () => new Blob([body], { type: 'video/mp4' }),
  }
}

test('合法目录通过校验并保留播放所需字段', () => {
  const catalog = parseCatalog(catalogDoc(), expected())
  assert.equal(catalog.game, 'aoharu')
  assert.equal(catalog.generation, 'g0001')
  assert.equal(catalog.order, 'archive')
  assert.equal(catalog.source_mode, 'offline_snapshot')
  assert.equal(catalog.scenes.length, 3)
  assert.deepEqual(catalog.scenes[0].segments.map((segment) => segment.n), [1, 2, 3])
  assert.deepEqual(catalog.totals, catalogDoc().totals)
})

test('四段场景按目录原样通过且不把第四段判成越界', () => {
  const doc = catalogDoc()
  doc.scenes[0].segments.push({ n: 4, file: 'assets/anim/aa/4.mp4' })
  const parsed = parseCatalog(doc, expected())
  assert.deepEqual(parsed.scenes[0].segments.map((segment) => segment.n), [1, 2, 3, 4])
  assert.deepEqual(parsed.scenes[0].missing_segments, [])
})

test('身份不符的目录一律拒绝', () => {
  const cases = [
    [{ game: 'dotabyss' }, /不是 aoharu/u],
    [{ schema: 2 }, /格式不兼容/u],
    [{ generation: 'g0002' }, /代际不一致/u],
    [{ source: { ...SOURCE, catalog_hash: 'b'.repeat(64) } }, /来源身份/u],
    [{ source: { asset_version: 'appv110', catalog_hash: 'not-a-sha' } }, /SHA-256/u],
    [{ source_mode: 'downloaded' }, /来源模式未知/u],
    [{ order: 'unlock' }, /排序口径/u],
  ]
  for (const [patch, pattern] of cases) {
    assert.throws(() => parseCatalog(catalogDoc(patch), expected()), pattern)
  }
})

test('目录身份错误不向用户暴露代际编号', () => {
  assert.throws(
    () => parseCatalog(catalogDoc({ generation: 'g0002' }), expected()),
    (error) => /代际不一致/u.test(error.message) && !error.message.includes('g0002'),
  )
})

test('场景形状越界时失败关闭', () => {
  const unknownCharacter = catalogDoc()
  unknownCharacter.scenes[0].character = 'ghost'
  assert.throws(() => parseCatalog(unknownCharacter, expected()), /未在角色表里声明/u)

  const duplicateIndex = catalogDoc()
  duplicateIndex.scenes[1].archive_index = 1
  assert.throws(() => parseCatalog(duplicateIndex, expected()), /档案序号不连续/u)

  const wrongTotal = catalogDoc()
  wrongTotal.scenes[0].archive_total = 9
  assert.throws(() => parseCatalog(wrongTotal, expected()), /archive_total/u)

  const overlap = catalogDoc()
  overlap.scenes[0].missing_segments = [1]
  assert.throws(() => parseCatalog(overlap, expected()), /与已有片段冲突/u)

  const outOfRange = catalogDoc()
  outOfRange.scenes[0].segments = [{ n: 17, file: 'assets/anim/aa/17.mp4' }]
  assert.throws(() => parseCatalog(outOfRange, expected()), /超出 1\.\.16/u)

  const duplicateSegment = catalogDoc()
  duplicateSegment.scenes[0].segments = [
    { n: 1, file: 'assets/anim/aa/1.mp4' },
    { n: 1, file: 'assets/anim/aa/1b.mp4' },
  ]
  assert.throws(() => parseCatalog(duplicateSegment, expected()), /片段序号重复/u)

  const noSegments = catalogDoc()
  noSegments.scenes[0].segments = []
  noSegments.scenes[0].missing_segments = [1, 2, 3]
  assert.deepEqual(parseCatalog(noSegments, expected()).scenes[0].segments, [])

  const traversal = catalogDoc()
  traversal.scenes[0].segments[0].file = '../secret.mp4'
  assert.throws(() => parseCatalog(traversal, expected()), /空段或点段/u)

  const absolute = catalogDoc()
  absolute.scenes[0].thumb = '/etc/passwd'
  assert.throws(() => parseCatalog(absolute, expected()), /相对路径/u)

  const backslash = catalogDoc()
  backslash.scenes[0].icon = 'assets\\icon.png'
  assert.throws(() => parseCatalog(backslash, expected()), /相对路径/u)

  const unknownFamily = catalogDoc()
  unknownFamily.scenes[0].voice1.family = 'other'
  assert.throws(() => parseCatalog(unknownFamily, expected()), /family 未知/u)

  const noCharacters = catalogDoc()
  noCharacters.characters = []
  noCharacters.scenes = []
  assert.throws(() => parseCatalog(noCharacters, expected()), /没有任何角色/u)

  assert.throws(
    () => parseCatalog(catalogDoc(), { generation: 'g0001', source: { asset_version: 'appv110' } }),
    /catalog_hash/u,
  )
})

test('未取回视频的元数据场景与零场景角色都可解析', () => {
  const doc = catalogDoc({
    characters: [
      { key: 'yui', name: '春花 ユイ', order: 1, scene_count: 1 },
      { key: 'rio', name: '秋倉 リオ', order: 2, scene_count: 0 },
    ],
    scenes: [sceneDoc({
      segments: [],
      missing_segments: [1, 2, 3],
      archive_index: 1,
      archive_total: 1,
    })],
    totals: {
      characters: 2,
      scenes: 1,
      segments: 0,
      voices: 2,
      voices_resolved: 1,
      scenes_missing_segments: 1,
      scenes_missing_thumb: 0,
      scenes_missing_icon: 0,
      cards: 4,
      cards_missing_thumb: 1,
      photos: 4,
      photos_missing_thumb: 1,
    },
  })
  const parsed = parseCatalog(doc, expected())
  assert.deepEqual(parsed.scenes[0].segments, [])
  assert.deepEqual(parsed.scenes[0].missing_segments, [1, 2, 3])
  assert.deepEqual(groupScenes(parsed).map((group) => group.scenes.length), [1, 0])
})

test('按角色分组并保持组内档案序号', () => {
  const catalog = parseCatalog(catalogDoc(), expected())
  const groups = groupScenes(catalog)
  assert.deepEqual(groups.map((group) => group.character.key), ['yui', 'rio'])
  assert.deepEqual(groups[0].scenes.map((scene) => scene.id), ['1001100171', '1001100172'])
  assert.deepEqual(groups[0].scenes.map((scene) => scene.archive_index), [1, 2])
  assert.deepEqual(groups[1].scenes.map((scene) => scene.id), ['1002100171'])
})

test('只导入卡片与剧照:scenes 为空仍可解析,分组不抛错', () => {
  const doc = catalogDoc({
    characters: [
      { key: 'yui', name: '春花 ユイ', order: 1, scene_count: 0 },
      { key: 'rio', name: '秋倉 リオ', order: 2, scene_count: 0 },
    ],
    scenes: [],
    totals: {
      characters: 2,
      scenes: 0,
      segments: 0,
      voices: 0,
      voices_resolved: 0,
      scenes_missing_segments: 0,
      scenes_missing_thumb: 0,
      scenes_missing_icon: 0,
      cards: 4,
      cards_missing_thumb: 1,
      photos: 4,
      photos_missing_thumb: 1,
    },
  })
  const catalog = parseCatalog(doc, expected())
  assert.deepEqual(catalog.scenes, [])
  assert.equal(catalog.cards.length, 4)
  assert.equal(catalog.photos.length, 4)
  const groups = groupScenes(catalog)
  assert.deepEqual(groups.map((group) => group.character.key), ['yui', 'rio'])
  assert.deepEqual(groups.map((group) => group.scenes.length), [0, 0])
})

test('片段地址按序号排列并按段编码', () => {
  const scene = parseCatalog(catalogDoc(), expected()).scenes[0]
  const urls = sceneSegmentUrls('/lib/aoharu', {
    ...scene,
    segments: [
      { n: 3, file: 'assets/anim/aa/3.mp4' },
      { n: 1, file: 'assets/anim/aa/1.mp4' },
      { n: 2, file: 'assets/anim/aa/2.mp4' },
    ],
  })
  assert.deepEqual(urls.map((item) => item.n), [1, 2, 3])
  assert.equal(urls[0].url, '/lib/aoharu/assets/anim/aa/1.mp4')
  assert.equal(
    assetUrl('/lib/aoharu', 'assets/anim/a b/1.mp4'),
    '/lib/aoharu/assets/anim/a%20b/1.mp4',
  )
  assert.throws(() => assetUrl('/lib', '../x'), /空段或点段/u)
  assert.throws(() => assetUrl('/lib', '/abs'), /相对路径/u)
})

test('语音按钮:有文件可播,缺文件禁用并给出原因', () => {
  const scene = parseCatalog(catalogDoc(), expected()).scenes[0]
  const adult = voiceButton('/lib/aoharu', scene, 1)
  assert.equal(adult.label, 'VOICE1')
  assert.equal(adult.playable, true)
  assert.equal(adult.family, 'adult')
  assert.equal(
    adult.url,
    '/lib/aoharu/assets/voice/aa/30014102.m4a',
  )

  const missing = voiceButton('/lib/aoharu', scene, 2)
  assert.equal(missing.playable, false)
  assert.equal(missing.url, null)
  assert.equal(missing.reason, '本代际没有这份语音')

  const unlabeled = voiceButton('/lib/aoharu', catalog().scenes[1], 1)
  assert.equal(unlabeled.playable, false)
  assert.equal(unlabeled.reason, '场景未标注这一段语音')
})

/** @returns {object} 已校验目录,供个别用例复用。 */
function catalog() {
  return parseCatalog(catalogDoc(), expected())
}

test('封面、档案序号与缺段文案', () => {
  const scenes = catalog().scenes
  assert.equal(
    sceneThumbUrl('/lib/aoharu', scenes[0]),
    '/lib/aoharu/assets/icon/aa/thumb.png',
  )
  assert.equal(sceneThumbUrl('/lib/aoharu', scenes[1]), null)

  assert.equal(archiveLabel(scenes[0]), '档案 1 / 2')
  assert.equal(missingLabel(scenes[0]), null)
  assert.equal(missingLabel(scenes[1]), '缺第 2、3 段')
  assert.equal(situationText(scenes[0]), '学校の屋上・黄昏時・晴れ・制服(春)')
  assert.equal(situationText(scenes[1]), '情境未记录')
})

test('卡片目录:条目按目录顺序保留,统计读入新字段', () => {
  const parsed = catalog()
  assert.equal(parsed.cards.length, 4)
  assert.deepEqual(parsed.cards.map((card) => card.id), [
    '100110010', '100110011', '100210010', '100310010',
  ])
  assert.deepEqual(parsed.cards[0], {
    id: '100110010',
    character: 'yui',
    full: 'assets/icon/aa/100110010.png',
    thumb: 'assets/icon/aa/100110010.png',
    bytes: 1040252,
    thumb_bytes: 55240,
  })
  assert.equal(parsed.cards[1].full, null)
  assert.equal(parsed.cards[1].bytes, null)
  assert.equal(parsed.cards[1].thumb_bytes, 4132)
  assert.equal(parsed.cards[3].character, null)
  assert.equal(parsed.totals.cards, 4)
  assert.equal(parsed.totals.cards_missing_thumb, 1)
})

test('旧目录没有 cards 也能解析,统计按 0', () => {
  const doc = catalogDoc()
  delete doc.cards
  delete doc.totals.cards
  delete doc.totals.cards_missing_thumb
  const catalog = parseCatalog(doc, expected())
  assert.deepEqual(catalog.cards, [])
  assert.equal(catalog.totals.cards, 0)
  assert.equal(catalog.totals.cards_missing_thumb, 0)
  assert.deepEqual(groupCards(catalog, null), [])
  assert.deepEqual(groupCards(catalog, 'yui'), [])
})

test('卡片形状越界时失败关闭', () => {
  const noImage = catalogDoc()
  noImage.cards[0].full = null
  noImage.cards[0].thumb = null
  assert.throws(() => parseCatalog(noImage, expected()), /至少要有一张/u)

  const emptyId = catalogDoc()
  emptyId.cards[0].id = '  '
  assert.throws(() => parseCatalog(emptyId, expected()), /非空字符串/u)

  const traversal = catalogDoc()
  traversal.cards[0].full = '../secret.png'
  assert.throws(() => parseCatalog(traversal, expected()), /空段或点段/u)

  const absolute = catalogDoc()
  absolute.cards[0].thumb = '/etc/passwd'
  assert.throws(() => parseCatalog(absolute, expected()), /相对路径/u)

  const backslash = catalogDoc()
  backslash.cards[0].thumb = 'assets\\icon.png'
  assert.throws(() => parseCatalog(backslash, expected()), /相对路径/u)

  const negativeBytes = catalogDoc()
  negativeBytes.cards[0].bytes = -1
  assert.throws(() => parseCatalog(negativeBytes, expected()), /非负安全整数/u)

  const fractional = catalogDoc()
  fractional.cards[0].thumb_bytes = 1.5
  assert.throws(() => parseCatalog(fractional, expected()), /非负安全整数/u)

  const notArray = catalogDoc()
  notArray.cards = {}
  assert.throws(() => parseCatalog(notArray, expected()), /必须是数组/u)

  const badTotal = catalogDoc()
  badTotal.totals.cards = -1
  assert.throws(() => parseCatalog(badTotal, expected()), /非负安全整数/u)
})

test('卡片地址:有哪种给哪种,缺的返回 null', () => {
  const cards = catalog().cards
  assert.equal(cardThumbUrl('/lib/aoharu', cards[0]), '/lib/aoharu/assets/icon/aa/100110010.png')
  assert.equal(cardFullUrl('/lib/aoharu', cards[0]), '/lib/aoharu/assets/icon/aa/100110010.png')
  assert.equal(cardFullUrl('/lib/aoharu', cards[1]), null)
  assert.equal(cardThumbUrl('/lib/aoharu', cards[1]), '/lib/aoharu/assets/icon/bb/100110011.png')
  assert.equal(cardThumbUrl('/lib/aoharu', cards[2]), null)
  assert.equal(cardFullUrl('/lib/aoharu', cards[2]), '/lib/aoharu/assets/icon/cc/100210010.png')
})

test('卡片按角色过滤,保持目录顺序', () => {
  const parsed = catalog()
  assert.deepEqual(groupCards(parsed, null).map((card) => card.id), [
    '100110010', '100110011', '100210010', '100310010',
  ])
  assert.deepEqual(groupCards(parsed, 'yui').map((card) => card.id), ['100110010', '100110011'])
  assert.deepEqual(groupCards(parsed, 'rio').map((card) => card.id), ['100210010'])
  assert.deepEqual(groupCards(parsed, 'ghost'), [])
  // 未标注角色的卡片只出现在「全部」里。
  assert.deepEqual(groupCards(parsed, null).filter((card) => card.character === null).map((card) => card.id), [
    '100310010',
  ])
  // 返回新数组,改它不影响目录。
  groupCards(parsed, null).pop()
  assert.equal(parsed.cards.length, 4)
})

test('剧照目录:条目按目录顺序保留,统计读入新字段', () => {
  const parsed = catalog()
  assert.equal(parsed.photos.length, 4)
  assert.deepEqual(parsed.photos.map((photo) => photo.id), [
    '1001100101', '1001100102', '100210010001', '1800900101',
  ])
  assert.deepEqual(parsed.photos[0], {
    id: '1001100101',
    card: '100110010',
    character: 'yui',
    full: 'assets/icon/aa/1001100101.png',
    thumb: 'assets/icon/ab/1001100101.png',
    bytes: 1889804,
    thumb_bytes: 41000,
  })
  assert.equal(parsed.photos[1].full, null)
  assert.equal(parsed.photos[1].bytes, null)
  assert.equal(parsed.photos[2].thumb, null)
  assert.equal(parsed.photos[2].thumb_bytes, null)
  assert.equal(parsed.photos[3].character, null)
  assert.equal(parsed.totals.photos, 4)
  assert.equal(parsed.totals.photos_missing_thumb, 1)
})

test('旧目录没有 photos 也能解析,统计按 0', () => {
  const doc = catalogDoc()
  delete doc.photos
  delete doc.totals.photos
  delete doc.totals.photos_missing_thumb
  const catalog = parseCatalog(doc, expected())
  assert.deepEqual(catalog.photos, [])
  assert.equal(catalog.totals.photos, 0)
  assert.equal(catalog.totals.photos_missing_thumb, 0)
  assert.deepEqual(groupPhotos(catalog, null), [])
  assert.deepEqual(groupPhotos(catalog, 'yui'), [])
})

test('剧照形状越界时失败关闭', () => {
  const noImage = catalogDoc()
  noImage.photos[0].full = null
  noImage.photos[0].thumb = null
  assert.throws(() => parseCatalog(noImage, expected()), /至少要有一张/u)

  const shortId = catalogDoc()
  shortId.photos[0].id = '10011001'
  assert.throws(() => parseCatalog(shortId, expected()), /10–12 位数字/u)

  const longId = catalogDoc()
  longId.photos[0].id = '1001100101000'
  assert.throws(() => parseCatalog(longId, expected()), /10–12 位数字/u)

  const nonNumeric = catalogDoc()
  nonNumeric.photos[0].id = '100110010x'
  assert.throws(() => parseCatalog(nonNumeric, expected()), /10–12 位数字/u)

  const numericId = catalogDoc()
  numericId.photos[0].id = 1001100101
  assert.throws(() => parseCatalog(numericId, expected()), /非空字符串/u)

  const shortCard = catalogDoc()
  shortCard.photos[0].card = '10011001'
  assert.throws(() => parseCatalog(shortCard, expected()), /9 位数字/u)

  const nonNumericCard = catalogDoc()
  nonNumericCard.photos[0].card = '10011001x'
  assert.throws(() => parseCatalog(nonNumericCard, expected()), /9 位数字/u)

  const wrongCard = catalogDoc()
  wrongCard.photos[0].card = '100210010'
  assert.throws(() => parseCatalog(wrongCard, expected()), /前 9 位/u)

  const numericCharacter = catalogDoc()
  numericCharacter.photos[0].character = 5
  assert.throws(() => parseCatalog(numericCharacter, expected()), /非空字符串/u)

  const emptyCharacter = catalogDoc()
  emptyCharacter.photos[0].character = '  '
  assert.throws(() => parseCatalog(emptyCharacter, expected()), /非空字符串/u)

  const traversal = catalogDoc()
  traversal.photos[0].full = '../secret.png'
  assert.throws(() => parseCatalog(traversal, expected()), /空段或点段/u)

  const absolute = catalogDoc()
  absolute.photos[0].thumb = '/etc/passwd'
  assert.throws(() => parseCatalog(absolute, expected()), /相对路径/u)

  const backslash = catalogDoc()
  backslash.photos[0].thumb = 'assets\\icon.png'
  assert.throws(() => parseCatalog(backslash, expected()), /相对路径/u)

  const negativeBytes = catalogDoc()
  negativeBytes.photos[0].bytes = -1
  assert.throws(() => parseCatalog(negativeBytes, expected()), /非负安全整数/u)

  const fractional = catalogDoc()
  fractional.photos[0].thumb_bytes = 1.5
  assert.throws(() => parseCatalog(fractional, expected()), /非负安全整数/u)

  const duplicate = catalogDoc()
  duplicate.photos[1].id = duplicate.photos[0].id
  assert.throws(() => parseCatalog(duplicate, expected()), /重复/u)

  const notArray = catalogDoc()
  notArray.photos = {}
  assert.throws(() => parseCatalog(notArray, expected()), /必须是数组/u)

  const badTotal = catalogDoc()
  badTotal.totals.photos = -1
  assert.throws(() => parseCatalog(badTotal, expected()), /非负安全整数/u)
})

test('剧照地址:有哪种给哪种,缺的返回 null', () => {
  const photos = catalog().photos
  assert.equal(photoThumbUrl('/lib/aoharu', photos[0]), '/lib/aoharu/assets/icon/ab/1001100101.png')
  assert.equal(photoFullUrl('/lib/aoharu', photos[0]), '/lib/aoharu/assets/icon/aa/1001100101.png')
  assert.equal(photoFullUrl('/lib/aoharu', photos[1]), null)
  assert.equal(photoThumbUrl('/lib/aoharu', photos[1]), '/lib/aoharu/assets/icon/ab/1001100101.png')
  assert.equal(photoThumbUrl('/lib/aoharu', photos[2]), null)
  assert.equal(photoFullUrl('/lib/aoharu', photos[2]), '/lib/aoharu/assets/icon/cc/100210010001.png')
  assert.throws(() => photoFullUrl('/lib/aoharu', null), /photo 必须是对象/u)
})

test('剧照按角色过滤,保持目录顺序', () => {
  const parsed = catalog()
  assert.deepEqual(groupPhotos(parsed, null).map((photo) => photo.id), [
    '1001100101', '1001100102', '100210010001', '1800900101',
  ])
  assert.deepEqual(groupPhotos(parsed, 'yui').map((photo) => photo.id), [
    '1001100101', '1001100102',
  ])
  assert.deepEqual(groupPhotos(parsed, 'rio').map((photo) => photo.id), ['100210010001'])
  assert.deepEqual(groupPhotos(parsed, 'ghost'), [])
  // 未标注角色的剧照只出现在「全部」里。
  assert.deepEqual(
    groupPhotos(parsed, null).filter((photo) => photo.character === null).map((photo) => photo.id),
    ['1800900101'],
  )
  // 不按 id 重排:目录里原有顺序原样保留。
  const shuffled = { photos: [photoDoc({ id: '1001100102' }), photoDoc()] }
  assert.deepEqual(groupPhotos(shuffled, null).map((photo) => photo.id), [
    '1001100102', '1001100101',
  ])
  // 返回新数组,改它不影响目录。
  groupPhotos(parsed, null).pop()
  assert.equal(parsed.photos.length, 4)
})

test('剧照数量说明与筛选选项按实际条目统计', () => {
  const parsed = catalog()
  assert.equal(photoMetaText(parsed.photos), '缩略图 3 · 原图 3 · 3 组')
  assert.deepEqual(photoFilterOptions(parsed), [
    { key: null, label: '全部', count: 4 },
    { key: 'yui', label: '春花 ユイ', count: 2 },
    { key: 'rio', label: '秋倉 リオ', count: 1 },
  ])
  assert.equal(photoMetaText([]), '缩略图 0 · 原图 0 · 0 组')
  assert.equal(photoMetaText(null), '缩略图 0 · 原图 0 · 0 组')
})

test('库地址与代际坐标', () => {
  assert.equal(catalogUrl('/lib', 'g0001'), '/lib/derived/aoharu/catalog.json')
  assert.equal(catalogUrl('/lib/', 'g0001'), '/lib/derived/aoharu/catalog.json')
  assert.equal(gameAssetBase('/lib/'), '/lib/aoharu')
  assert.throws(() => catalogUrl('/lib', '../g0001'), /不合法/u)
})

test('从 manifest 定位 Aoharu 激活代际', () => {
  const manifest = parseManifestDoc()
  assert.equal(findAoharuGeneration(manifest).generation, 'g0009')
  assert.equal(findAoharuGeneration({ games: [{ id: 'tskx', generation: 'g0001' }] }), null)
})

/** @returns {object} 已解析形状的 manifest。 */
function parseManifestDoc() {
  return {
    schema: 1,
    games: [
      { id: 'aoharu', generation: 'g0009', entry_count: 3, complete: true },
      { id: 'tskx', generation: 'g0001', entry_count: 1, complete: true },
    ],
  }
}

test('loadAoharuCatalog 只请求派生目录并校验身份', async () => {
  const calls = []
  const fetchImpl = async (url) => {
    calls.push(url)
    return res(catalogDoc())
  }
  const catalog = await loadAoharuCatalog({
    libraryRoot: '/lib',
    generation: 'g0001',
    source: { ...SOURCE },
    fetchImpl,
  })
  assert.deepEqual(calls, ['/lib/derived/aoharu/catalog.json'])
  assert.equal(catalog.scenes.length, 3)

  await assert.rejects(
    loadAoharuCatalog({
      libraryRoot: '/lib',
      generation: 'g0002',
      source: { ...SOURCE },
      fetchImpl,
    }),
    /代际不一致/u,
  )
})

/* ---------------- 预加载 ---------------- */

test('预加载:缺省开启,只认 on 与 off', () => {
  assert.equal(PRELOAD_KEY, 'cg-preload')
  const storage = memoryStorage()
  assert.equal(readPreloadEnabled(storage), true)
  assert.equal(readPreloadEnabled(), true)

  storage.setItem(PRELOAD_KEY, 'off')
  assert.equal(readPreloadEnabled(storage), false)
  storage.setItem(PRELOAD_KEY, 'on')
  assert.equal(readPreloadEnabled(storage), true)

  for (const value of ['yes', '1', '0', '', 'OFF']) {
    storage.setItem(PRELOAD_KEY, value)
    assert.equal(readPreloadEnabled(storage), true, value)
  }

  assert.equal(readPreloadEnabled({ getItem() { throw new Error('blocked') } }), true)
  assert.equal(readPreloadEnabled({}), true)
})

test('预加载:写入 on/off,存储异常不抛出', () => {
  const storage = memoryStorage()
  assert.equal(writePreloadEnabled(false, storage), true)
  assert.equal(storage.getItem('cg-preload'), 'off')
  assert.equal(writePreloadEnabled(true, storage), true)
  assert.equal(storage.getItem('cg-preload'), 'on')
  assert.equal(writePreloadEnabled(true, { setItem() { throw new Error('blocked') } }), false)
  assert.equal(writePreloadEnabled(true, null), false)
})

/* ---------------- 播放模式 ---------------- */

test('播放模式:缺省连播,只认 single / chain / loop', () => {
  assert.equal(PLAY_MODE_KEY, 'cg-aoharu-play')
  assert.deepEqual([...PLAY_MODES], ['single', 'chain', 'loop'])

  const storage = memoryStorage()
  assert.equal(readPlayMode(storage), 'chain')
  assert.equal(readPlayMode(), 'chain')

  for (const mode of PLAY_MODES) {
    storage.setItem(PLAY_MODE_KEY, mode)
    assert.equal(readPlayMode(storage), mode)
  }
  for (const value of ['CHAIN', 'Loop', '', 'auto', '1']) {
    storage.setItem(PLAY_MODE_KEY, value)
    assert.equal(readPlayMode(storage), 'chain', value)
  }
  assert.equal(readPlayMode({ getItem() { throw new Error('blocked') } }), 'chain')
  assert.equal(readPlayMode({}), 'chain')
})

test('播放模式:写入合法值,非法值与存储异常不写入', () => {
  const storage = memoryStorage()
  assert.equal(writePlayMode('loop', storage), true)
  assert.equal(storage.getItem(PLAY_MODE_KEY), 'loop')
  assert.equal(writePlayMode('single', storage), true)
  assert.equal(storage.getItem(PLAY_MODE_KEY), 'single')

  assert.equal(writePlayMode('auto', storage), false)
  assert.equal(storage.getItem(PLAY_MODE_KEY), 'single')
  assert.equal(writePlayMode(undefined, storage), false)
  assert.equal(writePlayMode('chain', null), false)
  assert.equal(writePlayMode('chain', { setItem() { throw new Error('blocked') } }), false)
})

test('下一场景:单场景停住,连播走档案顺序,循环从末尾回绕', () => {
  const parsed = catalog()
  assert.equal(nextSceneId(parsed, '1001100171', 'single'), null)
  assert.equal(nextSceneId(parsed, '1001100171', 'chain'), '1001100172')
  assert.equal(nextSceneId(parsed, '1001100172', 'chain'), '1002100171')
  assert.equal(nextSceneId(parsed, '1002100171', 'chain'), null)
  assert.equal(nextSceneId(parsed, '1002100171', 'loop'), '1001100171')
  assert.equal(nextSceneId(parsed, '1001100171', 'loop'), '1001100172')
  // 非法模式按连播处理;未知场景不猜。
  assert.equal(nextSceneId(parsed, '1001100171', 'auto'), '1001100172')
  assert.equal(nextSceneId(parsed, 'missing', 'loop'), null)
  assert.equal(nextSceneId(parsed, '1002100171', 'single'), null)
})

test('下一场景:循环跳过开头没有片段的场景', () => {
  const catalog = {
    characters: [{ key: 'yui', name: '春花 ユイ', order: 1, scene_count: 3 }],
    scenes: [
      { id: 'a', character: 'yui', archive_index: 1, segments: [] },
      { id: 'b', character: 'yui', archive_index: 2, segments: [{ n: 1 }] },
      { id: 'c', character: 'yui', archive_index: 3, segments: [{ n: 1 }] },
    ],
  }
  assert.equal(nextSceneId(catalog, 'c', 'loop'), 'b')
  assert.equal(nextSceneId(catalog, 'c', 'chain'), null)
  assert.equal(nextSceneId(catalog, 'a', 'loop'), 'b')
  assert.equal(nextSceneId({ characters: [], scenes: [] }, 'c', 'loop'), null)
})

test('批量下载:有元数据场景时剧情可选,卡片与剧照按各自数量禁用', () => {
  const metadataOnly = { scenes: 1, segments: 0, cards: 0, photos: 0 }
  assert.equal(batchCategoryAvailable(metadataOnly, 'story'), true)
  assert.equal(batchCategoryAvailable(metadataOnly, 'card'), false)
  assert.equal(batchCategoryAvailable(metadataOnly, 'photo'), false)
  assert.equal(batchCategoryAvailable({ scenes: 0, cards: 0, photos: 0 }, 'story'), false)
  assert.equal(batchCategoryAvailable(null, 'story'), false)
  assert.equal(batchCategoryAvailable(metadataOnly, 'unknown'), false)
})

test('预取目标:取下一个可播放场景,跨角色且到末尾停止', () => {
  const catalog = parseCatalog(catalogDoc(), expected())
  assert.equal(nextPlayableScene(catalog, '1001100171').id, '1001100172')
  assert.equal(nextPlayableScene(catalog, catalog.scenes[1]).id, '1002100171')
  assert.equal(nextPlayableScene(catalog, '1002100171'), null)
  assert.equal(nextPlayableScene(catalog, 'missing'), null)
  assert.equal(nextPlayableScene(catalog, null), null)
})

test('预取目标:跳过没有片段的场景', () => {
  const catalog = {
    characters: [{ key: 'yui', name: '春花 ユイ', order: 1, scene_count: 3 }],
    scenes: [
      { id: 'a', character: 'yui', archive_index: 1, segments: [{ n: 1 }] },
      { id: 'b', character: 'yui', archive_index: 2, segments: [] },
      { id: 'c', character: 'yui', archive_index: 3, segments: [{ n: 1 }] },
    ],
  }
  assert.equal(nextPlayableScene(catalog, 'a').id, 'c')
  assert.equal(nextPlayableScene(catalog, 'b').id, 'c')
})

test('预取地址:只给首个片段与缩略图', () => {
  const scene = catalog().scenes[0]
  const urls = prefetchUrls('/lib/aoharu', scene)
  assert.deepEqual(urls, [
    '/lib/aoharu/assets/anim/aa/1.mp4',
    '/lib/aoharu/assets/icon/aa/thumb.png',
  ])
  assert.deepEqual(prefetchUrls('/lib/aoharu', { ...scene, thumb: null }), urls.slice(0, 1))
  assert.deepEqual(prefetchUrls('/lib/aoharu', null), [])
})

test('预取:没有网络信息时正常请求首段与缩略图并记住地址', async () => {
  const scene = catalog().scenes[0]
  const urls = prefetchUrls('/lib/aoharu', scene)
  const calls = []
  const done = new Set()
  const fetchImpl = async (url, options) => {
    calls.push([url, options])
    return mediaRes()
  }
  const outcomes = await prefetchSceneMedia({
    scene,
    assetBase: '/lib/aoharu',
    enabled: true,
    done,
    fetchImpl,
  })
  assert.deepEqual(calls.map(([url]) => url), urls)
  assert.equal(calls[0][1].cache, 'force-cache')
  assert.deepEqual(outcomes.map((item) => item.ok), urls.map(() => true))
  for (const url of urls) assert.equal(done.has(url), true)

  const again = await prefetchSceneMedia({
    scene,
    assetBase: '/lib/aoharu',
    enabled: true,
    done,
    fetchImpl,
  })
  assert.deepEqual(again.map((item) => item.cached), urls.map(() => true))
  assert.equal(calls.length, urls.length)
})

test('预取:省流量或慢速网络不发请求', async () => {
  const scene = catalog().scenes[0]
  const restrictedConnections = [
    { saveData: true },
    { effectiveType: 'slow-2g' },
    { effectiveType: '2g' },
    { effectiveType: '3g' },
  ]
  for (const connection of restrictedConnections) {
    assert.equal(shouldSkipPreload(connection), true)
    let calls = 0
    const result = await prefetchSceneMedia({
      scene,
      assetBase: '/lib/aoharu',
      connection,
      fetchImpl: async () => {
        calls += 1
        return mediaRes()
      },
    })
    assert.equal(calls, 0, JSON.stringify(connection))
    assert.deepEqual(result, [])
  }
  assert.equal(shouldSkipPreload(null), false)
  assert.equal(shouldSkipPreload({ effectiveType: '4g' }), false)
})

test('预取:关闭时不发请求,同一地址只请求一次', async () => {
  const scene = catalog().scenes[0]
  const urls = prefetchUrls('/lib/aoharu', scene)
  let closedCalls = 0
  const closed = await prefetchSceneMedia({
    scene,
    assetBase: '/lib/aoharu',
    enabled: false,
    done: new Set(),
    fetchImpl: async () => {
      closedCalls += 1
      return mediaRes()
    },
  })
  assert.equal(closedCalls, 0)
  assert.deepEqual(closed, [])

  const calls = []
  const done = new Set()
  const options = {
    scene,
    assetBase: '/lib/aoharu',
    done,
    fetchImpl: async (url) => {
      calls.push(url)
      return mediaRes()
    },
  }
  await Promise.all([prefetchSceneMedia(options), prefetchSceneMedia(options)])
  assert.deepEqual(calls, urls)
})

test('预取:单址失败只告警,不记住该地址也不影响其它地址', async () => {
  const scene = catalog().scenes[0]
  const urls = prefetchUrls('/lib/aoharu', scene)
  const warnings = []
  const done = new Set()
  const outcomes = await prefetchSceneMedia({
    scene,
    assetBase: '/lib/aoharu',
    done,
    fetchImpl: async (url) => (
      url.endsWith('/1.mp4') ? mediaRes('bad', 500) : mediaRes()
    ),
    onWarn: (url, error) => warnings.push([url, error]),
  })
  assert.equal(outcomes.find((item) => item.url === urls[0]).ok, false)
  assert.equal(warnings.length, 1)
  assert.equal(warnings[0][0], urls[0])
  assert.match(String(warnings[0][1]), /HTTP 500/u)
  assert.equal(done.has(urls[0]), false)
  assert.equal(outcomes.filter((item) => item.ok).length, urls.length - 1)
})

test('预取:网络异常全部失败也不向调用方抛出', async () => {
  const scene = catalog().scenes[0]
  const urls = prefetchUrls('/lib/aoharu', scene)
  const warnings = []
  const done = new Set()
  const outcomes = await prefetchSceneMedia({
    scene,
    assetBase: '/lib/aoharu',
    done,
    fetchImpl: async () => { throw new Error('down') },
    onWarn: (url, error) => warnings.push([url, error]),
  })
  assert.equal(outcomes.every((item) => item.ok === false), true)
  assert.equal(warnings.length, urls.length)
  assert.equal(done.size, 0)
})

/* ---------------- 页面契约 ---------------- */

test('页面:样式与脚本外置,播放器与锚点齐备', () => {
  assert.match(HTML, /href="\.\/page\.css"/u)
  assert.match(HTML, /<script type="module" src="\.\/page\.js"><\/script>/u)
  for (const id of [
    'ahApp', 'ahRailList', 'ahStage', 'ahStageToggle', 'ahStageEmpty', 'ahStageView', 'ahVideo', 'ahFrameMark',
    'ahStrip', 'ahSceneId', 'ahSceneTitle', 'ahSituation', 'ahLogline', 'ahVoices', 'ahFacts',
    'ahMore', 'ahAct', 'ahFinish', 'ahGroupName', 'ahGroupMeta', 'ahSceneList', 'ahNote',
    'ahVoice', 'ahPreload', 'ahTotals', 'ahTotalCharacters', 'ahTotalScenes', 'ahTotalSegments',
    'ahTotalCards', 'ahTotalPhotos', 'ahPlayMode', 'ahCards', 'ahCardFilter', 'ahCardList',
    'ahPhotos', 'ahPhotoMeta', 'ahPhotoFilter', 'ahPhotoList', 'ahCardDialog',
    'ahCardImage', 'ahCardCaption', 'ahCardPrev', 'ahCardNext', 'ahCardClose',
  ]) {
    assert.match(HTML, new RegExp(`id="${id}"`, 'u'), id)
  }
  assert.match(HTML, /<video[^>]*id="ahVideo"[^>]*playsinline[^>]*>/u)
  assert.match(HTML, /<video[^>]*controls/u)
  assert.match(HTML, /<audio[^>]*id="ahVoice"/u)
  assert.match(HTML, /lang="ja"/u)
  assert.match(HTML, /id="ahStage" data-mode="full"/u)
})

test('页面:播放模式下拉框在舞台工具栏,默认连播', () => {
  assert.match(HTML, /<select[^>]*id="ahPlayMode"/u)
  assert.match(HTML, /<option value="single">单场景<\/option>/u)
  assert.match(HTML, /<option value="chain" selected>连播<\/option>/u)
  assert.match(HTML, /<option value="loop">循环<\/option>/u)
  assert.match(HTML, /<label[^>]*for="ahPlayMode"[^>]*>播放模式<\/label>/u)
  // 下拉框与预加载开关同处一条工具栏。
  const bar = HTML.match(/<div class="aoharu-stage-bar">([\s\S]*?)<\/div>/u)
  assert.ok(bar, '页面缺少舞台工具栏')
  assert.match(bar[1], /id="ahPlayMode"/u)
  assert.match(bar[1], /id="ahPreload"/u)
  assert.match(bar[1], /id="ahStageToggle"/u)
  assert.match(HTML, /id="ahStageToggle"[^>]*aria-expanded="true"[^>]*aria-label="收起播放器"/u)
  assert.match(CSS, /\.aoharu-playmode-select\s*\{[^}]*min-height: 34px/u)
})

test('页面:卡片区在场景列表之后,默认隐藏,大图查看器是原生 dialog', () => {
  const archive = HTML.indexOf('id="ahArchive"')
  const cards = HTML.indexOf('id="ahCards"')
  assert.ok(archive > 0 && cards > archive, '卡片区没有排在场景列表之后')
  assert.match(HTML, /<section class="aoharu-cards" id="ahCards"[^>]*hidden/u)
  assert.match(HTML, /<ul class="aoharu-card-grid" id="ahCardList"><\/ul>/u)
  assert.match(HTML, /<dialog[^>]*id="ahCardDialog"/u)
  assert.match(HTML, /id="ahCardImage"[^>]*alt=""/u)
  assert.match(HTML, /id="ahCardPrev"[^>]*>上一张</u)
  assert.match(HTML, /id="ahCardNext"[^>]*>下一张</u)
  assert.match(HTML, /id="ahCardClose"[^>]*>关闭</u)
})

test('页面:剧照区在卡片区之后,默认隐藏,复用同一个 dialog', () => {
  const cards = HTML.indexOf('id="ahCards"')
  const photos = HTML.indexOf('id="ahPhotos"')
  assert.ok(cards > 0 && photos > cards, '剧照区没有排在卡片区之后')
  assert.match(HTML, /<section class="aoharu-photos" id="ahPhotos"[^>]*hidden/u)
  assert.match(HTML, /<h2 class="aoharu-photos-title" id="ahPhotosTitle">剧照<\/h2>/u)
  assert.match(HTML, /<ul class="aoharu-photo-grid" id="ahPhotoList"><\/ul>/u)
  assert.match(HTML, /id="ahPhotoFilter"[^>]*aria-label="按角色筛选剧照"/u)
  assert.match(HTML, /<div class="aoharu-total"><dt>剧照<\/dt><dd id="ahTotalPhotos">—<\/dd><\/div>/u)
  // 同一个 dialog 服务两种图,按钮标签不再写死「卡片」。
  assert.match(HTML, /id="ahCardPrev"[^>]*aria-label="上一张"/u)
  assert.match(HTML, /id="ahCardNext"[^>]*aria-label="下一张"/u)
})

test('样式:剧照网格与筛选行沿用卡片节奏,窄屏收窄', () => {
  assert.match(
    CSS,
    /\.aoharu-photo-grid\s*\{[^}]*grid-template-columns: repeat\(auto-fill, minmax\(104px, 1fr\)\)/u,
  )
  assert.match(CSS, /\.aoharu-photo-filter\s*\{[^}]*flex-wrap: wrap/u)
  assert.match(
    CSS,
    /@media \(max-width: 900px\)[\s\S]*?\.aoharu-photo-grid\s*\{[^}]*minmax\(96px, 1fr\)/u,
  )
  assert.match(
    CSS,
    /@media \(max-width: 620px\)[\s\S]*?\.aoharu-photo-grid\s*\{[^}]*minmax\(84px, 1fr\)/u,
  )
  assert.match(CSS, /\.aoharu-photo-tile-frame\s*\{[^}]*aspect-ratio: 1 \/ 1/u)
  assert.match(CSS, /\.aoharu-photo-filter-button\[aria-pressed="true"\]/u)
  assert.match(CSS, /\.aoharu-viewer-kind/u)
  assert.doesNotMatch(CSS, /100vh/u)
})

test('页面:预加载开关在舞台工具栏,带按下态与可读标签', () => {
  assert.match(
    HTML,
    /class="aoharu-preload" id="ahPreload"[^>]*aria-pressed="true"[^>]*aria-label="关闭预加载"/u,
  )
  assert.match(CSS, /\.aoharu-stage-bar\s*\{[^}]*flex-wrap: wrap/u)
  assert.match(CSS, /\.aoharu-preload\[aria-pressed="true"\]/u)
  assert.match(CSS, /@media \(pointer: coarse\)[\s\S]*?\.aoharu-preload[\s\S]*?min-height: 44px/u)
})

test('页面:行为与结束方式默认折叠', () => {
  const details = HTML.match(/<details[^>]*>/u)
  assert.ok(details, '页面缺少 details')
  assert.doesNotMatch(details[0], /\sopen\b/u)
})

test('页面:所有 class 都带 aoharu- 前缀,不与其它页面共用样式', () => {
  const classes = [...HTML.matchAll(/class="([^"]*)"/gu)]
    .flatMap((match) => match[1].split(/\s+/u))
    .filter(Boolean)
  assert.ok(classes.length > 0)
  for (const name of classes) assert.match(name, /^aoharu-/u, name)
})

test('样式:只作用于 aoharu- 类,aoharu-rail 窄屏可横向滑动', () => {
  const selectors = [...CSS.matchAll(/\.([A-Za-z][\w-]*)/gu)].map((match) => match[1])
  assert.ok(selectors.length > 0)
  for (const name of selectors) assert.match(name, /^aoharu-/u, name)
  assert.match(CSS, /@media \(max-width: 900px\)/u)
  assert.match(CSS, /@media \(max-width: 620px\)/u)
  assert.match(CSS, /overflow-x: auto/u)
  assert.match(CSS, /overflow-wrap: anywhere/u)
  assert.match(CSS, /min-width: 0/u)
  assert.doesNotMatch(CSS, /100vh/u)
})

test('样式:卡片网格与筛选行在 900px / 620px 下收窄且可换行', () => {
  assert.match(
    CSS,
    /\.aoharu-card-grid\s*\{[^}]*grid-template-columns: repeat\(auto-fill, minmax\(104px, 1fr\)\)/u,
  )
  assert.match(CSS, /\.aoharu-card-filter\s*\{[^}]*flex-wrap: wrap/u)
  assert.match(
    CSS,
    /@media \(max-width: 900px\)[\s\S]*?\.aoharu-card-grid\s*\{[^}]*minmax\(96px, 1fr\)/u,
  )
  assert.match(
    CSS,
    /@media \(max-width: 620px\)[\s\S]*?\.aoharu-card-grid\s*\{[^}]*minmax\(84px, 1fr\)/u,
  )
  assert.match(CSS, /\.aoharu-card-tile-frame\s*\{[^}]*aspect-ratio: 1 \/ 1/u)
  assert.match(CSS, /\.aoharu-card-filter-button\[aria-pressed="true"\]/u)
  assert.doesNotMatch(CSS, /100vh/u)
})

test('脚本:只读派生目录、三段连播、语音按钮与折叠状态', () => {
  assert.match(JS, /from '\.\/aoharu-catalog\.js'/u)
  assert.match(JS, /loadAoharuCatalog/u)
  assert.match(JS, /addEventListener\('ended'/u)
  assert.match(JS, /if \(state\.segmentIndex \+ 1 < state\.segments\.length\) \{\s*playSegment\(state\.segmentIndex \+ 1\)/u)
  assert.match(JS, /playSegment/u)
  assert.match(JS, /voiceButton/u)
  assert.match(JS, /aria-pressed/u)
  assert.match(JS, /hashchange/u)
  assert.match(JS, /more\.open = false/u)
  assert.doesNotMatch(JS, /innerHTML/u)
  assert.doesNotMatch(JS, /fetch\(/u)
})

test('脚本:自动换场景走 selectScene 并带 autoplay,查看器用 showModal', () => {
  assert.match(JS, /nextSceneId/u)
  assert.match(JS, /selectScene\(nextId, \{ autoplay: true \}\)/u)
  assert.match(JS, /showModal/u)
  assert.match(JS, /addEventListener\('close', clearCardViewer\)/u)
  assert.match(JS, /removeAttribute\('src'\)/u)
  assert.match(JS, /cardThumbUrl/u)
  assert.match(JS, /cardFullUrl/u)
  assert.match(JS, /groupCards/u)
  assert.doesNotMatch(JS, /innerHTML/u)
  assert.doesNotMatch(JS, /fetch\(/u)
})

test('脚本:空视频场景清除旧源、显示 0 / 段数 且不自动播放', () => {
  assert.match(JS, /if \(!state\.segments\.length\) \{\s*clearVideoSource\(\)\s*return/u)
  assert.match(JS, /dom\.video\.pause\(\)\s*dom\.video\.removeAttribute\('src'\)\s*dom\.video\.load\(\)/u)
  assert.match(JS, /片段 0 \/ '\s*\+ currentSlotCount\(\)/u)
  assert.match(JS, /function segmentSlotCount\(scene\)/u)
  assert.match(JS, /for \(const n of scene\.missing_segments \?\? \[\]\)/u)
  assert.match(JS, /本代际尚未取回该场景的视频/u)
  assert.match(JS, /if \(state\.segments\.length\) \{\s*setNote\(''\)\s*if \(autoplay\) startVideo\(\)/u)
  assert.match(JS, /group\.scenes\.find\(Boolean\)/u)
  assert.match(JS, /本角色本代际还没有场景/u)
})

test('脚本:剧照区独立筛选,查看器按当前列表前后走', () => {
  assert.match(JS, /groupPhotos/u)
  assert.match(JS, /photoThumbUrl/u)
  assert.match(JS, /photoFullUrl/u)
  assert.match(JS, /renderPhotos/u)
  assert.match(JS, /state\.photoFilter = option\.key/u)
  assert.match(JS, /openPhotoViewer/u)
  assert.match(JS, /function stepViewer/u)
  assert.match(JS, /viewerKind === 'photo'/u)
  assert.match(JS, /paintViewerCaption\('剧照'/u)
  assert.match(JS, /'查看剧照 ' \+ photo\.id/u)
  assert.match(JS, /numberFormat\.format\(option\.count\) \+ ' 张剧照'/u)
  assert.match(JS, /dom\.cardImage\.alt = '剧照 ' \+ photo\.id/u)
  assert.match(JS, /\{ id: 'photo', label: '剧照', description: '剧照原图与缩略图' \}/u)
  assert.match(JS, /按角色挑选剧情、卡片与剧照/u)
  assert.match(JS, /image\.loading = 'lazy'/u)
  assert.match(JS, /state\.photoCursor = 0/u)
  assert.doesNotMatch(JS, /innerHTML/u)
})

test('播放器:视口外场景选择自动 mini,手动展开回滚并尊重减少动态偏好', () => {
  assert.match(JS, /function setStageMode\(/u)
  assert.match(JS, /function syncStageToggle\(/u)
  assert.match(JS, /function stageIsInViewport\(/u)
  assert.match(JS, /function shouldAutoMinimizeStage\(/u)
  assert.match(JS, /globalThis\.visualViewport/u)
  assert.match(JS, /stageManuallyCollapsed/u)
  assert.match(JS, /scrollIntoView\(\{ behavior: reducedMotion \? 'auto' : 'smooth'/u)
  assert.match(JS, /aria-expanded/u)
  assert.doesNotMatch(JS, /scrollTo\(\s*\{\s*top:\s*0/u)
  assert.match(CSS, /\.aoharu-stage\[data-mode="mini"\]\s*\{[^}]*position: fixed/u)
  assert.match(CSS, /@media \(max-width: 900px\)[\s\S]*?\.aoharu-stage\[data-mode="mini"\]\s*\{[^}]*left: env\(safe-area-inset-left\)/u)
  assert.match(CSS, /@media \(max-width: 620px\)[\s\S]*?\.aoharu-stage\[data-mode="mini"\]\s*\{[^}]*bottom: 0/u)
  assert.match(CSS, /\.aoharu-page\[data-stage-mode="mini"\][^{]*\{[^}]*padding-bottom/u)
  assert.match(CSS, /max-height: calc\(100dvh/u)
  assert.match(CSS, /scroll-margin-top/u)
  assert.match(CSS, /\.aoharu-stage\[data-mode="mini"\]\s*\{[^}]*pointer-events: none/u)
  assert.match(CSS, /@media \(prefers-reduced-motion: reduce\)[\s\S]*?transition: none/u)
})

test('脚本:播放模式持久化到 cg-aoharu-play,默认连播', () => {
  assert.match(JS, /PLAY_MODE_KEY = 'cg-aoharu-play'/u)
  assert.match(JS, /PLAY_MODES = Object\.freeze\(\['single', 'chain', 'loop'\]\)/u)
  assert.match(JS, /playMode: 'chain'/u)
  assert.match(JS, /state\.playMode = readPlayMode\(\)/u)
})

test('脚本:预加载开关持久化,预取失败只走 console.warn', () => {
  assert.match(JS, /PRELOAD_KEY = 'cg-preload'/u)
  assert.match(JS, /nextPlayableScene/u)
  assert.match(JS, /prefetchSceneMedia/u)
  assert.match(JS, /console\.warn\('Aoharu 预取失败:'/u)
  assert.match(JS, /if \(!enabled \|\| !scene \|\| shouldSkipPreload\(connection\)\) return \[\]/u)
  assert.match(JS, /video\.paused \|\| shouldSkipPreload/u)
  assert.match(HTML, /<video[^>]*preload="metadata"/u)
  const renderStage = JS.match(/function renderStage\(scene\) \{([\s\S]*?)\n\}/u)?.[1]
  const playSegment = JS.match(/function playSegment\(index\) \{([\s\S]*?)\n\}/u)?.[1]
  assert.ok(renderStage)
  assert.ok(playSegment)
  assert.doesNotMatch(renderStage, /schedulePreload\(\)/u)
  assert.doesNotMatch(playSegment, /schedulePreload\(\)/u)
  assert.match(JS, /addEventListener\('playing', \(\) => \{\s*schedulePreload\(\)/u)
})
