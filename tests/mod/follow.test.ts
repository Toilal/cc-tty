import { expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import { loadedFromCheckout } from '../../hooks/watcher'
import { inTerminal, WAITING_DIR, WATCHED } from './world'
import type { World } from './world'

const SECOND = 1000
const MINUTE = 60 * SECOND

const FOOTER = { plugin: 'cc-tty', component: 'SessionMode', props: { modes: [] }, surface: 'terminal' } as const

const ABOVE = {
  plugin: 'cc-tty',
  component: 'AbovePrompt',
  props: { hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 20, bodyColumns: 160, scroll: { offset: 0, bodyRows: 20 }, view: {} },
  surface: 'terminal',
} as const

const SESSIONS = { 'sessions.json': WATCHED.sessions }

/** The watcher's commands run, the session's start left out. */
const moves = (w: World) => w.ran.filter(args => args[0] === 'waiting' && !['where', 'start'].includes(args[1] ?? ''))

/** Every text of the band in the prompt's footer, in order. */
async function footer($: Engine, columns?: number): Promise<string[]> {
  const ui = await $.ui.mount({ ...FOOTER, ...(columns === undefined ? {} : { viewport: { columns, rows: 24 } }) })
  const texts = (await ui.findAll({ type: 'Text' })).map(t => t.text)
  await ui.unmount()
  return texts
}

/** The digit `6` typed in the empty prompt box, as the box then holds it: the kit
 * raises no `ui.key`, and `prompt.edit` asks the same question of a keypad digit. */
async function typeSix($: Engine): Promise<string> {
  const prompt = $.prompt as unknown as { edit: (e: object) => Promise<{ text: string }> }
  return (await prompt.edit({ text: '', cursor: 0, start: 0, end: 0, inputText: '6', key: { key: '6' } })).text
}

test('the band is drawn from the sessions, the switch and the trail the watcher wrote', async ($, on) => {
  await inTerminal($, on, { files: { ...SESSIONS, 'pending.json': WATCHED.pending, 'trail.json': WATCHED.trail } })

  expect(await footer($)).toEqual(['(Ctrl ←) ◀ api', '  web  ', 'docs ▶ (Ctrl →) ⠋ 5s', '2 sessions working', ' (Ctrl ↓) · ', '? docs', ' (Ctrl ↑)  ', '⭘', '●', '⭘'])
})

test('the countdown follows the deadline the watcher set', async ($, on) => {
  const w = await inTerminal($, on, { files: { ...SESSIONS, 'pending.json': WATCHED.pending } })

  await w.clock.advance(2 * SECOND)

  expect((await footer($))[2]).toMatch(/^docs ▶ \(Ctrl →\) . 3s$/)
})

test('a switch announced away from another session shows no countdown here', async ($, on) => {
  await inTerminal($, on, { files: { ...SESSIONS, 'pending.json': { ...WATCHED.pending, from_session: 'api-id' } } })

  expect((await footer($))[2]).toBe('docs ▶ (Ctrl →)')
})

test('a draft in the prompt box calls the announced switch off', async ($, on) => {
  const w = await inTerminal($, on, { draft: 'half a prompt', files: { ...SESSIONS, 'pending.json': WATCHED.pending } })

  expect(moves(w)).toEqual([['waiting', 'cancel', 'a draft in the prompt box']])
})

test('an edit of the prompt calls the announced switch off', async ($, on) => {
  const w = await inTerminal($, on, { files: { ...SESSIONS, 'pending.json': WATCHED.pending } })

  await typeSix($)
  await w.clock.settle()

  expect(moves(w)).toEqual([['waiting', 'cancel', 'prompt edited']])
})

test('a press on Next goes where the walking keys go, through `waiting to`', { options: { band: 'above' } }, async ($, on) => {
  const w = await inTerminal($, on, { files: SESSIONS })

  const ui = await $.ui.mount(ABOVE)
  await ui.press({ key: 'forward' })
  await ui.press({ key: 'back' })
  await ui.unmount()

  expect(moves(w)).toEqual([
    ['waiting', 'to', 'docs-id', '--from', 'web-id'],
    ['waiting', 'to', 'api-id', '--from', 'web-id'],
  ])
})

test('a press on the questions goes to the oldest one, to answer it', { options: { band: 'above' } }, async ($, on) => {
  const w = await inTerminal($, on, { files: SESSIONS })

  const ui = await $.ui.mount(ABOVE)
  await ui.press({ key: 'question' })
  await ui.unmount()

  expect(moves(w)).toEqual([['waiting', 'to', 'docs-id', '--from', 'web-id', '--answer']])
})

test('a walk from a band shown all the time pauses the switches', { options: { band: 'above', auto_switch: 'all' } }, async ($, on) => {
  const w = await inTerminal($, on, { files: SESSIONS })

  const ui = await $.ui.mount(ABOVE)
  await ui.press({ key: 'forward' })
  await ui.unmount()

  expect(moves(w)).toEqual([['waiting', 'to', 'docs-id', '--from', 'web-id', '--pause']])
})

test('a walk from a band that comes with the switches leaves them on', { options: { band: 'switches', auto_switch: 'all' } }, async ($, on) => {
  const w = await inTerminal($, on, { files: { ...SESSIONS, 'pending.json': WATCHED.pending } })

  const ui = await $.ui.mount(ABOVE)
  await ui.press({ key: 'back' })
  await ui.unmount()

  expect(moves(w)).toEqual([['waiting', 'to', 'api-id', '--from', 'web-id']])
})

test('walked by hand, the hint band says the switches are paused, with the arrows too', { options: { auto_switch: 'all' } }, async ($, on) => {
  await inTerminal($, on, { files: { ...SESSIONS, 'by-hand': '' } })

  expect(await footer($)).toContain('  switches paused')
})

test('with the keypad, the paused hint band names the key that resumes the switches', { options: { auto_switch: 'all', keyboard: 'pad' } }, async ($, on) => {
  await inTerminal($, on, { files: { ...SESSIONS, 'by-hand': '' } })

  expect(await footer($)).toContain('  switches paused · (5) ↻ Auto')
})

// Sixteen minutes of polls: past the default 5 s on a loaded machine.
test('the pause of a walk shows for 10 minutes after its last step, and no longer', { options: { auto_switch: 'all' }, timeoutMs: 30_000 }, async ($, on) => {
  const w = await inTerminal($, on, { files: { ...SESSIONS, 'by-hand': '' } })
  expect(WATCHED.byHandMs).toBe(10 * MINUTE)

  await w.clock.advance(6 * MINUTE)
  w.put('by-hand', '')
  await w.clock.advance(10 * MINUTE - 3 * SECOND)
  expect(await footer($)).toContain('  switches paused')

  await w.clock.advance(6 * SECOND)
  expect((await footer($)).join('')).not.toContain('paused')
})

test('without automatic switches, a walk pauses nothing', async ($, on) => {
  await inTerminal($, on, { files: { ...SESSIONS, 'by-hand': '' } })

  expect((await footer($)).join('')).not.toContain('paused')
})

test('↻ Auto resumes the switches at once', { options: { band: 'above', auto_switch: 'all' } }, async ($, on) => {
  const w = await inTerminal($, on, { files: { ...SESSIONS, 'by-hand': '' } })

  const ui = await $.ui.mount(ABOVE)
  await ui.press({ key: 'resume' })
  expect(await ui.find({ type: 'Button', key: 'resume' })).toBeFalsy()
  await ui.unmount()

  expect(moves(w)).toEqual([['waiting', 'resume']])
})

test('a session starting gives the watcher its options as they are now', { options: { auto_switch: 'questions', auto_switch_delay: 9, order: 'oldest' } }, async ($, on) => {
  const w = await inTerminal($, on)

  expect(w.ran).toContainEqual(['waiting', 'start', '--order', 'oldest', '--session', 'web-id', '--notify', 'all', '--auto-switch', 'questions', '--delay', '9', '--hand-over', 'ask'])
})

test('with no band to follow, a session starting still gives the watcher its options', { options: { band: 'switches', auto_switch: 'off' } }, async ($, on) => {
  const w = await inTerminal($, on)

  expect(w.ran.filter(args => args[0] === 'waiting')).toEqual([
    ['waiting', 'start', '--order', 'tabs', '--session', 'web-id', '--notify', 'all', '--auto-switch', 'off', '--delay', '3', '--hand-over', 'ask'],
  ])
})

test('outside Ghostty, a session starting asks nothing of the watcher', async ($, on) => {
  const w = await inTerminal($, on, { env: { GHOSTTY_SURFACE_ID: '' } })

  expect(w.ran.filter(args => args[0] === 'waiting')).toEqual([])
})

test('alone in Ghostty, a keypad digit is typed: no band takes it', { options: { keyboard: 'pad' } }, async ($, on) => {
  await inTerminal($, on, { files: { 'sessions.json': WATCHED.sessions.slice(1, 2) } })

  expect(await footer($)).toEqual([])
  expect(await typeSix($)).toBe('6')
})

test('with a second session, a keypad digit is the band’s: nothing is typed', { options: { keyboard: 'pad' } }, async ($, on) => {
  await inTerminal($, on, { files: SESSIONS })

  expect(await typeSix($)).toBe('')
})

test('alone, with a switch announced, a keypad digit is the band’s', { options: { keyboard: 'pad', auto_switch: 'all' } }, async ($, on) => {
  await inTerminal($, on, { files: { 'sessions.json': WATCHED.sessions.slice(1, 2), 'pending.json': WATCHED.pending } })

  expect(await typeSix($)).toBe('')
})

test('a band gone a moment ago still takes a keypad digit, a band long gone types it', { options: { keyboard: 'pad' } }, async ($, on) => {
  const w = await inTerminal($, on, { files: SESSIONS })

  w.put('sessions.json', WATCHED.sessions.slice(1, 2))
  await w.clock.advance(SECOND)
  expect(await footer($)).toEqual([])
  expect(await typeSix($)).toBe('')

  await w.clock.advance(5 * SECOND)
  expect(await typeSix($)).toBe('6')
})

test('after a load with a draft in the box, a keypad digit is typed, not taken', { options: { keyboard: 'pad' } }, async ($, on) => {
  await inTerminal($, on, { draft: 'half a prompt', files: SESSIONS })

  expect(await typeSix($)).toBe('6')
})

test('a draft emptied by an edit lets the keypad walk again', { options: { keyboard: 'pad' } }, async ($, on) => {
  await inTerminal($, on, { draft: 'half a prompt', files: SESSIONS })
  const prompt = $.prompt as unknown as { edit: (e: object) => Promise<{ text: string }> }

  await prompt.edit({ text: 'half a prompt', cursor: 13, start: 0, end: 13, inputText: '' })

  expect(await typeSix($)).toBe('')
})

test('the prompt box is read once, as the mod loads, never while it runs', async ($, on) => {
  const w = await inTerminal($, on, { files: { ...SESSIONS, 'pending.json': WATCHED.pending } })
  const atLoad = w.prompt.reads

  await w.clock.advance(10 * SECOND)

  expect(atLoad).toBe(1)
  expect(w.prompt.reads).toBe(1)
})

test('a reload asked for after the mod started reloads the plugins, once', async ($, on) => {
  const w = await inTerminal($, on, { files: SESSIONS })

  w.put('reload', (w.clock.now() + SECOND) / SECOND)
  await w.clock.advance(3 * SECOND)

  expect(w.commands.filter(c => c === 'reload-plugins')).toEqual(['reload-plugins'])
})

test('only a plugin loaded from a checkout reloads on request, never an installed one', () => {
  expect(loadedFromCheckout('/home/user/cc-tty/plugin')).toBe(true)
  expect(loadedFromCheckout('/home/user/.claude/plugins/cache/cc-tty/cc-tty/0.11.1')).toBe(false)
  expect(loadedFromCheckout('C:\\Users\\user\\.claude\\plugins\\cache\\cc-tty\\cc-tty')).toBe(false)
})

test('a reload asked for before the mod started is not its own', async ($, on) => {
  const w = await inTerminal($, on, { files: { ...SESSIONS, reload: 999 } })

  await w.clock.advance(3 * SECOND)

  expect(w.commands).not.toContain('reload-plugins')
})

test('a file of the watcher’s is read again only once it changed', async ($, on) => {
  const w = await inTerminal($, on, { files: SESSIONS })

  await w.clock.advance(5 * SECOND)
  expect(w.reads).toEqual([`${WAITING_DIR}/sessions.json`])

  w.put('sessions.json', WATCHED.sessions.slice(0, 2))
  await w.clock.advance(SECOND)
  expect(w.reads).toHaveLength(2)
  expect(await footer($)).toEqual(['(Ctrl ←) ◀ api', '  web  ', 'api ▶ (Ctrl →)', '1 session working', ' (Ctrl ↓)  ', '⭘', '●'])
})
