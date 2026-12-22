import { expect, test } from 'claude-code/testing'
import { API, CHOICES, WEB, judges, opened, tab, world } from './world'

const DOCS = '/work/docs'
const EVERYWHERE = 'Keep working here, for every repository'
const bash = (command: string, extra: object = {}) => ({ tool: 'Bash', command, ...extra }) as const
const roots = (w: { ran: string[][] }) => w.ran.filter(args => args[0] === 'roots').map(args => args.slice(1))

test('a command no table knows that the model says changes another repository asks', async ($, on) => {
  const w = world(on, { context: 'unsaid', answers: ['Open a new tab'] })

  const r = await $.tool.call(bash('cd ../api && ./bump.sh'))

  expect(w.asked.map(q => q.options)).toEqual([CHOICES])
  expect(w.asked[0]?.question).toContain('api')
  expect(r.deny).toStartWith(`cc-tty: the user handed the work on ${API} over to a new terminal tab`)
  expect(opened(w)[0]?.slice(0, 2)).toEqual(['open-tab', API])
  expect(w.passed).toEqual([])
  expect(w.contextRead).toHaveLength(1)
  expect(w.contextRead[0]).toContain(`the repository ${API}`)
  expect(w.contextRead[0]).toContain('<command>\ncd ../api && ./bump.sh\n</command>')
  expect(w.contextRead[0]).toMatch(/unchanged: [^]*everywhere: /)
})

test('one the model says changes nothing runs, no question asked, and the next one is judged', async ($, on) => {
  const w = world(on, { context: 'unchanged' })

  await $.tool.call(bash('cd ../api && make test'))
  await $.tool.call(bash('cd ../api && make test'))

  expect(w.asked).toEqual([])
  expect(w.passed).toEqual(['Bash', 'Bash'])
  expect(w.contextRead).toHaveLength(2)
})

test('the repository a path given to the command lies in is judged, every path looked up at once', async ($, on) => {
  const w = world(on, { context: 'unsaid', answers: ['Keep working here', 'Keep working here'] })

  await $.tool.call(bash('./sync --from=../docs/a ../docs/b ../api/c /etc/x /tmp/y src'))

  expect(w.contextRead.map(q => /repository (\S+),/.exec(q)?.[1])).toEqual([DOCS, API])
  expect(w.asked).toHaveLength(2)
  expect(roots(w)).toEqual([[`${DOCS}/a`, `${DOCS}/b`, `${API}/c`, '/etc/x']])

  await $.tool.call(bash('./sync ../docs/b'))
  expect(roots(w)).toHaveLength(1)
})

test('every path is looked up, however many the command is given', async ($, on) => {
  const w = world(on, { context: 'unsaid', answers: ['Keep working here', 'Keep working here'] })
  const files = Array.from({ length: 1_000 }, (_, k) => `${API}/f${k}`)

  await $.tool.call(bash(`./sync ${files.join(' ')} --to=../docs/out`))

  expect(roots(w).map(paths => paths.length)).toEqual([500, 500, 1])
  expect(w.contextRead.map(q => /repository (\S+),/.exec(q)?.[1])).toEqual([API, DOCS])
})

for (const command of [
  './bump.sh',
  'make -C sub all',
  `${WEB}/run.sh ${WEB}/a`,
  'cd ../api && git log | head && cat a',
  'python3 ../api/x.py',
  'uv run --script ../api/x show',
  './x /tmp/a /dev/null',
]) {
  test(`no model is asked for \`${command}\``, async ($, on) => {
    const w = world(on, { context: 'unsaid' })

    await $.tool.call(bash(command))

    expect(w.contextRead).toEqual([])
    expect(roots(w)).toEqual([])
    expect(w.asked).toEqual([])
    expect(w.passed).toEqual(['Bash'])
  })
}

test('a line known to write there is asked about as ever, its other commands not judged', async ($, on) => {
  const w = world(on, { context: 'unsaid', answers: ['Keep working here'] })

  await $.tool.call(bash('cd ../api && ./bump.sh && git commit -am x'))

  expect(w.contextRead.map(judges)).toEqual([false])
  expect(w.asked).toHaveLength(1)
})

test('a repository known to be written and another judged are each asked about', async ($, on) => {
  const w = world(on, { context: 'unsaid', answers: ['Keep working here', 'Keep working here'] })

  await $.tool.call(bash('cd ../api && ./bump.sh ../docs && git commit -am x'))

  expect(w.contextRead.map(judges)).toEqual([false, true])
  expect(w.contextRead[1]).toContain(`the repository ${DOCS}`)
  expect(w.asked).toHaveLength(2)
})

test('nothing is judged once the repository is kept here, nor once every one is', async ($, on) => {
  const w = world(on, { context: 'unsaid', answers: ['Keep working here', EVERYWHERE] })

  await $.tool.call(bash('cd ../api && ./bump.sh'))
  await $.tool.call(bash('cd ../api && ./bump.sh'))
  expect(w.contextRead).toHaveLength(1)
  await $.tool.call(bash('cd ../docs && ./bump.sh'))
  await $.tool.call(bash('cd ../lib && ./bump.sh'))

  expect(w.contextRead).toHaveLength(2)
  expect(w.asked).toHaveLength(2)
  expect(w.passed).toHaveLength(4)
})

test('the user having said to do all the work here, one request gives both and no other is made', async ($, on) => {
  const w = world(on, { context: 'everywhere' })

  await $.tool.call(bash('cd ../api && ./bump.sh'))
  await $.tool.call(bash('cd ../docs && ./bump.sh'))
  await $.tool.call(bash('cd ../lib && git commit -am x'))

  expect(w.contextRead).toHaveLength(1)
  expect(w.asked).toEqual([])
  expect(w.passed).toHaveLength(3)
})

test('the tab the user named for the work is offered first, one request giving both', async ($, on) => {
  const w = world(on, { context: 'open-tab', sessions: [tab('api')] })

  await $.tool.call(bash('cd ../api && ./bump.sh'))

  expect(w.contextRead).toHaveLength(1)
  expect(w.asked[0]?.options[0]).toBe('Send to an open tab')
})

for (const context of ['refuse', '', 'maybe', 'unchanged, since it only reads']) {
  test(`a judgment that is no word ("${context}") lets the command through, the next one judged`, async ($, on) => {
    const w = world(on, { context })

    await $.tool.call(bash('cd ../api && ./bump.sh'))
    await $.tool.call(bash('cd ../api && ./bump.sh'))

    expect(w.asked).toEqual([])
    expect(w.passed).toEqual(['Bash', 'Bash'])
    expect(w.contextRead).toHaveLength(2)
  })
}

test('a judgment that takes more than 15 seconds lets the command through', async ($, on) => {
  const w = world(on, { context: 'hang' })

  const call = $.tool.call(bash('cd ../api && ./bump.sh'))
  await w.clock.settle()
  await w.clock.advance(14_000)
  expect(w.passed).toEqual([])
  await w.clock.advance(1_000)
  await call

  expect(w.asked).toEqual([])
  expect(w.passed).toEqual(['Bash'])
})

test('nothing is judged for a subagent', async ($, on) => {
  const w = world(on, { context: 'unsaid' })

  await $.tool.call(bash('cd ../api && ./bump.sh', { agentId: 'a1' }))

  expect(w.contextRead).toEqual([])
  expect(w.passed).toEqual(['Bash'])
})

test('nothing is judged with hand_over here', { options: { hand_over: 'here' } }, async ($, on) => {
  const w = world(on, { context: 'unsaid' })

  await $.tool.call(bash('cd ../api && ./bump.sh'))

  expect(w.contextRead).toEqual([])
  expect(w.passed).toEqual(['Bash'])
})

test('nothing is judged in a session nobody answers', async ($, on) => {
  const w = world(on, { context: 'unsaid' })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: WEB, surface: 'headless', isInteractive: false } as never)

  await $.tool.call(bash('cd ../api && ./bump.sh'))

  expect(w.contextRead).toEqual([])
  expect(roots(w)).toEqual([])
  expect(w.passed).toEqual(['Bash'])
})

test('of two calls at once, one that changes nothing does not let the other through', async ($, on) => {
  const w = world(on, {
    context: question => (question.includes('make test') ? 'unchanged' : 'unsaid'),
    answers: ['Open a new tab'],
  })

  const [read, changed] = await Promise.all([
    $.tool.call(bash('cd ../api && make test')),
    $.tool.call(bash('cd ../api && ./bump.sh')),
  ])

  expect(read.result).toBe('Bash ran')
  expect(changed.deny).toContain('handed the work')
  expect(w.contextRead).toHaveLength(2)
  expect(w.asked).toHaveLength(1)
})

test('two calls at once that change the repository share one question', async ($, on) => {
  const w = world(on, { context: 'unsaid', answers: ['Open a new tab'] })

  const calls = await Promise.all([
    $.tool.call(bash('cd ../api && ./bump.sh')),
    $.tool.call(bash('cd ../api && ./other.sh')),
  ])

  expect(w.asked).toHaveLength(1)
  for (const call of calls) expect(call.deny).toContain('handed the work')
})

test('once handed over, a command that only reads there runs, one that changes it asks again', async ($, on) => {
  const w = world(on, {
    context: question => (!judges(question) ? 'unsaid' : question.includes('make test') ? 'unchanged' : 'everywhere'),
    answers: ['Open a new tab', 'Open a new tab'],
  })

  await $.tool.call(bash('cd ../api && git commit -am x'))
  expect((await $.tool.call(bash('cd ../api && make test'))).result).toBe('Bash ran')
  expect(w.asked).toHaveLength(1)
  expect((await $.tool.call(bash('cd ../api && ./bump.sh'))).deny).toContain('handed the work')

  expect(w.asked).toHaveLength(2)
})

test('once handed over, a command whose judgment fails runs', async ($, on) => {
  const w = world(on, { context: question => (judges(question) ? 'refuse' : 'unsaid'), answers: ['Open a new tab'] })

  await $.tool.call(bash('cd ../api && git commit -am x'))
  expect((await $.tool.call(bash('cd ../api && ./bump.sh'))).result).toBe('Bash ran')

  expect(w.asked).toHaveLength(1)
})

test('a long command is given by its start and its end', async ($, on) => {
  const w = world(on, { context: 'unchanged' })

  await $.tool.call(bash(`cd ../api && ./x ${'a'.repeat(9_000)} end`))

  const given = /<command>\n([^]*)\n<\/command>/.exec(w.contextRead[0] ?? '')?.[1] ?? ''
  expect(given).toHaveLength(8_005)
  expect(given).toStartWith('cd ../api && ./x aaa')
  expect(given).toContain('a\n[…]\na')
  expect(given).toEndWith('a end')
})

test('a failing look-up of the repositories lets the command through', async ($, on) => {
  const w = world(on, { context: 'unsaid', failing: ['roots'] })

  await $.tool.call(bash('cd ../api && ./bump.sh'))

  expect(w.asked).toEqual([])
  expect(w.passed).toEqual(['Bash'])
})
