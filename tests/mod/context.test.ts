import type { On } from 'claude-code'
import { expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import { settledBy } from '../../hooks/context'
import { API, CHOICES, CHOICES_WITH_TAB, WEB, opened, tab, world } from './world'
import type { Setup } from './world'

const DOCS = '/work/docs'
const MINUTE = 60_000
const EVERYWHERE = 'Keep working here, for every repository'
const HAND_OVER = 'mcp__cc-tty__hand_over'
const edit = (root: string) => ({ tool: 'Edit', file_path: `${root}/a.py`, old_string: 'a', new_string: 'b' }) as const
const bash = (command: string) => ({ tool: 'Bash', command }) as const
const handOver = (where?: string, root = API) =>
  ({ tool: HAND_OVER, repo_path: root, prompt: 'Fix the login test.', ...(where ? { where } : {}) }) as const

/** A session whose user can write (`says`). */
function talking($: Engine, on: On, setup: Setup = {}) {
  on('prompt.submit', (_, e) => ({ text: e.text }))
  const w = world(on, setup)
  return { ...w, says: (text: string) => $.prompt.submit({ text, wait: false, origin: { kind: 'composer' } }) }
}

test('the context keeping all the work here, no other repository asks, and it is read once', async ($, on) => {
  const w = talking($, on, { context: 'everywhere' })
  await w.says('do everything in this tab')

  await $.tool.call(edit(API))
  await $.tool.call(edit(DOCS))
  await $.tool.call(bash('git -C /work/lib push origin origin/main:refs/heads/release/v1'))
  await $.tool.call(bash('cd /work/lib && git merge origin/main && git commit -am x && git push'))
  await w.clock.advance(61 * MINUTE)
  await $.tool.call(edit(API))

  expect(w.asked).toEqual([])
  expect(w.contextRead).toHaveLength(1)
  expect(w.passed).toEqual(['Edit', 'Edit', 'Bash', 'Bash', 'Edit'])
})

test('the model is asked about the repository, by meaning, a request to work alone meaning here', async ($, on) => {
  const w = world(on, { context: 'everywhere' })

  await $.tool.call(edit(API))

  expect(w.contextRead[0]).toContain(API)
  expect(w.contextRead[0]).toContain('in whatever words and language')
  expect(w.contextRead[0]).toMatch(/everywhere: .*asked you to work on your own, or not to be disturbed/)
  expect(w.contextRead[0]).toMatch(/unsaid: .*whenever you hesitate/)
})

test('once the user writes again, the context is read anew', async ($, on) => {
  const setup: Setup = { context: 'everywhere' }
  const w = talking($, on, setup)

  await $.tool.call(edit(API))
  setup.context = 'unsaid'
  await w.says('ask me again from now on')
  await $.tool.call(edit(DOCS))

  expect(w.contextRead).toHaveLength(2)
  expect(w.asked).toHaveLength(1)
})

for (const kind of ['task-notification', 'scheduled-trigger', 'peer', 'plugin'] as const) {
  test(`a text that is not the user's (${kind}) has nothing read anew`, async ($, on) => {
    const w = talking($, on, { context: 'everywhere' })

    await $.tool.call(edit(API))
    await $.prompt.submit({ text: 'done', wait: false, origin: { kind, ...(kind === 'plugin' ? { name: 'x' } : {}) } as never })
    await $.tool.call(edit(DOCS))

    expect(w.contextRead).toHaveLength(1)
  })
}

test('a prompt typed over a turn counts once it joins the conversation too', async ($, on) => {
  const w = talking($, on, { context: 'everywhere' })

  await w.says('do docs in a new tab')
  await $.tool.call(edit(API))
  await $.session.append({
    message: { type: 'attachment', name: 'queued_command', role: 'user', content: [{ type: 'text', text: 'do docs in a new tab' }] },
    door: 'attachment',
    origin: { kind: 'composer' },
    uuid: 'u1',
  } as never)
  await $.tool.call(edit(DOCS))

  expect(w.contextRead).toHaveLength(2)
})

test('the context keeping one repository here says nothing of another', async ($, on) => {
  const setup: Setup = { context: 'here' }
  const w = world(on, setup)

  await $.tool.call(edit(API))
  await $.tool.call(edit(API))
  expect(w.contextRead).toHaveLength(1)
  expect(w.asked).toEqual([])

  setup.context = 'unsaid'
  await $.tool.call(edit(DOCS))
  expect(w.contextRead).toHaveLength(2)
  expect(w.contextRead[1]).toContain(DOCS)
  expect(w.asked).toHaveLength(1)
})

const TABS: [string, string][] = [
  ['new-tab', 'Open a new tab'],
  ['open-tab', 'Send to an open tab'],
  ['codex-tab', 'Open a new Codex tab'],
]

for (const [word, label] of TABS) {
  test(`the context sending the work to a tab (${word}) still asks, that tab first`, async ($, on) => {
    const w = world(on, { context: word, sessions: [tab('api')] })

    await $.tool.call(edit(API))

    expect(w.asked).toHaveLength(1)
    expect(w.asked[0]?.options[0]).toBe(label)
    expect(w.asked[0]?.options).toHaveLength(4)
    expect(opened(w)).toEqual([])
  })
}

for (const context of ['unsaid', 'refuse', '', 'maybe', 'unchanged', 'everywhere, since they asked for it', 'constructor']) {
  test(`the context read as "${context}" asks`, async ($, on) => {
    const w = world(on, { context })

    await $.tool.call(edit(API))

    expect(w.contextRead).toHaveLength(1)
    expect(w.asked.map(q => q.options)).toEqual([CHOICES])
  })
}

test('a reading that takes more than 15 seconds asks', async ($, on) => {
  const w = world(on, { context: 'hang' })

  const call = $.tool.call(edit(API))
  await w.clock.settle()
  await w.clock.advance(14_000)
  expect(w.asked).toEqual([])
  await w.clock.advance(1_000)
  await call

  expect(w.asked).toHaveLength(1)
})

test('a reply is one of the words alone, whatever its case or punctuation', () => {
  expect(settledBy('**Everywhere**.\n')).toBe('everywhere')
  expect(settledBy('`codex-tab`')).toBe('codex-tab')
  expect(settledBy('not here')).toBe(undefined)
})

test('the context is not read for a repository kept here, a temporary one or a subagent', async ($, on) => {
  const setup: Setup = { answers: ['Keep working here'] }
  const w = world(on, setup)
  await $.tool.call(edit(API))
  await $.tool.call(edit(API))
  expect(w.contextRead).toHaveLength(1)

  await $.tool.call({ ...edit(DOCS), agentId: 'a1' })
  setup.temporary = true
  await $.tool.call(edit('/work/clone'))
  expect(w.contextRead).toHaveLength(1)
})

test('with nobody to answer, the context is not read', async ($, on) => {
  const w = world(on)
  on('tool.register', (_, e) => ({ value: { tool: `mcp__cc-tty__${e.name}` } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: WEB, surface: 'terminal', isInteractive: false })

  expect((await $.tool.call(edit(API))).result).toBe('Edit ran')
  expect(w.contextRead).toEqual([])
})

test('hand_over without where does the work here when the context says so, and reads nothing with where', async ($, on) => {
  const w = world(on, { context: 'everywhere' })

  expect((await $.tool.call(handOver())).result).toStartWith('The user wants this done here, in this session.')
  expect(w.asked).toEqual([])

  await $.tool.call(handOver('new-tab', DOCS))
  expect(w.contextRead).toHaveLength(1)
  expect(w.asked[0]?.options).toEqual(['Open a new tab', 'Keep working here', 'Open a new Codex tab'])
})

test('a repository handed over asks unread until the user writes, then only what they said since counts', async ($, on) => {
  const setup: Setup = { context: 'everywhere', answers: ['Open a new tab', 'Open a new tab'] }
  const w = talking($, on, setup)
  await $.tool.call(edit(DOCS))
  await $.tool.call(handOver('new-tab'))

  expect((await $.tool.call(edit(API))).deny).toContain('handed the work on /work/api over')
  expect(w.contextRead).toHaveLength(1)

  await w.says('finish it here')
  await $.tool.call(edit(DOCS))
  expect((await $.tool.call(edit(API))).result).toBe('Edit ran')
  expect(w.contextRead).toHaveLength(3)
  expect(w.contextRead[1]).not.toContain('handed over to another tab earlier')
  expect(w.contextRead[2]).toContain('handed over to another tab earlier')
})

for (const [word, elsewhere] of [['everywhere', 'asks nothing'], ['here', 'is read']] as const) {
  test(`a repository sent to a tab, then said to be done here (${word}), is read once; another ${elsewhere}`, async ($, on) => {
    const setup: Setup = { answers: ['Open a new tab'] }
    const w = talking($, on, setup)
    await $.tool.call(edit(API))

    setup.context = word
    await w.says('finish it here')
    for (let i = 0; i < 3; i++) expect((await $.tool.call(edit(API))).result).toBe('Edit ran')
    expect(w.contextRead).toHaveLength(2)

    await $.tool.call(edit(DOCS))
    expect(w.contextRead).toHaveLength(word === 'here' ? 3 : 2)
    expect(w.asked).toHaveLength(1)
  })
}

test('a repository sent to a tab, then kept here from the question, is no longer said to be in a tab', async ($, on) => {
  const w = talking($, on, { answers: ['Open a new tab', 'Keep working here'] })
  await $.tool.call(edit(API))
  await $.tool.call(edit(API))

  await w.clock.advance(61 * MINUTE)
  await w.says('go on')
  await $.tool.call(edit(API))

  expect(w.contextRead).toHaveLength(2)
  expect(w.contextRead[1]).not.toContain('handed over to another tab earlier')
})

test('a repository sent to a tab is known as such by a mod loaded again', async ($, on) => {
  const w = world(on, { context: 'everywhere' })
  on('state.get', (_, e) => ({
    value: e.key === 'sentToTab' ? { value: [API], version: 1 } : { value: undefined, version: 0 },
  }))

  await $.tool.call(edit(API))
  await $.tool.call(edit(DOCS))

  expect(w.contextRead[0]).toContain('handed over to another tab earlier')
  expect(w.contextRead).toHaveLength(1)
})

test('a repository sent to a tab is kept with the conversation', async ($, on) => {
  world(on, { answers: ['Open a new tab'] })
  const kept: unknown[] = []
  on('state.set', (_, e, next) => {
    kept.push([e.key, e.value, e.lasts])
    return next(e)
  })

  await $.tool.call(edit(API))

  expect(kept).toEqual([['sentToTab', [API], 'transcript']])
})

test('an answer in the user\'s own words is read with the rest of the context', async ($, on) => {
  const setup: Setup = { answers: ['stay here, for everything'] }
  const w = world(on, setup)

  expect((await $.tool.call(edit(API))).deny).toContain('"stay here, for everything"')
  setup.context = 'everywhere'
  expect((await $.tool.call(edit(API))).result).toBe('Edit ran')
  expect(w.asked).toHaveLength(1)
})

test('words typed about a repository just sent to a tab are read too', async ($, on) => {
  const setup: Setup = { answers: ['Open a new tab', 'finish it here after all'] }
  const w = world(on, setup)
  await $.tool.call(edit(API))
  expect((await $.tool.call(edit(API))).deny).toContain('"finish it here after all"')

  setup.context = 'here'
  expect((await $.tool.call(edit(API))).result).toBe('Edit ran')
  expect(w.asked).toHaveLength(2)
})

test('words typed when a tab was asked for undo what the context said before', async ($, on) => {
  const setup: Setup = { context: 'everywhere', answers: ['wait for the release'] }
  const w = world(on, setup)
  await $.tool.call(edit(API))
  await $.tool.call(handOver('new-tab'))

  setup.context = 'unsaid'
  await $.tool.call(edit(API))
  expect(w.contextRead).toHaveLength(2)
  expect(w.asked).toHaveLength(2)
})

test('"Keep working here, for every repository" ends the questions for the session', async ($, on) => {
  const w = talking($, on, { answers: [EVERYWHERE] })

  expect((await $.tool.call(edit(API))).result).toBe('Edit ran')
  await w.clock.advance(61 * MINUTE)
  await w.says('go on')
  await $.tool.call(edit(API))
  await $.tool.call(edit(DOCS))
  expect((await $.tool.call(handOver(undefined, DOCS))).result).toStartWith('The user wants this done here')

  expect(w.asked).toHaveLength(1)
  expect(w.contextRead).toHaveLength(1)
})

test('the choice for every repository is kept with the conversation', async ($, on) => {
  const w = world(on, { answers: [EVERYWHERE] })
  const kept: unknown[] = []
  on('state.set', (_, e, next) => {
    kept.push([e.key, e.value, e.lasts])
    return next(e)
  })

  await $.tool.call(edit(API))

  expect(w.asked).toHaveLength(1)
  expect(kept).toEqual([['keptEverywhere', { but: [] }, 'transcript']])
})

test('a mod loaded on a conversation kept here for every repository asks nothing but for the one sent to a tab', async ($, on) => {
  const w = world(on)
  on('state.get', (_, e) => ({
    value: e.key === 'keptEverywhere' ? { value: { but: [DOCS] }, version: 1 } : { value: undefined, version: 0 },
  }))

  await $.tool.call(edit(API))
  expect(w.asked).toEqual([])
  expect(w.contextRead).toEqual([])

  await $.tool.call(edit(DOCS))
  expect(w.asked).toHaveLength(1)
})

test('kept here for every repository, a tab asked for still wins, for its repository alone', async ($, on) => {
  const w = world(on, { answers: [EVERYWHERE, 'Open a new tab'] })
  await $.tool.call(edit(API))

  await $.tool.call(handOver('new-tab'))
  expect(w.asked[1]?.options[0]).toBe('Open a new tab')

  await $.tool.call(edit(DOCS))
  expect(w.asked).toHaveLength(2)
  await $.tool.call(edit(API))
  expect(w.asked).toHaveLength(3)
})

test('kept here for every repository, a tab asked for then kept here changes nothing', async ($, on) => {
  const w = world(on, { answers: [EVERYWHERE, 'Keep working here'] })
  await $.tool.call(edit(API))
  await $.tool.call(handOver('new-tab'))
  await $.tool.call(edit(API))

  expect(w.asked).toHaveLength(2)
})

test('with a tab open, the question keeps four choices, a new tab\'s agent asked next', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Open a new tab', 'Codex'] })

  await $.tool.call(edit(API))

  expect(w.asked.map(q => q.options)).toEqual([CHOICES_WITH_TAB, ['Claude', 'Codex']])
  expect(w.asked[1]?.question).toBe('Which agent should the new tab on api run?')
  expect(opened(w)[0]?.slice(0, 4)).toEqual(['open-tab', API, '--agent', 'codex'])
})

test('with a tab open, a new tab for Claude opens as with none', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Open a new tab', 'Claude'] })

  await $.tool.call(edit(API))

  expect(opened(w)[0]?.at(-1)).toBe('--handed-over-by=web-id')
})

test('words typed for the new tab\'s agent open nothing', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Open a new tab', 'neither'] })

  expect((await $.tool.call(edit(API))).deny).toContain('"neither"')
  expect(opened(w)).toEqual([])
})
