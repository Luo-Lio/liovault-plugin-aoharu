import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'

const html = readFileSync(new URL('../../viewer/app/games/aoharu/index.html', import.meta.url), 'utf8')
const css = readFileSync(new URL('../../viewer/app/games/aoharu/page.css', import.meta.url), 'utf8')
const js = readFileSync(new URL('../../viewer/app/games/aoharu/page.js', import.meta.url), 'utf8')

function extractLocalFunctions(names, context = {}) {
  const definitions = names.map((name) => {
    const asyncStart = js.indexOf(`async function ${name}(`)
    const start = asyncStart >= 0 ? asyncStart : js.indexOf(`function ${name}(`)
    assert.notEqual(start, -1, name)
    let depth = 0
    let opened = false
    for (let index = start; index < js.length; index += 1) {
      if (js[index] === '{') {
        opened = true
        depth += 1
      }
      if (js[index] === '}') depth -= 1
      if (opened && depth === 0) return js.slice(start, index + 1)
    }
    assert.fail(`function ${name} is not closed`)
  })
  return runInNewContext(`${definitions.join('\n')}; ({ ${names.join(', ')} })`, context)
}

function confirmFixture() {
  const calls = []
  const dialog = {
    open: false,
    rect: { left: 10, top: 20, right: 110, bottom: 120 },
    showModal() { this.open = true },
    close() { this.open = false; calls.push('close') },
    getBoundingClientRect() { return this.rect },
  }
  const control = () => ({
    hidden: false,
    disabled: false,
    textContent: '',
    setAttribute() {},
    focus() {},
  })
  const dom = {
    deleteCharacter: control(),
    sceneList: { querySelectorAll: () => [] },
    deleteDialog: dialog,
    deleteTitle: control(),
    deleteCopy: control(),
    deleteError: control(),
    deleteCancel: control(),
    deleteSubmit: control(),
  }
  const state = {
    isLocal: true,
    catalog: {
      characters: [{ key: 'yui', name: '春花 ユイ' }, { key: 'rio', name: '秋倉 リオ' }],
      scenes: [{ id: '1001100171', character: 'yui', title: '学校の屋上・黄昏時' }],
    },
    deleteConfirm: { target: null, trigger: null, busy: false },
    deleteTaskIds: new Set(),
    deleteTaskPollTimer: null,
    deleteTaskPollBusy: false,
    updateDock: { openTasks: () => calls.push('openTasks') },
  }
  return { calls, dialog, dom, state }
}

test('删除入口:仅本机会话显示,确认层使用模态语义', () => {
  assert.match(html, /id="ahDeleteCharacter"[^>]*hidden/u)
  assert.match(html, /id="ahDeleteDialog"[^>]*aria-modal="true"/u)
  assert.match(html, /id="ahDeleteCopy"/u)
  assert.match(html, /id="ahDeleteError" role="alert" hidden/u)
  assert.match(js, /dom\.deleteCharacter\.hidden = !state\.isLocal/u)
  assert.match(js, /button\.hidden = !state\.isLocal \|\| !button\.dataset\.sceneId/u)
  assert.match(js, /addEventListener\('cancel'/u)
  assert.match(css, /\.aoharu-delete-character:|\.aoharu-delete-character \{/u)

  const { dom, state } = confirmFixture()
  state.isLocal = false
  const button = { hidden: false, dataset: { sceneId: '1001100171' }, closest: () => ({ dataset: {} }) }
  dom.sceneList.querySelectorAll = () => [button]
  const { syncDeleteAvailability } = extractLocalFunctions(['syncDeleteAvailability'], { dom, state })
  syncDeleteAvailability()
  assert.equal(dom.deleteCharacter.hidden, true)
  assert.equal(button.hidden, true)
  state.isLocal = true
  syncDeleteAvailability()
  assert.equal(dom.deleteCharacter.hidden, false)
  assert.equal(button.hidden, false)
  state.catalog.characters = [{ key: 'yui', name: '春花 ユイ' }]
  syncDeleteAvailability()
  assert.equal(dom.deleteCharacter.hidden, true)
})

test('删除入口:场景删除点击阻止卡片选中和播放冒泡', () => {
  const { state } = confirmFixture()
  const calls = []
  const button = { dataset: { sceneId: '1001100171', sceneTitle: '学校の屋上・黄昏時' } }
  const event = {
    target: { closest: (selector) => selector === '[data-aoharu-delete-scene]' ? button : null },
    preventDefault: () => calls.push('prevent'),
    stopPropagation: () => calls.push('stop'),
  }
  const { handleSceneDeleteClick } = extractLocalFunctions(['handleSceneDeleteClick'], {
    state,
    openDeleteConfirm: (target, trigger) => calls.push([target.kind, target.key, target.name, trigger === button]),
  })
  assert.equal(handleSceneDeleteClick(event), true)
  assert.deepEqual(calls, [
    'prevent',
    'stop',
    ['scene', '1001100171', '学校の屋上・黄昏時', true],
  ])
})

test('删除入口:确认内容说明删除范围与可重新下载', () => {
  const { dom, state } = confirmFixture()
  const trigger = { attributes: {}, setAttribute(name, value) { this.attributes[name] = value }, focus() {} }
  const { openDeleteConfirm } = extractLocalFunctions(['openDeleteConfirm'], { state, dom })

  openDeleteConfirm({ kind: 'character', key: 'yui', name: '春花 ユイ' }, trigger)
  assert.equal(dom.deleteTitle.textContent, '删除角色资源')
  assert.match(dom.deleteCopy.textContent, /全部场景片段、封面与图标、卡片和剧照/u)
  assert.match(dom.deleteCopy.textContent, /共享语音、文本条目/u)
  assert.match(dom.deleteCopy.textContent, /不可撤销，但可以重新下载/u)
  assert.equal(dom.deleteDialog.open, true)
  assert.equal(trigger.attributes['aria-expanded'], 'true')

  dom.deleteDialog.open = false
  openDeleteConfirm({ kind: 'scene', key: '1001100171' }, trigger)
  assert.equal(dom.deleteTitle.textContent, '删除场景资源')
  assert.match(dom.deleteCopy.textContent, /场景片段、封面、图标与独占语音/u)
  assert.match(dom.deleteCopy.textContent, /共享语音、文本条目及其他内容不在删除范围/u)
})

test('删除入口:角色和场景提交精确 payload,取消不提交', async () => {
  const submitted = []
  const { dom, state, dialog, calls } = confirmFixture()
  const trigger = { attributes: {}, setAttribute(name, value) { this.attributes[name] = value }, focus() { this.focused = true } }
  const startTask = async (payload) => {
    submitted.push(payload)
    return 'task-1'
  }
  const { openDeleteConfirm, submitDeleteRequest, cancelDeleteConfirm } = extractLocalFunctions(
    ['openDeleteConfirm', 'submitDeleteRequest', 'cancelDeleteConfirm'],
    { state, dom, startTask, GAME: 'aoharu' },
  )

  openDeleteConfirm({ kind: 'character', key: 'yui', name: '春花 ユイ' }, trigger)
  await submitDeleteRequest(state.deleteConfirm.target)
  openDeleteConfirm({ kind: 'scene', key: '1001100171' }, trigger)
  await submitDeleteRequest(state.deleteConfirm.target)
  assert.deepEqual(JSON.parse(JSON.stringify(submitted)), [
    { game: 'aoharu', action: 'delete', delete_characters: ['yui'] },
    { game: 'aoharu', action: 'delete', delete_stories: ['1001100171'] },
  ])

  submitted.length = 0
  cancelDeleteConfirm()
  assert.equal(dialog.open, false)
  assert.deepEqual(submitted, [])
  assert.deepEqual(calls, ['close'])
  const { handleDeleteDialogClose } = extractLocalFunctions(['handleDeleteDialogClose'], { state, dom })
  handleDeleteDialogClose()
  assert.equal(state.deleteConfirm.target, null)
  assert.equal(state.deleteConfirm.trigger, null)
  assert.equal(trigger.attributes['aria-expanded'], 'false')
  assert.equal(trigger.focused, true)
})

test('删除入口:Escape 与遮罩可取消,提交中 Escape 被阻止', () => {
  const { calls, dom, state, dialog } = confirmFixture()
  const trigger = { setAttribute() {}, focus() {} }
  const openDeleteConfirm = extractLocalFunctions(['openDeleteConfirm'], { state, dom }).openDeleteConfirm
  const { cancelDeleteConfirm, handleDeleteDialogCancel, handleDeleteDialogClick } = extractLocalFunctions(
    ['cancelDeleteConfirm', 'handleDeleteDialogCancel', 'handleDeleteDialogClick'],
    { state, dom },
  )
  openDeleteConfirm({ kind: 'scene', key: '1001100171' }, trigger)

  let prevented = false
  handleDeleteDialogCancel({ preventDefault() { prevented = true } })
  assert.equal(prevented, false)
  cancelDeleteConfirm()
  assert.equal(dialog.open, false)

  openDeleteConfirm({ kind: 'scene', key: '1001100171' }, trigger)
  handleDeleteDialogClick({
    target: dialog,
    clientX: 50,
    clientY: 60,
  })
  assert.equal(dialog.open, true)
  handleDeleteDialogClick({
    target: dialog,
    clientX: 5,
    clientY: 60,
  })
  assert.equal(dialog.open, false)

  openDeleteConfirm({ kind: 'scene', key: '1001100171' }, trigger)
  state.deleteConfirm.busy = true
  prevented = false
  handleDeleteDialogCancel({ preventDefault() { prevented = true } })
  assert.equal(prevented, true)
  cancelDeleteConfirm()
  assert.equal(dialog.open, true)
  assert.deepEqual(calls, ['close', 'close'])
})

test('删除入口:确认操作实际提交目标并跟踪任务', async () => {
  const { calls, dom, state, dialog } = confirmFixture()
  const trigger = {
    attributes: {},
    setAttribute(name, value) {
      this.attributes[name] = value
      calls.push([name, value])
    },
    focus() { calls.push('restoreFocus') },
  }
  const submissions = []
  const { closeDeleteDialog } = extractLocalFunctions(
    ['handleDeleteDialogClose', 'closeDeleteDialog'],
    { state, dom },
  )
  const { confirmDelete } = extractLocalFunctions(
    ['submitDeleteRequest', 'confirmDelete'],
    {
      state,
      dom,
      GAME: 'aoharu',
      startTask: async (payload) => {
        submissions.push(payload)
        return 'task-2'
      },
      trackDeleteTask: (id) => calls.push(['track', id]),
      setNote: (message) => calls.push(['note', message]),
      closeDeleteDialog,
      openDeleteTasks: () => calls.push('openTasks'),
    },
  )
  const open = extractLocalFunctions(['openDeleteConfirm'], { state, dom }).openDeleteConfirm

  open({ kind: 'character', key: 'yui', name: '春花 ユイ' }, trigger)
  assert.equal(await confirmDelete(), true)
  assert.deepEqual(JSON.parse(JSON.stringify(submissions)), [
    { game: 'aoharu', action: 'delete', delete_characters: ['yui'] },
  ])
  assert.deepEqual(calls, [
    ['aria-expanded', 'true'],
    ['track', 'task-2'],
    ['note', '已提交删除角色「春花 ユイ」资源。'],
    'close',
    ['aria-expanded', 'false'],
    'restoreFocus',
    'openTasks',
  ])
  assert.equal(dialog.open, false)
  assert.equal(state.deleteConfirm.target, null)
  assert.equal(trigger.attributes['aria-expanded'], 'false')
})

test('删除入口:提交中禁用按钮并阻止重复提交', async () => {
  const { calls, dom, state, dialog } = confirmFixture()
  state.deleteConfirm.target = { kind: 'scene', key: '1001100171', name: '场景标题' }
  dialog.open = true
  let resolveTask
  const submitted = []
  const { confirmDelete } = extractLocalFunctions(['confirmDelete'], {
    state,
    dom,
    submitDeleteRequest: async (target) => {
      submitted.push(target.key)
      return new Promise((resolve) => { resolveTask = resolve })
    },
    trackDeleteTask: (id) => calls.push(['track', id]),
    setNote: (message) => calls.push(['note', message]),
    closeDeleteDialog: () => dialog.close(),
    openDeleteTasks: () => calls.push('openTasks'),
  })

  const first = confirmDelete()
  assert.equal(state.deleteConfirm.busy, true)
  assert.equal(dom.deleteSubmit.disabled, true)
  assert.equal(dom.deleteSubmit.textContent, '正在提交…')
  assert.equal(dom.deleteCancel.disabled, true)
  assert.equal(await confirmDelete(), false)
  assert.deepEqual(submitted, ['1001100171'])
  resolveTask('task-1')
  assert.equal(await first, true)
  assert.equal(dialog.open, false)
  assert.deepEqual(calls[0], ['track', 'task-1'])
})

test('删除入口:后端错误保留确认层并显示原始错误', async () => {
  const { dom, state, dialog } = confirmFixture()
  state.deleteConfirm.target = { kind: 'character', key: 'yui', name: '春花 ユイ' }
  dialog.open = true
  const { confirmDelete } = extractLocalFunctions(['confirmDelete'], {
    state,
    dom,
    submitDeleteRequest: async () => { throw new Error('后端拒绝删除最后一个角色') },
  })

  assert.equal(await confirmDelete(), false)
  assert.equal(dialog.open, true)
  assert.equal(dom.deleteError.hidden, false)
  assert.equal(dom.deleteError.textContent, '后端拒绝删除最后一个角色')
  assert.equal(dom.deleteSubmit.disabled, false)
})

test('删除入口:409 冲突沿用同范围任务提示并打开任务面板', async () => {
  const { calls, dom, state, dialog } = confirmFixture()
  state.deleteConfirm.target = { kind: 'scene', key: '1001100171', name: '学校の屋上・黄昏時' }
  dialog.open = true
  const { confirmDelete } = extractLocalFunctions(['confirmDelete'], {
    state,
    dom,
    submitDeleteRequest: async () => { throw new Error('起任务失败(HTTP 409 已有任务 abc12345)') },
    setNote: (message) => calls.push(message),
    closeDeleteDialog: () => dialog.close(),
    openDeleteTasks: () => calls.push('openTasks'),
  })

  assert.equal(await confirmDelete(), true)
  assert.deepEqual(calls, ['相同范围的删除任务已在任务队列中，可在任务面板查看。', 'close', 'openTasks'])
  assert.equal(dialog.open, false)
})

test('删除任务完成:重读当前目录并移除终态跟踪', async () => {
  const { state } = confirmFixture()
  state.deleteTaskIds.add('task-3')
  const calls = []
  const { pollDeleteTasks } = extractLocalFunctions(['pollDeleteTasks'], {
    state,
    listTasks: async () => [{ id: 'task-3', state: 'done' }],
    boot: async (_sessionReady, options) => calls.push(options),
    scheduleDeleteTaskPoll: () => calls.push('schedule'),
    console: { error() {} },
  })

  await pollDeleteTasks()
  assert.equal(state.deleteTaskIds.size, 0)
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), ['schedule', { openQueryActions: false }])
})

test('删除任务刷新:没有活动代际时不触发 URL 导入动作', () => {
  assert.match(js, /if \(!active\)\s*\{[\s\S]*?if \(openQueryActions && await sessionReady\) openImportFromQuery\(\)/u)
})
