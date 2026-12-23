import type { FsEntry, On, SessionSendResult } from 'claude-code'
import { expect, mock } from 'claude-code/testing'
import type { Engine, MockClock } from 'claude-code/testing'
import FORMS from '../fixtures/cli-forms'
import ROUTE from '../fixtures/route'
import WAITING from '../fixtures/waiting'

export type { TabSession } from '../../hooks/cli'
import type { TabSession } from '../../hooks/cli'

export const API = '/work/api'
export const WEB = '/work/web'

/** What the hand-over question offers with no tab open on the repository, with one,
 * and with one once the user asked for a tab. */
export const CHOICES = ['Keep working here', 'Keep working here, for every repository', 'Open a new tab', 'Open a new Codex tab']
export const CHOICES_WITH_TAB = ['Keep working here', 'Keep working here, for every repository', 'Send to an open tab', 'Open a new tab']

/** Where `waiting where` says the watcher's files are. */
export const WAITING_DIR = '/state/waiting'

/** The sessions `route` lists (tests/fixtures/route.ts): what the mod reads of each. */
const [LISTED] = ROUTE.sessions satisfies TabSession[]
if (!LISTED) throw new Error('tests/fixtures/route.ts lists no session')

export const tab = (name: string, surface: string | null = '0x1'): TabSession => ({
  ...LISTED,
  session_id: `${name}-id`,
  cwd: API,
  name,
  account: null,
  terminal_id: surface,
})

type Form = { argv: string[]; optional?: string[][]; repeats?: boolean }

const VALUES: Record<string, string | string[]> = FORMS.values

const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** Whether an argument is what a form's word stands for. */
function stands(word: string, arg: string | undefined): boolean {
  if (arg === undefined) return false
  const pattern = word
    .split(/(<[a-z]+>)/)
    .map(part => {
      const values = VALUES[part]
      return Array.isArray(values) ? `(?:${values.map(escaped).join('|')})` : values === undefined ? escaped(part) : '[^]*'
    })
    .join('')
  return new RegExp(`^${pattern}$`).test(arg)
}

function follows(form: Form, args: string[]): boolean {
  const rest = [...args]
  for (const group of form.optional ?? []) {
    const at = rest.findIndex((_, i) => i > 0 && group.every((word, j) => stands(word, rest[i + j])))
    if (at > 0) rest.splice(at, group.length)
  }
  const last = form.argv.length - 1
  const argv = form.repeats ? [...form.argv, ...rest.slice(last + 1).map(() => form.argv[last] ?? '')] : form.argv
  return rest.length === argv.length && argv.every((word, i) => stands(word, rest[i]))
}

/** Whether a cc-tty command line is one of those the CLI's parser is tested
 * with (tests/fixtures/cli-forms.ts). */
export const isKnownForm = (args: string[]) => (FORMS.forms as Form[]).some(form => follows(form, args))

/** Fails the test that ran a cc-tty command line the CLI is not tested with. */
export function expectKnownForm(args: string[]): void {
  expect(isKnownForm(args), `cc-tty ${args.join(' ')}: not in tests/fixtures/cli-forms.ts`).toBe(true)
}

/** The watcher's files as its Python writers produce them
 * (tests/fixtures/waiting.ts). */
export const WATCHED = {
  sessions: WAITING['sessions.json'],
  pending: WAITING['pending.json'],
  trail: WAITING['trail.json'],
  byHandMs: WAITING.by_hand_seconds * 1000,
}

type Answer = string | undefined

const USAGE = { input_tokens: 1, output_tokens: 1, cache_creation_input_tokens: 0, cache_read_input_tokens: 0 }

/** The machine beneath the mod: what it asks of cc-tty, the user's answers, the
 * sessions it sends to. */
export type Setup = {
  /** The sessions open on the other repository that can take a task. */
  sessions?: TabSession[]
  /** A Codex tab open there cannot take a task. */
  codexOpen?: boolean
  /** Repositories in a temporary directory. */
  temporary?: boolean
  /** Where a new session on the other repository starts, when not at its root. */
  directory?: string
  /** cc-tty commands exiting 1. */
  failing?: string[]
  /** cc-tty commands exiting 1 the first time only. */
  failingOnce?: string[]
  /** cc-tty commands that never answer: killed once their timeout passes. */
  hanging?: string[]
  /** The answers to the questions, in turn; undefined dismisses one. */
  answers?: Answer[]
  /** What the model says the conversation settles, `unsaid` unless said otherwise, and
   * `unchanged` of a command given to judge;
   * `refuse` refuses the reading, `hang` never answers it; or what it answers to each
   * question. */
  context?: string | ((question: string) => string | Promise<string>)
  /** How a send to a session ends, delivered unless said otherwise; `reject` leaves
   * it unanswered, which rejects the mod's call. */
  send?: (to: string) => SessionSendResult | 'reject'
  /** The socket address `address` gives for a session id; none for the others. */
  addresses?: Record<string, string>
  /** What `start-turn` prints, a turn started unless said otherwise. */
  turn?: string
  env?: Record<string, string>
  /** The watcher's files, by name, each as the value its JSON holds. */
  files?: Record<string, unknown>
  /** What the prompt box holds. */
  draft?: string
}

export type World = {
  /** The cc-tty commands run, without `python3 <root>/scripts/cc-tty`. */
  ran: string[][]
  /** The timeout each of them got, in turn. */
  timeouts: (number | undefined)[]
  /** The questions asked, with their options. */
  asked: { question: string; options: string[]; descriptions: string[] }[]
  sent: { to: string; text: string }[]
  /** What the model was asked of the conversation, in turn. */
  contextRead: string[]
  /** The lines the mod wrote in the conversation. */
  logged: string[]
  /** The tool calls the mod let through. */
  passed: string[]
  clock: MockClock
  /** Writes one of the watcher's files, changed now, or removes it (`undefined`). */
  put: (name: string, value: unknown, mtimeMs?: number) => void
  /** The files the mod wrote, by path, and those it read, in turn. */
  written: Map<string, string>
  reads: string[]
  /** The slash commands the mod ran. */
  commands: string[]
  /** What the prompt box holds, and how many times a hook read it. */
  prompt: { text: string; reads: number }
}

/** Whether the model is given a command to judge. */
export const judges = (question: string) => question.includes('<command>')

/** `/work/<name>`: the repository holding a path under /work. */
const rootOf = (path: string) => (path.startsWith('/work/') ? path.split('/').slice(0, 3).join('/') : null)

/** A session in /work/web, its tool calls answered once the mod lets them through. */
export function world(on: On, setup: Setup = {}): World {
  const ran: string[][] = []
  const timeouts: (number | undefined)[] = []
  const failedOnce = new Set<string>()
  const asked: World['asked'] = []
  const sent: World['sent'] = []
  const contextRead: string[] = []
  const logged: string[] = []
  const passed: string[] = []
  const answers = [...(setup.answers ?? [])]
  const clock = mock.clock(on, { now: 1_000_000 })
  const files = new Map<string, { text: string; mtimeMs: number }>()
  const written = new Map<string, string>()
  const reads: string[] = []
  const commands: string[] = []
  const prompt = { text: setup.draft ?? '', reads: 0 }
  const put: World['put'] = (name, value, mtimeMs = clock.now()) => {
    if (value === undefined) files.delete(name)
    else files.set(name, { text: JSON.stringify(value), mtimeMs })
  }
  for (const [name, value] of Object.entries(setup.files ?? {})) put(name, value)
  mock.env(on, setup.env ?? {})
  on('ui.log', (_, e) => {
    logged.push(e.text)
    return { value: undefined }
  })
  on('session.cwd', () => ({ value: WEB }))
  on('session.root', () => ({ value: WEB }))
  on('session.id', () => ({ value: 'web-id' }))
  on('settings.read', () => ({ value: {} }))
  on('fs.list', () => ({
    value: [...files].map(
      ([name, file]): FsEntry => ({ name, kind: 'file', size: file.text.length, mtimeMs: file.mtimeMs, isLink: false }),
    ),
  }))
  on('fs.read', (_, e) => {
    reads.push(e.path)
    const file = files.get(e.path.slice(WAITING_DIR.length + 1))
    return file === undefined ? { deny: `no file ${e.path}` } : { value: file.text }
  })
  on('fs.write', (_, e) => {
    written.set(e.path, e.text)
    return { value: undefined }
  })
  on('prompt.read', () => {
    prompt.reads++
    return { value: { text: prompt.text, cursor: prompt.text.length } }
  })
  on('prompt.edit', (_, e) => ({
    text: e.text.slice(0, e.start) + e.inputText + e.text.slice(e.end),
    cursor: e.start + e.inputText.length,
  }))
  on('command.run', (_, e) => {
    commands.push(e.command)
    return {}
  })
  on('process.run', async (_, e) => {
    const args = e.argv.slice(2)
    const command = args[0] ?? ''
    expectKnownForm(args)
    ran.push(args)
    timeouts.push(e.init?.timeoutMs)
    if (setup.hanging?.includes(command)) {
      await clock.sleep(e.init?.timeoutMs ?? 30_000)
      return { deny: `cc-tty ${command} timed out` }
    }
    const failsOnce = (setup.failingOnce?.includes(command) ?? false) && !failedOnce.has(command)
    if (failsOnce) failedOnce.add(command)
    const fails = failsOnce || (setup.failing?.includes(command) ?? false)
    const root = args[0] === 'route' ? rootOf(args[1] ?? '') : null
    const route = {
      ...ROUTE,
      root,
      codex_open: root === API && setup.codexOpen,
      sessions: root === API ? (setup.sessions ?? []) : [],
      temporary: setup.temporary ?? false,
      directory: root === API && setup.directory ? setup.directory : root,
    }
    const stdout =
      command === 'route' ? JSON.stringify(route)
      : command === 'roots' ? JSON.stringify(args.slice(1).map(p => ({ root: rootOf(p), temporary: setup.temporary ?? false })))
      : command === 'address' ? JSON.stringify({ address: setup.addresses?.[args[1] ?? ''] ?? null })
      : command === 'auto-name' ? 'web\n'
      : command === 'start-turn' ? (setup.turn ?? '{"turn": "turn-1"}')
      : command === 'waiting' && args[1] === 'where' ? `${WAITING_DIR}\n`
      : command === 'waiting' && args[1] === 'id' ? `${args[2]}\n`
      : ''
    return {
      value: {
        exitCode: fails ? 1 : 0,
        stdout: fails ? '' : stdout,
        stderr: fails ? `cc-tty: ${args[0]} failed` : '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })
  on('tool.call', { tool: 'AskUserQuestion' }, (_, e) => {
    const { question, options = [] } = (
      e as unknown as { questions: { question: string; options?: { label: string; description?: string }[] }[] }
    ).questions[0] ?? { question: '' }
    const texts = [question, ...options.flatMap(o => [o.label, o.description ?? ''])]
    if (texts.some(t => t.length > 2000)) return { deny: 'InputValidationError: about 2,000 characters at most' }
    asked.push({ question, options: options.map(o => o.label), descriptions: options.map(o => o.description ?? '') })
    const answer = answers.shift()
    return answer === undefined ? { deny: 'dismissed' } : { result: { answers: { [question]: answer } } }
  })
  on('model.fork', (_, e) => {
    contextRead.push(e.prompt)
    const said = typeof setup.context === 'function' ? setup.context(e.prompt) : (setup.context ?? (judges(e.prompt) ? 'unchanged' : 'unsaid'))
    if (said === 'refuse') return { deny: 'the organization blocks this model' }
    if (said === 'hang') return new Promise(() => {})
    return Promise.resolve(said).then(text => ({ value: { isAnswered: true as const, text, usage: USAGE } }))
  })
  on('session.send', (_, e, next) => {
    sent.push({ to: e.to, text: e.text })
    const result = setup.send?.(e.to) ?? { isDelivered: true }
    return result === 'reject' ? next(e) : result
  })
  on('tool.call', (_, e) => {
    passed.push(e.tool)
    return { result: `${e.tool} ran` }
  })
  return { ran, timeouts, asked, sent, contextRead, logged, passed, clock, put, written, reads, commands, prompt }
}

/** A session started in a terminal tab, its first look at the watcher's files taken. */
export async function inTerminal($: Engine, on: On, setup: Setup = {}): Promise<World> {
  const w = world(on, { ...setup, env: { GHOSTTY_SURFACE_ID: '0x2a', ...setup.env } })
  on('tool.register', (_, e) => ({ value: { tool: `mcp__cc-tty__${e.name}` } }))
  on('session.messages', () => ({ value: [] }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: WEB, surface: 'terminal', isInteractive: true })
  await w.clock.settle()
  return w
}

/** The cc-tty commands run but the routes asked. */
export const opened = (w: World) => w.ran.filter(args => !['route', 'roots', 'address'].includes(args[0] ?? ''))

/** The paths routed, the session's own repository's left out. */
export const routes = (w: World) => w.ran.filter(args => args[0] === 'route' && args[1] !== WEB).map(args => args[1])
