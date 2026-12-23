import { expect, test } from 'claude-code/testing'
import { API, CHOICES, CHOICES_WITH_TAB, opened, tab, world } from './world'
import type { Setup } from './world'

const HAND_OVER = 'mcp__cc-tty__hand_over'
const TASK = 'fix the login test'
const GONE = { isDelivered: false, reason: 'gone' } as const
const HEADING = 'Task handed over from the Claude session on /work/web (sent by that session, not typed here by the user):'
const EDIT = { tool: 'Edit', file_path: `${API}/a.py`, old_string: 'a', new_string: 'b' } as const
const IN_WORDS = 'No, do not touch that repository'
const MINUTE = 60_000

const handOver = (where?: 'new-tab' | 'open-tab' | 'codex-tab', prompt = TASK) => ({
  tool: HAND_OVER,
  repo_path: API,
  prompt,
  ...(where ? { where } : {}),
}) as const

test('to a new tab, open-tab runs once with the task as one argument', async ($, on) => {
  const w = world(on, { answers: ['Open a new tab'] })

  const r = await $.tool.call(handOver())

  expect(r.result).toBe(
    `Handed over to a new terminal tab on ${API}. Do not do that work here: that session reports back here as it goes.`,
  )
  expect(w.asked.map(q => q.options)).toEqual([CHOICES])
  expect(opened(w)).toHaveLength(1)
  const [command] = opened(w)
  expect(command).toHaveLength(4)
  expect(command?.slice(0, 2)).toEqual(['open-tab', API])
  expect(command?.[2]).toStartWith(`--prompt=${HEADING}\n\n${TASK}\n\nKeep the Claude session on /work/web posted`)
  expect(command?.[2]).toContain('mcp__cc-tty__report_back tool, session_id "web-id"')
  expect(command?.[2]).not.toContain('SendMessage')
  expect(command?.[3]).toBe('--handed-over-by=web-id')
})

test('the new tab is said to take the repository\'s name alone', async ($, on) => {
  const w = world(on, { answers: ['Open a new tab'] })

  await $.tool.call(handOver())

  expect(w.asked[0]?.descriptions[2]).toStartWith('A new Claude session on api, named after it, starts in a terminal tab')
})

test('parent_in_name on, the new tab is said and asked to be named after both', { options: { parent_in_name: true } }, async ($, on) => {
  const w = world(on, { answers: ['Open a new tab', 'Open a new tab'] })

  await $.tool.call(handOver())
  await $.tool.call(EDIT)

  for (const { descriptions } of w.asked) {
    expect(descriptions[2]).toStartWith('A new Claude session on api, named after this one and it ("… > api"; ')
  }
  expect(opened(w).map(c => c.slice(3))).toEqual([
    ['--handed-over-by=web-id', '--parent-in-name'],
    ['--handed-over-by=web-id', '--parent-in-name'],
  ])
})

test('to a new tab on a bare repository, open-tab runs in the worktree the route names', async ($, on) => {
  const w = world(on, { answers: ['Open a new tab'], directory: '/work/api-feature' })

  await $.tool.call(handOver())

  expect(opened(w)[0]?.slice(0, 2)).toEqual(['open-tab', '/work/api-feature'])
})

test('a task starting with a dash stays one --prompt= argument', async ($, on) => {
  const w = world(on, { answers: ['Open a new tab'] })

  await $.tool.call(handOver('new-tab', '--name=api do it'))

  expect(w.asked).toHaveLength(1)
  expect(opened(w)[0]?.[2]).toStartWith(`--prompt=${HEADING}\n\n--name=api do it\n\n`)
})

test('to an open tab, the task is sent to its session, whose tab comes to the front', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Send to an open tab'] })

  const r = await $.tool.call(handOver())

  expect(w.sent.map(s => s.to)).toEqual(['api-id'])
  expect(w.sent[0]?.text).toStartWith(`${HEADING}\n\n${TASK}\n\nKeep the Claude session on /work/web posted`)
  expect(opened(w)).toEqual([['focus', 'api-id']])
  expect(r.result).toBe(
    `Handed over to the open Claude tab "api (api)" on ${API}. Do not do that work here: that session reports back here as it goes.`,
  )
})

test('a failing open-tab denies the call with the failure', async ($, on) => {
  world(on, { answers: ['Open a new tab'], failing: ['open-tab'] })

  const r = await $.tool.call(handOver())

  expect(r).toEqual({
    deny:
      `cc-tty: the hand-over failed: the user chose a new terminal tab for the work on ${API}, which could not ` +
      'be opened (cc-tty: open-tab failed). Do not do that work from this session: ask the user how to proceed.',
  })
})

test('through the guard, a new tab that fails to open denies the edit, and nothing is kept here', async ($, on) => {
  const w = world(on, { answers: ['Open a new tab', 'Keep working here'], failingOnce: ['open-tab'] })

  const r = await $.tool.call(EDIT)

  expect(r.deny).toStartWith(`cc-tty: the hand-over failed: the user chose a new terminal tab for the work on ${API}`)
  expect(r.deny).toEndWith('ask the user how to proceed.')
  expect(w.passed).toEqual([])

  expect((await $.tool.call(EDIT)).result).toBe('Edit ran')
  expect(w.asked).toHaveLength(2)
})

test('through the guard, a new tab that never opens denies the edit once its time is up', async ($, on) => {
  const w = world(on, { answers: ['Open a new tab'], hanging: ['open-tab'] })

  let denied: string | undefined
  const call = $.tool.call(EDIT).then(r => {
    denied = r.deny
  })
  await w.clock.settle()
  await w.clock.advance(MINUTE)
  await call

  expect(denied).toStartWith('cc-tty: the hand-over failed')
  expect(w.passed).toEqual([])
})

test('a task of three lines shows whole in the question', async ($, on) => {
  const w = world(on, { answers: ['Keep working here'] })
  const task = 'Fix the login test.\nRun the suite.\nOpen a pull request.'

  await $.tool.call(handOver(undefined, task))

  expect(w.asked[0]?.question).toBe(`This is work on api, outside web, with this task:\n\n${task}\n\nWhere should it be done?`)
})

test('a long task is shown whole: a new tab starts a session on every word of it', async ($, on) => {
  const w = world(on, { answers: ['Open a new tab'] })
  const task = `Fix the login test. ${'x'.repeat(1000)}\n${Array.from({ length: 30 }, (_, i) => `step ${i + 1}`).join('\n')}\nThen delete the old fixtures.`

  await $.tool.call(handOver(undefined, task))

  expect(w.asked[0]?.question).toBe(`This is work on api, outside web, with this task:\n\n${task}\n\nWhere should it be done?`)
  expect(opened(w)[0]?.[2]).toContain('Then delete the old fixtures.')
})

test('a task too long for the dialog shows by its ends, whole in the conversation, and goes whole', async ($, on) => {
  const w = world(on, { answers: ['Open a new tab'] })
  const task = `Fix the login test. ${'x'.repeat(4000)} Then delete the old fixtures.`

  const r = await $.tool.call(handOver('new-tab', task))

  expect(r.result).toStartWith('Handed over to a new terminal tab')
  const question = w.asked[0]?.question ?? ''
  expect(question).toStartWith('This is work on api, outside web, with this task:\n\nFix the login test.')
  expect(question).toContain('is in the conversation above')
  expect(question).toEndWith('Then delete the old fixtures.\n\nWhere should it be done?')
  expect(w.logged.join('')).toContain(task)
  expect(opened(w)[0]?.[2]).toContain(task)
})

test('a question Claude Code refuses to show is no answer: the hand-over is denied', async ($, on) => {
  const w = world(on, { directory: `${API}/${'d'.repeat(2000)}` })

  const r = await $.tool.call(handOver('new-tab'))

  expect(r.deny).toBe('cc-tty: the hand-over failed; ask the user how to proceed.')
  expect(w.asked).toEqual([])
  expect(opened(w)).toEqual([])
})

test('an answer in the user\'s own words denies the hand-over with them, and keeps nothing here', async ($, on) => {
  const w = world(on, { answers: [IN_WORDS, 'Keep working here'] })

  const r = await $.tool.call(handOver())

  expect(r.deny).toContain(`answered in their own words: "${IN_WORDS}"`)
  expect(opened(w)).toEqual([])

  expect((await $.tool.call(EDIT)).result).toBe('Edit ran')
  expect(w.asked).toHaveLength(2)
})

test('through the guard, an answer in the user\'s own words denies the edit, and the next one asks again', async ($, on) => {
  const w = world(on, { answers: [IN_WORDS, IN_WORDS] })

  expect((await $.tool.call(EDIT)).deny).toContain(`"${IN_WORDS}"`)
  expect((await $.tool.call(EDIT)).deny).toContain(`"${IN_WORDS}"`)

  expect(w.asked).toHaveLength(2)
  expect(w.passed).toEqual([])
  expect(opened(w)).toEqual([])
})

test('an answer in the user\'s own words to which tab gets the task sends nothing', async ($, on) => {
  const w = world(on, { sessions: [tab('api'), tab('api2')], answers: ['Send to an open tab', 'the one I use for reviews'] })

  const r = await $.tool.call(handOver())

  expect(r.deny).toContain('"the one I use for reviews"')
  expect(w.sent).toEqual([])
})

test('a dismissed question keeps the work here for the hour, as "Keep working here" does', async ($, on) => {
  const w = world(on, { answers: [undefined] })

  expect((await $.tool.call(EDIT)).result).toBe('Edit ran')
  expect((await $.tool.call(EDIT)).result).toBe('Edit ran')

  expect(w.asked).toHaveLength(1)
})

test('undelivered: no focus, and the user is asked again, told which tab and why', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Send to an open tab', 'Keep working here'], send: () => GONE })

  const r = await $.tool.call(handOver())

  expect(opened(w)).toEqual([])
  expect(w.asked[1]?.question).toBe('api (api) could not be reached (gone). Where should the work on api be done?')
  expect(w.asked[1]?.options).toEqual(CHOICES)
  expect(r.result).toBe(
    'The user wants this done here, in this session. Go ahead with it. ' +
      'The task could not be delivered to the open tab "api (api)" (gone).',
  )
})

test('undelivered, then a new tab: open-tab runs with the task', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Send to an open tab', 'Open a new tab'], send: () => GONE })

  const r = await $.tool.call(handOver())

  expect(opened(w).map(c => c.slice(0, 2))).toEqual([['open-tab', API]])
  expect(opened(w)[0]?.[2]).toStartWith(`--prompt=${HEADING}\n\n${TASK}`)
  expect(r.result).toStartWith(
    `Handed over to a new terminal tab on ${API}. The task could not be delivered to the open tab "api (api)" (gone).`,
  )
})

test('a send that rejects is asked again too, not a failed hand-over', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Send to an open tab', 'Keep working here'], send: () => 'reject' })

  const r = await $.tool.call(handOver())

  expect(w.asked).toHaveLength(2)
  expect(w.asked[1]?.question).toStartWith('api (api) could not be reached (')
  expect(opened(w)).toEqual([])
  expect(r.result).toStartWith('The user wants this done here, in this session. Go ahead with it.')
})

test('a dismissed second question keeps the work here', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Send to an open tab', undefined], send: () => GONE })

  const r = await $.tool.call(handOver())

  expect(w.asked).toHaveLength(2)
  expect(r.result).toStartWith('The user wants this done here, in this session. Go ahead with it.')
})

test('where open-tab is offered first, and asked again after a failure', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Send to an open tab', 'Keep working here'], send: () => GONE })

  const r = await $.tool.call(handOver('open-tab'))

  expect(w.sent).toHaveLength(1)
  expect(w.asked[0]?.options[0]).toBe('Send to an open tab')
  expect(w.asked.map(q => q.question).slice(1)).toEqual([
    'api (api) could not be reached (gone). Where should the work on api be done?',
  ])
  expect(r.result).toContain('(gone)')
})

test('an unreachable tab leaves the others to pick from', async ($, on) => {
  const w = world(on, {
    sessions: [tab('api'), tab('api2')],
    answers: ['Send to an open tab', 'api (api)', 'Send to an open tab'],
    send: to => (to === 'api-id' ? GONE : { isDelivered: true }),
  })

  const r = await $.tool.call(handOver())

  expect(w.sent.map(s => s.to)).toEqual(['api-id', 'api2-id'])
  expect(w.asked.map(q => q.options)).toEqual([
    CHOICES_WITH_TAB,
    ['api (api)', 'api2 (api)'],
    CHOICES_WITH_TAB,
  ])
  expect(opened(w)).toEqual([['focus', 'api2-id']])
  expect(r.result).toStartWith(
    `Handed over to the open Claude tab "api2 (api)" on ${API}. The task could not be delivered to the open tab "api (api)" (gone).`,
  )
})

test('through the guard, undelivered then kept here: the edit goes through, and is remembered', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Send to an open tab', 'Keep working here'], send: () => GONE })
  const edit = { tool: 'Edit', file_path: `${API}/a.py`, old_string: 'a', new_string: 'b' } as const

  expect((await $.tool.call(edit)).result).toBe('Edit ran')
  expect((await $.tool.call(edit)).result).toBe('Edit ran')

  expect(opened(w)).toEqual([])
  expect(w.asked).toHaveLength(2)
  expect(w.passed).toEqual(['Edit', 'Edit'])
})

test('through the guard, undelivered then a new tab: the edit is denied, naming the tab', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Send to an open tab', 'Open a new tab'], send: () => GONE })

  const r = await $.tool.call({ tool: 'Write', file_path: `${API}/a.py`, content: '' })

  expect(r.deny).toStartWith(
    `cc-tty: the user handed the work on ${API} over to a new terminal tab on ${API}, with their last prompt. ` +
      'The task could not be delivered to the open tab "api (api)" (gone). ',
  )
  expect(opened(w).map(c => c[0])).toEqual(['open-tab'])
  expect(w.passed).toEqual([])
})

const SOCKET = 'uds:/run/user/1000/cc-socks/42.sock'
/** A session of another Claude account: Claude Code reaches it at its socket only. */
const otherAccount = (to: string) => (to === SOCKET ? { isDelivered: true as const } : GONE)

test('a tab Claude Code cannot reach by its id gets the task at its socket', async ($, on) => {
  const w = world(on, {
    sessions: [tab('api')],
    answers: ['Send to an open tab'],
    send: otherAccount,
    addresses: { 'api-id': SOCKET },
  })

  const r = await $.tool.call(handOver())

  expect(w.sent.map(s => s.to)).toEqual(['api-id', SOCKET])
  expect(w.ran).toContainEqual(['address', 'api-id'])
  expect(w.asked).toHaveLength(1)
  expect(r.result).toStartWith(`Handed over to the open Claude tab "api (api)" on ${API}.`)
})

test('a tab reached by its id is not looked up by its socket', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Send to an open tab'], addresses: { 'api-id': SOCKET } })

  await $.tool.call(handOver())

  expect(w.sent.map(s => s.to)).toEqual(['api-id'])
  expect(w.ran.filter(args => args[0] === 'address')).toEqual([])
})

test('with no socket either, the tab is unreachable for the reason its id gave', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], answers: ['Send to an open tab', 'Keep working here'], send: () => GONE })

  const r = await $.tool.call(handOver())

  expect(w.sent.map(s => s.to)).toEqual(['api-id'])
  expect(r.result).toContain('"api (api)" (gone)')
})

const FROM_PLUGIN = { kind: 'peer', plugin: 'cc-tty' } as const
const HOUR = 60 * 60 * 1000
const WORKED = 'Already worked on a task with this session. '

/** The tab question's options, as asked after "Send to an open tab". */
const tabsOffered = (w: { asked: { question: string; options: string[] }[] }) =>
  w.asked.filter(q => q.question.startsWith('Which Claude session')).map(q => q.options)

/** `text` as Claude Code hands on a message from the session of pid `pid`. */
const fromPid = (pid: number, text: string) =>
  'Another Claude session sent a message:\n' +
  `<cross-session-message from="uds:/run/user/1000/cc-socks/${pid}.sock" from-name="api" from-mode="prompting" from-plugin="cc-tty">\n` +
  `${text}\n</cross-session-message>\n\nThis came from another Claude session — not typed by your user.`

const REPORT = 'Done: the task handed over to the Claude session on /work/web:\n\nfixed'

test('the tab a task was delivered to is offered first next time, recommended', async ($, on) => {
  const w = world(on, {
    sessions: [tab('api'), tab('api2'), tab('api3')],
    answers: ['Send to an open tab', 'api2 (api)', 'Send to an open tab', 'api2 (api) (Recommended)'],
  })

  await $.tool.call(handOver())
  await $.tool.call(handOver())

  expect(w.sent.map(s => s.to)).toEqual(['api2-id', 'api2-id'])
  expect(tabsOffered(w)).toEqual([
    ['api (api)', 'api2 (api)', 'api3 (api)'],
    ['api2 (api) (Recommended)', 'api (api)', 'api3 (api)'],
  ])
  const question = w.asked[3]
  expect(question?.descriptions[0]).toBe(`${WORKED}default account, in ${API}`)
  expect(question?.descriptions[1]).toBe(`default account, in ${API}`)
})

test('a session opened in a new tab for a task of this one is offered first', async ($, on) => {
  const child = { ...tab('api3'), handed_over_by: 'web-id' }
  const w = world(on, { sessions: [tab('api'), { ...tab('api2'), handed_over_by: 'docs-id' }, child], answers: ['Send to an open tab'] })

  await $.tool.call(handOver())

  expect(tabsOffered(w)).toEqual([['api3 (api) (Recommended)', 'api (api)', 'api2 (api)']])
})

test('the session that opened this tab for a task is offered first', async ($, on) => {
  const w = world(on, {
    sessions: [tab('api'), tab('api2')],
    answers: ['Send to an open tab'],
    env: { CC_TTY_HANDED_OVER_BY: 'api2-id' },
  })

  await $.tool.call(handOver())

  expect(tabsOffered(w)).toEqual([['api2 (api) (Recommended)', 'api (api)']])
})

test('the session that sent this one a task is offered first', async ($, on) => {
  const w = world(on, { sessions: [tab('api'), tab('api2')], answers: ['Send to an open tab'] })
  on('session.receive', (_, e) => ({ text: e.text }))
  const task =
    'Task handed over from the Claude session on /work/api (sent by that session, not typed here by the user):\n\n' +
    'fix it\n\nKeep the Claude session on /work/api posted with the mcp__cc-tty__report_back tool, session_id "api2-id": ' +
    'a short report at each important step.'

  await $.session.receive({ origin: FROM_PLUGIN, text: task })
  await $.tool.call(handOver())

  expect(tabsOffered(w)).toEqual([['api2 (api) (Recommended)', 'api (api)']])
})

test('the session that sent this one a report is offered first, found by its pid', async ($, on) => {
  const w = world(on, {
    sessions: [{ ...tab('api'), pid: 41 }, { ...tab('api2'), pid: 42 }],
    answers: ['Send to an open tab'],
  })
  on('session.receive', (_, e) => ({ text: e.text }))

  await $.session.receive({ origin: FROM_PLUGIN, text: fromPid(42, REPORT) })
  await $.tool.call(handOver())

  expect(tabsOffered(w)).toEqual([['api2 (api) (Recommended)', 'api (api)']])
})

test("a report's pid held by a session started after it links nothing", async ($, on) => {
  const later = { ...tab('api2'), pid: 42, started_at: (1_000_000 + HOUR) / 1000 }
  const w = world(on, { sessions: [{ ...tab('api'), pid: 41 }, later], answers: ['Send to an open tab'] })
  on('session.receive', (_, e) => ({ text: e.text }))

  await $.session.receive({ origin: FROM_PLUGIN, text: fromPid(42, REPORT) })
  await w.clock.advance(2 * HOUR)
  await $.tool.call(handOver())

  expect(tabsOffered(w)).toEqual([['api (api)', 'api2 (api)']])
})

test("a report's pid held by a session whose start is unknown links nothing", async ($, on) => {
  const unknown = { ...tab('api2'), pid: 42, started_at: 0 }
  const w = world(on, { sessions: [{ ...tab('api'), pid: 41 }, unknown], answers: ['Send to an open tab'] })
  on('session.receive', (_, e) => ({ text: e.text }))

  await $.session.receive({ origin: FROM_PLUGIN, text: fromPid(42, REPORT) })
  await $.tool.call(handOver())

  expect(tabsOffered(w)).toEqual([['api (api)', 'api2 (api)']])
})

test('a message that is no report, or from another plugin, links nothing', async ($, on) => {
  const w = world(on, {
    sessions: [{ ...tab('api'), pid: 41 }, { ...tab('api2'), pid: 42 }],
    answers: ['Send to an open tab'],
  })
  on('session.receive', (_, e) => ({ text: e.text }))

  await $.session.receive({ origin: FROM_PLUGIN, text: fromPid(42, 'hello') })
  await $.session.receive({ origin: { kind: 'peer' }, text: fromPid(42, REPORT) })
  await $.tool.call(handOver())

  expect(tabsOffered(w)).toEqual([['api (api)', 'api2 (api)']])
})

test('a linked session past the first four is still listed, first', async ($, on) => {
  const sessions = ['a', 'b', 'c', 'd', 'e'].map(n => tab(n))
  const w = world(on, {
    sessions: [...sessions.slice(0, 4), { ...tab('e'), handed_over_by: 'web-id' }],
    answers: ['Send to an open tab'],
  })

  await $.tool.call(handOver())

  expect(tabsOffered(w)).toEqual([['e (api) (Recommended)', 'a (api)', 'b (api)', 'c (api)']])
})

test('with no linked session, the tabs keep the order route gives, none recommended', async ($, on) => {
  const w = world(on, { sessions: [tab('api'), tab('api2')], answers: ['Send to an open tab'] })

  await $.tool.call(handOver())

  expect(tabsOffered(w)).toEqual([['api (api)', 'api2 (api)']])
  expect(w.asked[1]?.descriptions).toEqual([`default account, in ${API}`, `default account, in ${API}`])
})

test('a session last worked with more than a day ago is no longer offered first', async ($, on) => {
  const w = world(on, {
    sessions: [{ ...tab('api'), pid: 41 }, { ...tab('api2'), pid: 42 }, tab('api3')],
    answers: ['Send to an open tab', 'api3 (api)', 'Send to an open tab'],
  })
  on('session.receive', (_, e) => ({ text: e.text }))

  await $.tool.call(handOver())
  await $.session.receive({ origin: FROM_PLUGIN, text: fromPid(42, REPORT) })
  await w.clock.advance(24 * HOUR + 1)
  await $.tool.call(handOver())

  expect(tabsOffered(w).at(-1)).toEqual(['api (api)', 'api2 (api)', 'api3 (api)'])
})

test('"Send to an open tab" names the linked session', async ($, on) => {
  const w = world(on, { sessions: [tab('api'), { ...tab('api2'), handed_over_by: 'web-id' }] })

  await $.tool.call(handOver())

  expect(w.asked[0]?.options).toEqual(CHOICES_WITH_TAB)
  expect(w.asked[0]?.descriptions[2]).toBe(
    'Pick one of the 2 Claude sessions open on api, api2 (api) first: it already worked on a task with this session. ' +
      'It gets the task, and its tab comes to the front.',
  )
})

test('"Send to an open tab" says the one tab open is linked', async ($, on) => {
  const w = world(on, { sessions: [{ ...tab('api'), handed_over_by: 'web-id' }] })

  await $.tool.call(handOver())

  expect(w.asked[0]?.descriptions[2]).toBe(
    'The Claude session open on api (api (api), which already worked on a task with this session) gets the task, ' +
      'and its tab comes to the front.',
  )
})

const CODEX = 'Open a new Codex tab'

test('mixed agents show the Claude recipient and the Codex destination before sending', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], codexOpen: true, answers: ['Open a new tab', undefined] })
  await $.tool.call(handOver())
  expect(w.asked[0]?.options).toEqual(CHOICES_WITH_TAB)
  expect(w.asked[0]?.descriptions[2]).toContain('Claude session open on api')
  expect(w.asked[1]?.descriptions[1]).toContain(`Start Codex CLI in ${API}`)
  expect(w.asked[1]?.descriptions[1]).toContain('cannot take a task now')
  expect(w.sent).toEqual([])
})

test('Codex gets the approved task once in the chosen worktree without report instructions', async ($, on) => {
  const directory = '/work/api feature'
  const w = world(on, { directory, codexOpen: true, answers: [CODEX] })
  const prompt = '--test "quoted" $(echo hi)\nsecond line'
  const r = await $.tool.call(handOver('codex-tab', prompt))
  expect(w.asked[0]?.options[0]).toBe(CODEX)
  expect(w.asked[0]?.descriptions[0]).toContain(directory)
  expect(w.asked[0]?.question).toContain(prompt)
  expect(opened(w)).toEqual([['open-tab', directory, '--agent', 'codex', `--prompt=${HEADING}\n\n${prompt}`]])
  expect(w.sent).toEqual([])
  expect(r.result).toContain('No reports will arrive here')
  expect(r.result).toContain('Delivery is unconfirmed')
  expect(r.result).toContain('verify that Codex started the task')
  expect(r.result).not.toContain('Handed over')
  expect(r.result).not.toContain('handed the work')
})

test('dismissing the suggested Codex tab sends nothing', async ($, on) => {
  const w = world(on, { sessions: [tab('api')], codexOpen: true, answers: [undefined] })
  await $.tool.call(handOver('codex-tab'))
  expect(opened(w)).toEqual([])
  expect(w.sent).toEqual([])
})

test('a Codex tab that cannot take a task is mentioned, not offered', async ($, on) => {
  const w = world(on, { codexOpen: true, answers: [IN_WORDS] })
  const r = await $.tool.call(handOver('open-tab'))
  expect(w.asked[0]?.options).not.toContain('Send to an open tab')
  expect(w.asked[0]?.descriptions[2]).toContain('cannot take a task now')
  expect(r.deny).toContain(IN_WORDS)
  expect(opened(w)).toEqual([])
  expect(w.sent).toEqual([])
})

const OPEN = 'Send to an open tab'
const codexTab = (name: string) => ({ ...tab(name), agent: 'codex' })

test('a task goes to an open Codex tab as its next turn, and Claude is told no report comes', async ($, on) => {
  const w = world(on, { sessions: [codexTab('api')], answers: [OPEN] })
  const prompt = '--fix the login\nthen run the suite'

  const r = await $.tool.call(handOver(undefined, prompt))

  expect(w.asked[0]?.descriptions[2]).toBe(
    'The Codex session open on api (api (api)) gets the task, and its tab comes to the front. Codex cannot report back here.',
  )
  expect(opened(w)).toEqual([['start-turn', 'api-id', `--prompt=${HEADING}\n\n${prompt}`], ['focus', 'api-id']])
  expect(w.timeouts[w.ran.findIndex(args => args[0] === 'start-turn')]).toBe(MINUTE)
  expect(w.sent).toEqual([])
  expect(r.result).toBe(
    `Codex started the task in the open tab "api (api)" on ${API}. No reports will arrive here: ` +
      'tell the user to follow it in that tab. Do not do that work here.',
  )
})

test('open Claude and Codex tabs are offered together under their names', async ($, on) => {
  const w = world(on, { sessions: [tab('api'), codexTab('api2')], answers: [OPEN, 'api2 (api)'] })

  await $.tool.call(handOver())

  expect(w.asked[0]?.descriptions[2]).toBe(
    'Pick one of the 2 sessions open on api. It gets the task, and its tab comes to the front. Codex cannot report back here.',
  )
  expect(w.asked[1]?.question).toBe('Which session on api should get the task?')
  expect(w.asked[1]?.options).toEqual(['api (api)', 'api2 (api)'])
  expect(w.asked[1]?.descriptions).toEqual([`default account, in ${API}`, `Codex, in ${API}. Codex cannot report back here.`])
  expect(opened(w).map(args => args.slice(0, 2))).toEqual([['start-turn', 'api2-id'], ['focus', 'api2-id']])
})

test('a task the Codex daemon does not take is told, and the user asked again', async ($, on) => {
  const w = world(on, { sessions: [codexTab('api')], answers: [OPEN, 'Keep working here'], failing: ['start-turn'] })

  const r = await $.tool.call(handOver())

  expect(w.asked[1]?.question).toBe(
    'api (api) could not be reached (start-turn failed). Where should the work on api be done?',
  )
  expect(w.asked[1]?.options).toEqual(CHOICES)
  expect(opened(w).map(args => args[0])).toEqual(['start-turn'])
  expect(r.result).toContain('could not be delivered to the open tab "api (api)" (start-turn failed).')
})

const UNSURE: [string, Setup][] = [
  ['tells of no turn', { turn: '{}' }],
  ['never answers', { hanging: ['start-turn'] }],
]

for (const [how, setup] of UNSURE) {
  test(`a Codex daemon that ${how} did not take the task`, async ($, on) => {
    const w = world(on, { sessions: [codexTab('api')], answers: [OPEN, undefined], ...setup })

    const call = $.tool.call(handOver())
    await w.clock.settle()
    await w.clock.advance(MINUTE)
    await call

    expect(w.asked[1]?.question).toStartWith('api (api) could not be reached (no answer from the Codex daemon).')
  })
}

test('the guard stops the edit once an open Codex tab got the work', async ($, on) => {
  const w = world(on, { sessions: [codexTab('api')], answers: [OPEN] })

  expect((await $.tool.call(EDIT)).deny).toStartWith('Codex started the task in the open tab "api (api)"')
  expect(w.passed).toEqual([])
})

test('a failed Codex launch denies the hand-over without repeating the task', async ($, on) => {
  const w = world(on, { answers: [CODEX], failing: ['open-tab'] })
  const r = await $.tool.call(handOver())
  expect(r.deny).toContain('check Codex CLI')
  expect(r.deny).not.toContain(TASK)
  expect(opened(w)).toHaveLength(1)
  expect(w.sent).toEqual([])
})

test('the guard stops the edit after a Codex hand-over and promises no reports', async ($, on) => {
  const w = world(on, { answers: [CODEX] })
  const r = await $.tool.call(EDIT)
  expect(r.deny).toContain('No reports will arrive here')
  expect(r.deny).toContain('Delivery is unconfirmed')
  expect(r.deny).toContain('verify that Codex started the task')
  expect(r.deny).not.toContain('Handed over')
  expect(r.deny).not.toContain('handed the work')
  expect(w.passed).toEqual([])
  expect(opened(w)).toHaveLength(1)
})
