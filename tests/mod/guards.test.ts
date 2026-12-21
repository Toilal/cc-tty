import { expect, test } from 'claude-code/testing'
import { API, WEB, opened, routes, world } from './world'

const DOCS = '/work/docs'
const EDIT = { tool: 'Edit', file_path: `${API}/a.py`, old_string: 'a', new_string: 'b' } as const
const bash = (command: string) => ({ tool: 'Bash', command }) as const
const IN_GHOSTTY = { GHOSTTY_SURFACE_ID: '0x2a' }
const MINUTE = 60_000

test('an edit in another repository handed over to a new tab is denied', async ($, on) => {
  const w = world(on, { answers: ['Open a new tab'] })

  const r = await $.tool.call(EDIT)

  expect(r.deny).toStartWith(`cc-tty: the user handed the work on ${API} over to a new terminal tab`)
  expect(opened(w)).toHaveLength(1)
  expect(opened(w)[0]?.slice(0, 2)).toEqual(['open-tab', API])
  expect(opened(w)[0]?.[2]).toContain(`not typed here by the user):\n\nContinue this in ${API}.\n\n`)
  expect(w.passed).toEqual([])
})

test('"Keep working here" lets the edit through, asks nothing for an hour, then asks again', async ($, on) => {
  const w = world(on, { answers: ['Keep working here', 'Keep working here'] })

  expect((await $.tool.call(EDIT)).result).toBe('Edit ran')
  expect((await $.tool.call(EDIT)).result).toBe('Edit ran')
  expect(w.asked).toHaveLength(1)

  await w.clock.advance(61 * MINUTE)
  expect((await $.tool.call(EDIT)).result).toBe('Edit ran')
  expect(w.asked).toHaveLength(2)
  expect(opened(w)).toEqual([])
})

test('the hour of a repository kept here starts again each time it is touched', async ($, on) => {
  const w = world(on, { answers: ['Keep working here'] })

  await $.tool.call(EDIT)
  await w.clock.advance(40 * MINUTE)
  await $.tool.call(EDIT)
  await w.clock.advance(40 * MINUTE)
  await $.tool.call(EDIT)

  expect(w.asked).toHaveLength(1)
})

test('no question for reading another repository, or for a subagent', async ($, on) => {
  const w = world(on)

  await $.tool.call(bash('cd ../api && git log'))
  await $.tool.call({ ...EDIT, agentId: 'a1' })
  expect(w.asked).toEqual([])
  expect(w.passed).toEqual(['Bash', 'Edit'])
})

test('no question for a repository in a temporary directory', async ($, on) => {
  const w = world(on, { temporary: true })

  expect((await $.tool.call(EDIT)).result).toBe('Edit ran')
  expect(w.asked).toEqual([])
})

test('a failing route lets the call through', async ($, on) => {
  const w = world(on, { failing: ['route'] })

  expect((await $.tool.call(EDIT)).result).toBe('Edit ran')
  expect(w.asked).toEqual([])
})

/** A command changing a repository, and the path asked about: none for a command
 * that changes nothing, or changes this repository. */
const COMMANDS: [string, string | null][] = [
  ['cd ../api && git commit -am fix', API],
  ['cd ../api; sed -i s/a/b/ x.py', `${API}/x.py`],
  ['git -C "../my api" add .', '/work/my api'],
  ["git -C '/work/api' push", API],
  ['(cd /work/api && npm install)', API],
  ['cd /work/api && echo x > notes.txt', `${API}/notes.txt`],
  ['cd ../api && git log', null],
  ['cd ../api && grep -r "rm -rf" .', null],
  ['echo x > notes.txt', null],
  ['cd src && rm x.py', null],
  ['sudo -u deploy rm -rf /work/api/build', `${API}/build`],
  ['env -C ../api git commit -am x', API],
  ['git --git-dir=/work/api/.git --work-tree=/work/api commit -am x', API],
  ['echo "$(cd ../api && git commit -am x)"', API],
  ['echo "$(cd ../api && git log)"', null],
]

/** Whether a command run from /work/web is asked about, /work/api being another
 * repository. */
const ASKED: [string, boolean][] = [
  ['cd /work/api && git commit -m x', true],
  ['cd ../api && git commit -m x', true],
  ['rm -rf /work/api/src', true],
  ['echo x > /work/api/f', true],
  ['cd /work/api; git add .', true],
  ['npm --prefix /work/api install', true],
  ['echo start\ncd /work/api && git commit -m x', true],
  ['rm /work/web/../api/x', true],
  ['cd /work/api && git log > /tmp/out', false],
  ['cd /work/api && git stash list', false],
  ['git commit -m "fix; cd /work/api is broken"', false],
  ['cd /work/api && git status && cd - && git commit -m x', false],
  ['cd /work/api && npm test -- --fix-nothing', false],
  ['cd /work/api && timeout 120 npm install', true],
  ['timeout 60 git -C /work/api push', true],
  ['sudo -u deploy rm -rf /work/api/build', true],
  ['nice -n 10 git -C /work/api push', true],
  ['env -C /work/api git commit -am x', true],
  ['cd /work/api && uv run ruff format', true],
  ['echo "$(cd /work/api && git commit -am x)"', true],
  ['git --git-dir=/work/api/.git --work-tree=/work/api commit -am x', true],
  ['cd -- /work/api && git commit', true],
  ['git status', false],
  ['grep -rn "--watch" src', false],
  ['echo "$(date)"', false],
  ['cd /work/api && timeout 120 npm test', false],
  ['cd /work/api && uv run pytest', false],
  ['echo "$(cd /work/api && git status)"', false],
]

for (const [command, asks] of ASKED) {
  test(`Bash: \`${command}\` ${asks ? 'asks' : 'asks nothing'}`, async ($, on) => {
    const w = world(on, { answers: ['Keep working here'] })

    expect((await $.tool.call(bash(command))).result).toBe('Bash ran')
    expect(w.asked).toHaveLength(asks ? 1 : 0)
  })
}

test('a path through .. into another repository asks, whatever the tool', async ($, on) => {
  const w = world(on, { answers: ['Keep working here'] })
  const path = `${WEB}/../api/f.ts`

  await $.tool.call({ tool: 'Edit', file_path: path, old_string: 'a', new_string: 'b' })
  await $.tool.call({ tool: 'Write', file_path: `${WEB}/../web/../api/g.ts`, content: '' })
  await $.tool.call({ tool: 'NotebookEdit', notebook_path: `${WEB}/../api/n.ipynb`, new_source: '' })
  await $.tool.call(bash(`touch ${path}`))

  expect(w.asked).toHaveLength(1)
  expect(new Set(routes(w))).toEqual(new Set([API, `${API}/f.ts`]))
})

test('with two other repositories, the first kept here, the second is asked about too', async ($, on) => {
  const w = world(on, { answers: ['Keep working here', 'Keep working here'] })

  expect((await $.tool.call(bash(`touch ${API}/a.txt ${DOCS}/b.txt`))).result).toBe('Bash ran')

  expect(w.asked.map(q => q.question.split(',')[0])).toEqual(['This is work on api', 'This is work on docs'])
})

test('with two other repositories, the second handed over, the call is denied and names it', async ($, on) => {
  const w = world(on, { answers: ['Keep working here', 'Open a new tab'] })

  const r = await $.tool.call(bash(`touch ${API}/a.txt ${DOCS}/b.txt`))

  expect(r.deny).toStartWith(`cc-tty: the user handed the work on ${DOCS} over to a new terminal tab on ${DOCS}`)
  expect(opened(w).map(c => c.slice(0, 2))).toEqual([['open-tab', DOCS]])
  expect(w.passed).toEqual([])
})

test('a repository kept here by an earlier call does not hide another one', async ($, on) => {
  const w = world(on, { answers: ['Keep working here', 'Open a new tab'] })

  await $.tool.call(bash(`touch ${API}/a.txt`))
  const r = await $.tool.call(bash(`touch ${API}/a.txt ${DOCS}/b.txt`))

  expect(r.deny).toContain(`the work on ${DOCS} over`)
  expect(w.asked).toHaveLength(2)
})

test('each repository is asked about once per call, whatever its paths', async ($, on) => {
  const w = world(on, { answers: ['Keep working here', 'Keep working here'] })

  await $.tool.call(bash(`touch ${API}/a.txt ${DOCS}/b.txt ${API}/src/c.txt ${DOCS}/d.txt`))

  expect(w.asked).toHaveLength(2)
  expect(w.passed).toEqual(['Bash'])
})

test('once a repository is handed over, the call is denied without asking about the next', async ($, on) => {
  const w = world(on, { answers: ['Open a new tab'] })

  const r = await $.tool.call(bash(`touch ${API}/a.txt ${DOCS}/b.txt`))

  expect(r.deny).toContain(`the work on ${API} over`)
  expect(w.asked).toHaveLength(1)
})

test('a write in a temporary directory does not hide one in another repository', async ($, on) => {
  const w = world(on, { answers: ['Keep working here'] })

  await $.tool.call(bash('echo x > /tmp/out && cd /work/api && git commit -am x'))

  expect(routes(w)).toEqual(['/tmp/out', API])
  expect(w.asked).toHaveLength(1)
})

for (const [command, target] of COMMANDS) {
  test(`Bash: \`${command}\` asks about ${target ?? 'nothing'}`, async ($, on) => {
    const w = world(on)

    await $.tool.call(bash(command))

    const asked = w.ran.filter(args => args[0] === 'route' && args[1] !== WEB).map(args => args[1])
    expect(asked).toEqual(target ? [target] : [])
    expect(w.asked).toHaveLength(target ? 1 : 0)
    expect(w.passed).toEqual(['Bash'])
  })
}

test('a command that keeps running, sent to a pane on the right, is denied here', async ($, on) => {
  const w = world(on, { env: IN_GHOSTTY, answers: ['Pane on the right'] })

  const r = await $.tool.call(bash('npm run dev'))

  expect(r.isError).toBe(true)
  expect(r.text).toContain('cc-tty: the user started this command in a terminal pane on the right')
  expect(opened(w)).toEqual([['split', 'right', WEB, '--run=npm run dev']])
  expect(w.passed).toEqual([])
})

test('"Run it here" lets the command through', async ($, on) => {
  const w = world(on, { env: IN_GHOSTTY, answers: ['Run it here'] })

  expect((await $.tool.call(bash('tail -f server.log'))).result).toBe('Bash ran')
  expect(opened(w)).toEqual([])
})

test('an answer in the user\'s own words to where a command runs starts nothing, here or elsewhere', async ($, on) => {
  const w = world(on, { env: IN_GHOSTTY, answers: ['wait, the port is taken', 'Run it here'] })

  const r = await $.tool.call(bash('npm run dev'))

  expect(r.isError).toBe(true)
  expect(r.text).toContain('answered in their own words: "wait, the port is taken"')
  expect(opened(w)).toEqual([])
  expect(w.passed).toEqual([])

  expect((await $.tool.call(bash('npm run dev'))).result).toBe('Bash ran')
  expect(w.asked).toHaveLength(2)
})

test('a dismissed question of where a command runs lets it run here, and is not asked again', async ($, on) => {
  const w = world(on, { env: IN_GHOSTTY, answers: [undefined] })

  expect((await $.tool.call(bash('npm run dev'))).result).toBe('Bash ran')
  expect((await $.tool.call(bash('npm run dev'))).result).toBe('Bash ran')

  expect(w.asked).toHaveLength(1)
  expect(opened(w)).toEqual([])
})

test('run_commands here asks nothing', { options: { run_commands: 'here' } }, async ($, on) => {
  const w = world(on, { env: IN_GHOSTTY })

  expect((await $.tool.call(bash('npm start'))).result).toBe('Bash ran')
  expect(w.asked).toEqual([])
})

test('outside Ghostty, a command that keeps running asks nothing', async ($, on) => {
  const w = world(on)

  expect((await $.tool.call(bash('npm run watch'))).result).toBe('Bash ran')
  expect(w.asked).toEqual([])
})

test('a command quoted as text asks nothing', async ($, on) => {
  const w = world(on, { env: IN_GHOSTTY })

  expect((await $.tool.call(bash("echo 'tail -f x'"))).result).toBe('Bash ran')
  expect(w.asked).toEqual([])
})

test('a failing split lets the command through', async ($, on) => {
  const w = world(on, { env: IN_GHOSTTY, answers: ['Pane below'], failing: ['split'] })

  expect((await $.tool.call(bash('docker compose up'))).result).toBe('Bash ran')
  expect(opened(w).map(c => c[0])).toEqual(['split'])
})
