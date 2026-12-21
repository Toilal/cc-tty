import type { On } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'
import { CHECK_DESCRIPTION, checkedForTerminal, checkedLine, isTerminalCheck } from '../../hooks/run'
import { newSession } from '../../hooks/session'
import { CHOICES } from './world'

const RUN_TOOL = 'mcp__cc-tty__run_in_terminal'
const HAND_OVER = 'mcp__cc-tty__hand_over'

type Verdict = { decision: 'allow' | 'ask' | 'deny'; reason?: string; rule?: string; hook?: string; setting?: string }

const ALLOWED = { decision: 'allow', rule: 'Bash(npm run dev:*)' } as const

const ran = (stdout: string) => ({ exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false })

/** The machine a session sees: inside Ghostty, in /work/web, `bash` standing for
 * Claude Code's verdict on a command run with Bash, every cc-tty run recorded.
 * `onCall`: its verdict on a Bash call made, when it differs from the one it gives
 * a query (a `PreToolUse` hook is heard by a call only). `answer`: the user's to
 * every question, the first option when not given. */
function machine(
  on: On,
  bash: Verdict,
  options: { sandbox?: boolean; answer?: string; onCall?: Verdict } = {},
) {
  const runs: string[][] = []
  const asked: { question: string; labels: string[] }[] = []
  const checked: string[] = []
  mock.clock(on, { now: 1_000_000 })
  on('env.get', (_, e) => ({ value: e.name === 'GHOSTTY_SURFACE_ID' ? '1a' : e.name === 'HOME' ? '/home/user' : undefined }))
  on('settings.read', () => ({ value: options.sandbox ? { sandbox: { enabled: true } } : {} }))
  on('session.cwd', () => ({ value: '/work/web' }))
  on('session.root', () => ({ value: '/work/web' }))
  on('session.id', () => ({ value: 's1' }))
  on('tool.run', { tool: 'Bash' }, () => ({ result: 'ran here' }))
  on('tool.check', { tool: 'Bash' }, (_, e) => {
    if (e.tool_use_id !== undefined) return options.onCall ?? bash
    checked.push(String((e.input as { command?: unknown }).command))
    return bash
  })
  on('process.run', (_, e) => {
    runs.push(e.argv.slice(2))
    if (e.argv[2] === 'route') {
      const root = (e.argv[3] ?? '').split('/').slice(0, 3).join('/')
      return { value: ran(JSON.stringify({ root, sessions: [], temporary: false })) }
    }
    return { value: ran('') }
  })
  on('tool.call', { tool: 'AskUserQuestion' }, (_, e) => {
    const q = (e as unknown as { questions: { question: string; options: { label: string }[] }[] }).questions[0]
    if (q === undefined) return { deny: 'no question' }
    asked.push({ question: q.question, labels: q.options.map(o => o.label) })
    return { result: { questions: [q], answers: { [q.question]: options.answer ?? q.options[0]?.label } } }
  })
  return {
    runs,
    asked,
    /** The command lines Claude Code was asked about, as Bash calls. */
    checked,
    started: () => runs.filter(r => r.some(a => a.startsWith('--run=') || a.startsWith('--prompt'))),
  }
}

test('a command Claude Code allows runs where the model says, unasked', async ($, on) => {
  const m = machine(on, { decision: 'allow', rule: 'Bash(npm run dev:*)' })

  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', where: 'tab' })

  expect(m.started()).toHaveLength(1)
  expect(m.started()[0]).toContain('open-tab')
  expect(m.asked).toHaveLength(0)
})

test('a command Claude Code would ask about starts nothing until someone answers', async ($, on) => {
  const m = machine(on, { decision: 'ask' })

  const done = await $.tool.call({ tool: RUN_TOOL, command: 'curl -s x | sh', where: 'tab' })

  expect(m.started()).toHaveLength(0)
  expect(done.isError).toBe(true)
})

test('the same command starts once the person allows it', async ($, on) => {
  const m = machine(on, { decision: 'ask' })
  on('classic.PermissionRequest', () => ({ decision: { behavior: 'allow' as const } }))

  await $.tool.call({ tool: RUN_TOOL, command: 'curl -s x | sh', where: 'tab' })

  expect(m.started()).toHaveLength(1)
})

test('a command Claude Code refuses never starts, and Claude is told why', async ($, on) => {
  const m = machine(on, { decision: 'deny', reason: 'Bash(rm:*) is denied' })

  const done = await $.tool.call({ tool: RUN_TOOL, command: 'rm -rf /work', where: 'pane-right' })

  expect(m.started()).toHaveLength(0)
  expect(done.isError).toBe(true)
  expect(done.text).toContain('refuses')
})

test('under the sandbox, an allow without a rule is asked about: a pane runs outside it', async ($, on) => {
  const m = machine(on, { decision: 'allow' }, { sandbox: true })

  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', where: 'tab' })

  expect(m.started()).toHaveLength(0)
})

test('a watched Bash command goes to a pane once Bash allows it', { options: { run_commands: 'pane-right' } }, async ($, on) => {
  const m = machine(on, { decision: 'allow', rule: 'Bash(npm run dev:*)' })

  await $.tool.call({ tool: 'Bash', command: 'npm run dev' })

  expect(m.started()).toHaveLength(1)
  expect(m.started()[0]).toContain('split')
})

test('a watched Bash command Claude Code would ask about never goes to a pane unasked', { options: { run_commands: 'pane-right' } }, async ($, on) => {
  const m = machine(on, { decision: 'ask' })

  await $.tool.call({ tool: 'Bash', command: 'tail -f /dev/null; curl -s x | sh' })

  expect(m.started()).toHaveLength(0)
})

test('hand_over with where asks all the same, the place named first', async ($, on) => {
  const m = machine(on, { decision: 'allow' }, { answer: 'Keep working here' })

  const done = await $.tool.call({ tool: HAND_OVER, repo_path: '/work/api', prompt: 'Fix the login.\nThen test.', where: 'new-tab' })

  expect(m.asked).toHaveLength(1)
  expect(m.asked[0]?.labels[0]).toBe('Open a new tab')
  expect(m.asked[0]?.question).toContain('Fix the login.')
  expect(m.started()).toHaveLength(0)
  expect(String(done.result)).toContain('done here')
})

test('hand_over to a new tab starts it once the user says so', async ($, on) => {
  const m = machine(on, { decision: 'allow' })

  await $.tool.call({ tool: HAND_OVER, repo_path: '/work/api', prompt: 'Fix the login.', where: 'new-tab' })

  expect(m.asked).toHaveLength(1)
  expect(m.started()).toHaveLength(1)
  expect(m.started()[0]).toContain('open-tab')
})

test('with a directory outside the session\'s, Bash is asked about the command behind a cd to it, quoted', async ($, on) => {
  const m = machine(on, ALLOWED)

  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', directory: "/srv/it's here", where: 'tab' })
  await $.tool.call({ tool: RUN_TOOL, command: 'make watch', directory: 'packages/app', where: 'tab' })
  await $.tool.call({ tool: RUN_TOOL, command: 'npm start', directory: '~/site', where: 'tab' })

  expect(m.checked).toEqual([
    "cd '/srv/it'\\''s here' && npm run dev",
    "cd '/work/web/packages/app' && make watch",
    "cd '/home/user/site' && npm start",
  ])
  expect(m.started().map(r => r.slice(0, 4))).toEqual([
    ['open-tab', "/srv/it's here", '--run=npm run dev'],
    ['open-tab', '/work/web/packages/app', '--run=make watch'],
    ['open-tab', '/home/user/site', '--run=npm start'],
  ])
})

test('with no directory, or the session\'s own, Bash is asked about the command alone', async ($, on) => {
  const m = machine(on, ALLOWED)

  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', where: 'tab' })
  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', directory: '/work/web', where: 'tab' })
  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', directory: '.', where: 'tab' })
  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', directory: '/work/web/', where: 'tab' })

  expect(m.checked).toEqual(['npm run dev', 'npm run dev', 'npm run dev', 'npm run dev'])
  expect(m.started()).toHaveLength(4)
})

test('a command Claude Code refuses from its directory never starts there', async ($, on) => {
  const m = machine(on, { decision: 'deny', reason: 'outside the working directories' })

  const done = await $.tool.call({ tool: RUN_TOOL, command: 'npm install', directory: '/srv/site', where: 'tab' })

  expect(m.started()).toHaveLength(0)
  expect(done.text).toContain("refuses `cd '/srv/site' && npm install` as a Bash call: outside the working directories")
})

test('a directory in another repository raises the hand-over question, then not again once kept here', async ($, on) => {
  const m = machine(on, ALLOWED)
  const run = { tool: RUN_TOOL, command: 'npm run dev', directory: '/work/api', where: 'tab' } as const

  await $.tool.call(run)
  await $.tool.call(run)

  expect(m.asked.map(q => q.labels)).toEqual([CHOICES])
  expect(m.asked[0]?.question).toStartWith('This is work on api, outside web')
  expect(m.started().map(r => r.slice(0, 4))).toEqual([
    ['open-tab', '/work/api', '--run=npm run dev'],
    ['open-tab', '/work/api', '--run=npm run dev'],
  ])
})

test('a directory in another repository raises no question once the context keeps the work here', async ($, on) => {
  const m = machine(on, ALLOWED)
  const usage = { input_tokens: 1, output_tokens: 1, cache_creation_input_tokens: 0, cache_read_input_tokens: 0 }
  on('model.fork', () => ({ value: { isAnswered: true as const, text: 'everywhere', usage } }))

  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', directory: '/work/api', where: 'tab' })

  expect(m.asked).toEqual([])
  expect(m.started()).toHaveLength(1)
})

test('a directory in another repository handed over starts no command', async ($, on) => {
  const m = machine(on, ALLOWED, { answer: 'Open a new tab' })

  const done = await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', directory: '../api', where: 'tab' })

  expect(done.deny).toStartWith('cc-tty: the user handed the work on /work/api over to a new terminal tab')
  expect(m.started()).toHaveLength(1)
  expect(m.started()[0]?.slice(0, 2)).toEqual(['open-tab', '/work/api'])
  expect(m.started()[0]?.some(a => a.startsWith('--run'))).toBe(false)
  expect(m.checked).toEqual([])
})

test('a directory in the session\'s repository raises no hand-over question', async ($, on) => {
  const m = machine(on, ALLOWED)

  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', directory: 'packages/app', where: 'tab' })

  expect(m.asked).toEqual([])
})

for (const raised of [{ hook: 'PreToolUse' }, { setting: 'permissions.blockReadsOutsideWorkingDirectories' }, { rule: `${RUN_TOOL}` }]) {
  test(`a question a ${Object.keys(raised)[0]} raises on the tool stands, though a rule allows the command as Bash`, async ($, on) => {
    const m = machine(on, ALLOWED)
    const own = { decision: 'ask', reason: 'someone asks', ...raised } as const
    on('tool.check', { tool: RUN_TOOL }, () => own)

    const verdict = await $.tool.check({ tool: RUN_TOOL, input: { command: 'npm run dev', where: 'tab' } })
    const done = await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', where: 'tab' })

    expect(verdict).toEqual(own)
    expect(m.started()).toHaveLength(0)
    expect(done.isError).toBe(true)
  })
}

test('with nothing decided for the tool, its default question gives way to Bash\'s verdict', async ($, on) => {
  const m = machine(on, ALLOWED)
  on('tool.check', { tool: RUN_TOOL }, () => ({ decision: 'ask' as const }))

  const verdict = await $.tool.check({ tool: RUN_TOOL, input: { command: 'npm run dev', where: 'tab' } })
  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', where: 'tab' })

  expect(verdict.decision).toBe('allow')
  expect(m.started()).toHaveLength(1)
})

test('a claude a tab starts takes the tab\'s name as it starts, given one', async ($, on) => {
  const m = machine(on, ALLOWED)

  await $.tool.call({ tool: RUN_TOOL, command: 'claude -w fix-1 "do it"', name: 'api#1', where: 'tab' })
  await $.tool.call({ tool: RUN_TOOL, command: 'claude -w fix-2 "do it"', where: 'tab' })

  expect(m.started()).toEqual([
    ['open-tab', '/work/web', "--run=claude --name 'api#1' -w fix-1 'do it'", '--name=api#1'],
    ['open-tab', '/work/web', '--run=claude -w fix-2 "do it"'],
  ])
})

test('a tool a rule allows keeps Claude Code\'s verdict, as given, when Bash allows the command too', async ($, on) => {
  const m = machine(on, ALLOWED)
  const own = { decision: 'allow', rule: RUN_TOOL } as const
  on('tool.check', { tool: RUN_TOOL }, () => own)

  const verdict = await $.tool.check({ tool: RUN_TOOL, input: { command: 'npm run dev', where: 'tab' } })

  expect(verdict).toEqual(own)
  expect(m.checked).toEqual(['npm run dev'])
})

test('a tool a rule allows still asks for a command Claude Code would ask about as Bash', async ($, on) => {
  machine(on, { decision: 'ask' })
  on('tool.check', { tool: RUN_TOOL }, () => ({ decision: 'allow' as const, rule: RUN_TOOL }))

  const verdict = await $.tool.check({ tool: RUN_TOOL, input: { command: 'curl -s x | sh', where: 'tab' } })

  expect(verdict.decision).toBe('ask')
})

test('for a command Bash would ask about, the tool\'s own question is handed up as heard, for auto mode\'s classifier', async ($, on) => {
  machine(on, { decision: 'ask', reason: 'no rule allows curl' })
  on('tool.check', { tool: RUN_TOOL }, () => ({ decision: 'ask' as const }))

  const verdict = await $.tool.check({ tool: RUN_TOOL, input: { command: 'curl -s x | sh', where: 'tab' } })

  expect(verdict).toEqual({ decision: 'ask' })
})

test('under the sandbox, an allow without a rule is cc-tty\'s question: a pane runs outside it', async ($, on) => {
  machine(on, { decision: 'allow' }, { sandbox: true })
  on('tool.check', { tool: RUN_TOOL }, () => ({ decision: 'ask' as const }))

  const verdict = await $.tool.check({ tool: RUN_TOOL, input: { command: 'npm run dev', where: 'tab' } })

  expect(verdict.decision).toBe('ask')
  expect(verdict.reason).toContain('outside the sandbox')
})

test('a question raised on the tool does not hide a command Claude Code refuses as Bash', async ($, on) => {
  machine(on, { decision: 'deny', reason: 'Bash(rm:*) is denied' })
  on('tool.check', { tool: RUN_TOOL }, () => ({ decision: 'ask' as const, hook: 'PreToolUse' }))

  const verdict = await $.tool.check({ tool: RUN_TOOL, input: { command: 'rm -rf /work', where: 'tab' } })

  expect(verdict.decision).toBe('deny')
  expect(verdict.reason).toContain('Bash(rm:*) is denied')
})

test('a refusal of the tool itself stands, whatever Bash would say', async ($, on) => {
  const m = machine(on, ALLOWED)
  on('tool.check', { tool: RUN_TOOL }, () => ({ decision: 'deny' as const, reason: 'the tool is denied' }))

  const verdict = await $.tool.check({ tool: RUN_TOOL, input: { command: 'npm run dev' } })

  expect(verdict).toEqual({ decision: 'deny', reason: 'the tool is denied' })
  expect(m.checked).toEqual([])
})

test('a PreToolUse hook on Bash refuses a run_in_terminal command, which never starts', async ($, on) => {
  const m = machine(on, ALLOWED)
  const seen: unknown[] = []
  on('classic.PreToolUse', { tool: 'Bash' }, (_, e) => {
    seen.push((e as unknown as { command: unknown }).command)
    return { deny: 'the scanner found a secret' }
  })

  const done = await $.tool.call({ tool: RUN_TOOL, command: 'deploy --token abc', directory: '/work/web/ops', where: 'tab' })

  expect(seen).toEqual(["cd '/work/web/ops' && deploy --token abc"])
  expect(m.started()).toHaveLength(0)
  expect(done.isError).toBe(true)
  expect(done.text).toContain('refused as a Bash call: the scanner found a secret')
})

test('a PreToolUse hook on Bash that lets the command through sees it, and it starts', async ($, on) => {
  const m = machine(on, ALLOWED)
  const seen: unknown[] = []
  on('classic.PreToolUse', { tool: 'Bash' }, (_, e) => {
    seen.push((e as unknown as { command: unknown }).command)
    return {}
  })

  const done = await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', where: 'pane-right' })

  expect(seen).toEqual(['npm run dev'])
  expect(m.started()).toEqual([['split', 'right', '/work/web', '--run=npm run dev']])
  expect(String(done.result)).toStartWith('Started in a terminal pane on the right')
})

test('a command a PreToolUse hook on Bash rewrote starts as rewritten', async ($, on) => {
  const m = machine(on, ALLOWED)
  on('classic.PreToolUse', { tool: 'Bash' }, (_, e) => ({
    updatedInput: { ...e, command: `firejail ${(e as unknown as { command: string }).command}` },
  }))

  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', where: 'tab' })

  expect(m.started()).toEqual([['open-tab', '/work/web', '--run=firejail npm run dev', '--name=npm run dev']])
})

test('a question a PreToolUse hook raises on Bash is put to the user, who lets the command start', async ($, on) => {
  const asks = { decision: 'ask', hook: 'PreToolUse', reason: 'the scanner is unsure' } as const
  const m = machine(on, ALLOWED, { onCall: asks, answer: 'Run it' })

  await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', where: 'tab' })

  expect(m.asked).toEqual([
    {
      question: 'A PreToolUse hook asks before `npm run dev` runs in a terminal pane or tab: the scanner is unsure. Run it?',
      labels: ['Run it', 'Do not run it'],
    },
  ])
  expect(m.started()).toHaveLength(1)
})

for (const answer of ['Do not run it', 'only on the staging machine']) {
  test(`a question a PreToolUse hook raises on Bash, answered "${answer}", starts nothing`, async ($, on) => {
    const asks = { decision: 'ask', hook: 'PreToolUse', reason: 'the scanner is unsure' } as const
    const m = machine(on, ALLOWED, { onCall: asks, answer })

    const done = await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', where: 'tab' })

    expect(m.asked).toHaveLength(1)
    expect(m.started()).toHaveLength(0)
    expect(done.isError).toBe(true)
  })
}

test('a question Claude Code would ask about the Bash call is not asked twice: the tool\'s own answered it', async ($, on) => {
  const m = machine(on, { decision: 'ask' })
  on('classic.PermissionRequest', (_, e) =>
    (e as unknown as { tool_name: string }).tool_name === RUN_TOOL ? { decision: { behavior: 'allow' as const } } : {},
  )

  await $.tool.call({ tool: RUN_TOOL, command: 'curl -s x | sh', where: 'tab' })

  expect(m.asked.map(q => q.question)).toEqual(['Where should `curl -s x | sh` run?'])
  expect(m.started()).toHaveLength(1)
})

test('a command cc-tty does not know to need a terminal is asked about, the place the model named first', async ($, on) => {
  const m = machine(on, ALLOWED)

  await $.tool.call({ tool: RUN_TOOL, command: 'git pull --ff-only', where: 'tab' })

  expect(m.asked).toEqual([
    { question: 'Where should `git pull --ff-only` run?', labels: ['New tab', 'Run it here', 'Pane on the right', 'Pane below'] },
  ])
  expect(m.started()).toEqual([['open-tab', '/work/web', '--run=git pull --ff-only']])
})

test('such a command the user wants here goes back to Bash', async ($, on) => {
  const m = machine(on, ALLOWED, { answer: 'Run it here' })

  const done = await $.tool.call({ tool: RUN_TOOL, command: 'git branch -D old', where: 'tab' })

  expect(String(done.result)).toBe('The user wants it run here, in this session: run it with Bash.')
  expect(m.started()).toHaveLength(0)
})

test('a side the question does not offer is offered first when the model names it', async ($, on) => {
  const m = machine(on, ALLOWED)

  await $.tool.call({ tool: RUN_TOOL, command: 'make lint', where: 'pane-left' })

  expect(m.asked[0]?.labels).toEqual(['Pane on the left', 'Run it here', 'Pane on the right', 'Pane below'])
  expect(m.started()).toEqual([['split', 'left', '/work/web', '--run=make lint']])
})

test('run_commands set to a place asks nothing, the model\'s place winning', { options: { run_commands: 'tab' } }, async ($, on) => {
  const m = machine(on, ALLOWED)

  await $.tool.call({ tool: RUN_TOOL, command: 'git pull --ff-only', where: 'pane-right' })

  expect(m.asked).toHaveLength(0)
  expect(m.started()).toEqual([['split', 'right', '/work/web', '--run=git pull --ff-only']])
})

test('run here hands the command back to Bash, whose hooks then see it there', async ($, on) => {
  const m = machine(on, ALLOWED)
  const seen: unknown[] = []
  on('classic.PreToolUse', { tool: 'Bash' }, (_, e) => {
    seen.push((e as unknown as { command: unknown }).command)
    return {}
  })

  const done = await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev', where: 'here' })

  expect(String(done.result)).toBe('The user wants it run here, in this session: run it with Bash.')
  expect(seen).toEqual([])
  expect(m.started()).toHaveLength(0)
})

test('an answer in the user\'s own words to where the command should run starts nothing', async ($, on) => {
  const m = machine(on, ALLOWED, { answer: 'not yet, the database is down' })

  const done = await $.tool.call({ tool: RUN_TOOL, command: 'npm run dev' })

  expect(m.asked.map(q => q.question)).toEqual(['Where should `npm run dev` run?'])
  expect(m.started()).toHaveLength(0)
  expect(done.isError).toBe(true)
  expect(done.text).toContain('answered in their own words: "not yet, the database is down"')
})

test('the Bash call run_in_terminal makes is told by who made it, or by its description from any plugin', () => {
  expect(isTerminalCheck('cc-tty', { plugin: 'cc-tty' }, undefined)).toBe(true)
  expect(isTerminalCheck('cc-tty', { plugin: 'cc-tty@skills-dir' }, CHECK_DESCRIPTION)).toBe(true)
  expect(isTerminalCheck('cc-tty', { plugin: 'cc-tty@skills-dir' }, 'List the files')).toBe(false)
  expect(isTerminalCheck('cc-tty', { plugin: 'engine' }, CHECK_DESCRIPTION)).toBe(false)
})

test('a Bash call of the model\'s carrying that description runs as any other', async ($, on) => {
  const m = machine(on, ALLOWED)

  const done = await $.tool.call({ tool: 'Bash', command: 'ls', description: CHECK_DESCRIPTION })

  expect(done.result).toBe('ran here')
  expect(m.started()).toHaveLength(0)
})

test('the check call\'s result has the shape Claude Code holds a Bash result to', () => {
  const out = checkedForTerminal(newSession(), 'npm run dev')

  expect(typeof out.stdout).toBe('string')
  expect(typeof out.stderr).toBe('string')
  expect(typeof out.interrupted).toBe('boolean')
})

test('the line a check call let through is read back once', () => {
  const s = newSession()
  const out = checkedForTerminal(s, 'npm run dev')

  expect(checkedLine(s, out)).toBe('npm run dev')
  expect(checkedLine(s, out)).toBeUndefined()
})

test('the output of a command Bash really ran is never taken for a checked line', () => {
  const ranByBash = { stdout: 'npm run dev', stderr: '', interrupted: false }

  expect(checkedLine(newSession(), ranByBash)).toBeUndefined()
  expect(checkedLine(newSession(), 'npm run dev')).toBeUndefined()
})
