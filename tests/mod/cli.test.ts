import { expect, test } from 'claude-code/testing'
import { API, inTerminal, WATCHED, WEB, routes, tab, world } from './world'
import type { Setup } from './world'

const edit = (path: string) => ({ tool: 'Edit', file_path: path, old_string: 'a', new_string: 'b' }) as const
const SECOND = 1000
const MINUTE = 60 * SECOND
const IN_GHOSTTY = { GHOSTTY_SURFACE_ID: '0x2a' }

test('a route that never answers holds an edit 10 s at most', async ($, on) => {
  const w = world(on, { hanging: ['route'] })

  let result: string | undefined
  const call = $.tool.call(edit(`${API}/a.py`)).then(r => {
    result = r.result as string
  })
  await w.clock.settle()
  await w.clock.advance(10 * SECOND - 1)
  expect(result).toBeUndefined()
  await w.clock.advance(1)
  await call

  expect(result).toBe('Edit ran')
  expect(new Set(w.timeouts)).toEqual(new Set([10 * SECOND]))
})

test('a route that failed once is tried again on the next call', async ($, on) => {
  const w = world(on, { failingOnce: ['route'], answers: ['Keep working here'] })

  expect((await $.tool.call(edit(`${API}/a.py`))).result).toBe('Edit ran')
  expect(w.asked).toEqual([])

  expect((await $.tool.call(edit(`${API}/a.py`))).result).toBe('Edit ran')
  expect(w.asked).toHaveLength(1)
})

test('edits in one directory of another repository start one route', async ($, on) => {
  const w = world(on, { answers: ['Keep working here'] })

  for (const file of ['a.py', 'b.py', 'c.py']) await $.tool.call(edit(`${API}/${file}`))

  expect(routes(w)).toEqual([API])
  expect(w.asked).toHaveLength(1)
  expect(w.passed).toEqual(['Edit', 'Edit', 'Edit'])
})

test('the question offers the sessions open when it is asked', async ($, on) => {
  const setup: Setup = { answers: ['Keep working here', 'Keep working here'] }
  const w = world(on, setup)

  await $.tool.call(edit(`${API}/a.py`))
  setup.sessions = [tab('api')]
  await w.clock.advance(61 * MINUTE)
  await $.tool.call(edit(`${API}/b.py`))

  expect(routes(w)).toEqual([API, API])
  expect(w.asked.map(q => q.options)).toEqual([
    ['Keep working here', 'Open a new tab', 'Open a new Codex tab'],
    ['Keep working here', 'Send to an open tab', 'Open a new tab', 'Open a new Codex tab'],
  ])
})

test('a directory in no repository is routed again after a minute', async ($, on) => {
  const w = world(on)

  await $.tool.call(edit('/elsewhere/a.txt'))
  await $.tool.call(edit('/elsewhere/b.txt'))
  expect(routes(w)).toEqual(['/elsewhere'])

  await w.clock.advance(61 * SECOND)
  await $.tool.call(edit('/elsewhere/c.txt'))
  expect(routes(w)).toEqual(['/elsewhere', '/elsewhere'])
})

test('commands that drive Ghostty keep 60 s', async ($, on) => {
  const w = world(on, { env: IN_GHOSTTY, sessions: [tab('api')], answers: ['Send to an open tab', 'Open a new tab', 'Pane on the right'] })

  await $.tool.call({ tool: 'mcp__cc-tty__hand_over', repo_path: API, prompt: 'fix it' })
  await $.tool.call({ tool: 'mcp__cc-tty__hand_over', repo_path: API, prompt: 'fix it', where: 'new-tab' })
  await $.tool.call({ tool: 'Bash', command: 'npm run dev' })

  const timeout = (command: string) => w.timeouts[w.ran.findIndex(args => args[0] === command)]
  expect(['focus', 'open-tab', 'split', 'route'].map(timeout)).toEqual([60 * SECOND, 60 * SECOND, 60 * SECOND, 10 * SECOND])
})

test('TERM_PROGRAM=ghostty without a surface id is inside Ghostty: a command that keeps running asks', async ($, on) => {
  const w = world(on, { env: { TERM_PROGRAM: 'ghostty' }, answers: ['Run it here'] })

  expect((await $.tool.call({ tool: 'Bash', command: 'npm run dev' })).result).toBe('Bash ran')
  expect(w.asked).toHaveLength(1)
})

test('a surface id inherited under TERM_PROGRAM=vscode is outside Ghostty: the command asks nothing', async ($, on) => {
  const w = world(on, { env: { ...IN_GHOSTTY, TERM_PROGRAM: 'vscode' } })

  expect((await $.tool.call({ tool: 'Bash', command: 'npm run dev' })).result).toBe('Bash ran')
  expect(w.asked).toEqual([])
})

test('a surface id with TERM_PROGRAM=ghostty is inside Ghostty', async ($, on) => {
  const w = world(on, { env: { ...IN_GHOSTTY, TERM_PROGRAM: 'ghostty' }, answers: ['Run it here'] })

  await $.tool.call({ tool: 'Bash', command: 'npm run dev' })

  expect(w.asked).toHaveLength(1)
})

test('the band moves keep 60 s', { options: { band: 'above' } }, async ($, on) => {
  const w = await inTerminal($, on, { files: { 'sessions.json': WATCHED.sessions } })

  const ui = await $.ui.mount({
    plugin: 'cc-tty',
    component: 'AbovePrompt',
    props: { hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 20, bodyColumns: 100, scroll: { offset: 0, bodyRows: 20 }, view: {} },
    surface: 'terminal',
  })
  await ui.press({ key: 'back' })
  await ui.unmount()

  const move = w.ran.findIndex(args => args[1] === 'to')
  expect(w.ran[move]).toEqual(['waiting', 'to', 'api-id', '--from', 'web-id'])
  expect(w.timeouts[move]).toBe(60 * SECOND)
})

test('a failing `waiting where` leaves the session start alone', async ($, on) => {
  const w = world(on, { env: IN_GHOSTTY, failing: ['waiting'] })
  on('tool.register', (_, e) => ({ value: { tool: `mcp__cc-tty__${e.name}` } }))
  on('session.messages', () => ({ value: [] }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))

  await expect($.session.start({ cwd: WEB, surface: 'terminal', isInteractive: true })).resolves.toEqual({ cwd: WEB })
  expect(w.ran.map(args => args.slice(0, 2))).toContainEqual(['waiting', 'where'])
  expect(w.ran.map(args => args.slice(0, 2))).not.toContainEqual(['waiting', 'start'])
})
