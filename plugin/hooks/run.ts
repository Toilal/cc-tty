/* Commands that keep running, are watched or need a human, run in a terminal pane or
 * tab: the run_in_terminal tool, and the Bash guard offering the same. */

import type { EngineInterface } from 'claude-code'
import { choose, inOwnWords } from './ask'
import { cli, inSupportedTerminal, resolvePath } from './cli'
import type { Options, RunTarget } from './options'
import { RUN_TARGETS } from './options'
import type { Session } from './session'
import { watched, withClaudeName } from './watched'

const RUN_TOOL_NAME = 'run_in_terminal'
export const RUN_TOOL = 'mcp__cc-tty__run_in_terminal'
const RUN_HERE = 'Run it here'
const RUN_IT = 'Run it'
const DO_NOT_RUN = 'Do not run it'

const RUN_DESCRIPTION = [
  'Run, in a terminal pane or tab, a command that keeps running (a dev server, a watcher, `tail -f`, logs), that the user will want to watch (a long build, a deploy), or that needs a human (a login, a password, a prompt, an interactive tool).',
  'The user installed it for such commands, which Bash would hold up or leave nobody to answer; any other command goes to Bash as usual, above all one that ends quickly and whose output you need (a `git` command, a cleanup script).',
  'It is no way around a refusal: a command Bash refused, a permission rule, a hook or a worktree\'s isolation included, stays refused; tell the user instead.',
  'Without `where`, it asks the user whether to run it in a pane on the right, a pane below, a new tab, or here; follow their answer.',
  'Whether it starts follows Claude Code\'s permissions for the same command run with Bash, behind a `cd` to `directory` when one is given: the rules and the mode may have the user asked first or refuse it, and the PreToolUse hooks set on Bash see it and may ask or refuse too. A `directory` in another repository asks the user where that work goes, as a change there does.',
  "A command run in a pane or tab is the user's: you cannot read its output, so do not wait for it; ask the user when you need its result.",
].join(' ')

const PANE_SIDES = { right: 'on the right', down: 'below', left: 'on the left', up: 'above' }

type RunChoice = { target: Exclude<RunTarget, 'ask'>; label: string; description: string }

const RUN_CHOICES: readonly RunChoice[] = [
  {
    target: 'here',
    label: RUN_HERE,
    description: 'Claude runs it in this session, as usual: it reads the output, and keeps a long-running command in the background.',
  },
  {
    target: 'pane-right',
    label: 'Pane on the right',
    description: 'A terminal pane beside this session runs it: you watch it and answer it there, and Claude goes on without its output.',
  },
  { target: 'pane-down', label: 'Pane below', description: 'The same, in a terminal pane under this session.' },
  {
    target: 'tab',
    label: 'New tab',
    description: 'A terminal tab of its own, named after the command, runs it. Like the panes, it comes back after a crash.',
  },
]

/** The choice of a pane on a side the question does not offer, when Claude names it. */
function sideChoice(target: Exclude<RunTarget, 'ask'>): RunChoice | undefined {
  if (target !== 'pane-left' && target !== 'pane-up') return undefined
  const side = PANE_SIDES[target === 'pane-left' ? 'left' : 'up']
  return { target, label: `Pane ${side}`, description: `A terminal pane ${side} this session runs it.` }
}

/** Where the command runs: the option's choice, else the user's, `here` when nobody
 * answered; `words` when the user answered in their own words. `first`, the place
 * Claude named, leads the question. */
async function pickRunTarget(
  $: EngineInterface,
  s: Session,
  o: Options,
  command: string,
  first?: Exclude<RunTarget, 'ask'>,
): Promise<{ target: RunTarget; words?: string }> {
  if (o.runTarget !== 'ask') return { target: o.runTarget }
  const named = first && (RUN_CHOICES.find(c => c.target === first) ?? sideChoice(first))
  // A question takes four choices at most: a side named first drops the last.
  const choices = named ? [named, ...RUN_CHOICES.filter(c => c !== named)].slice(0, 4) : RUN_CHOICES
  const { label, words } = await choose($, s, `Where should \`${command}\` run?`, 'Command', [...choices])
  const picked = choices.find(c => c.label === label)
  return picked && picked.target !== 'here' ? { target: picked.target } : { target: 'here', words }
}

type Verdict = Awaited<ReturnType<EngineInterface['tool']['check']>>

async function sandboxed($: EngineInterface): Promise<boolean> {
  const sandbox = (await $.settings.read({ key: 'sandbox' })) as { enabled?: unknown } | undefined
  return sandbox?.enabled === true
}

const quoted = (word: string) => `'${word.replace(/'/g, `'\\''`)}'`

/** The command as a Bash call carries it, and the directory it runs in: behind a
 * `cd` to `directory` when that is not the session's own, so that Claude Code's
 * rules for leaving the working directories, and the hooks reading the line, see
 * where it runs. */
async function bashLine(
  $: EngineInterface,
  command: string,
  directory?: string,
): Promise<{ line: string; dir: string }> {
  const cwd = await resolvePath($, '.')
  const dir = directory ? await resolvePath($, directory) : cwd
  return { line: dir === cwd ? command : `cd ${quoted(dir)} && ${command}`, dir }
}

/** What Claude Code decides for a command line a pane or a tab would run: the same
 * as for that line run with Bash, and whether Bash's own verdict was a question.
 * `where` and `run_commands` pick the place, never whether it runs. A Bash allow that
 * may rest on the sandbox is no allow here: a pane runs outside it. */
async function commandVerdict($: EngineInterface, line: string): Promise<{ verdict: Verdict; bashAsks: boolean }> {
  const bash = await $.tool.check({ tool: 'Bash', input: { command: line } })
  if (bash.decision === 'deny') {
    const reason = `cc-tty: Claude Code refuses \`${line}\` as a Bash call${bash.reason ? `: ${bash.reason}` : '.'}`
    return { verdict: { decision: 'deny', reason }, bashAsks: false }
  }
  if (bash.decision === 'allow' && (bash.rule || !(await sandboxed($)))) {
    return { verdict: { decision: 'allow' }, bashAsks: false }
  }
  const bashAsks = bash.decision === 'ask'
  const why = bashAsks ? 'Claude Code would ask before running it with Bash.' : 'It runs outside the sandbox.'
  return { verdict: { decision: 'ask', reason: `Run \`${line}\` in a terminal pane or tab? ${why}` }, bashAsks }
}

/** run_in_terminal's permission check, `own` being Claude Code's decision for the
 * tool itself. A refusal stands. A question someone raised on the tool (a rule, a
 * hook, a setting, a plugin) stands too, unless Bash's verdict on the command is a
 * refusal; the default question of a tool nobody decided on gives way to that
 * verdict, but for a question, its own. An allow both give, or that question, is
 * `own`, handed up as heard: a question of the plugin's making is the person's,
 * put to the user on every call, which auto mode's classifier never settles, and an
 * organization's plugin may hold Claude Code's verdict over one a person's plugin
 * rewrote. */
export async function runVerdict($: EngineInterface, own: Verdict, input: unknown): Promise<Verdict> {
  if (own.decision === 'deny') return own
  const { command, directory } = (input ?? {}) as { command?: unknown; directory?: unknown }
  if (typeof command !== 'string') return { decision: 'deny', reason: 'cc-tty: no command given.' }
  const { line } = await bashLine($, command, typeof directory === 'string' ? directory : undefined)
  const { verdict: bash, bashAsks } = await commandVerdict($, line)
  if (own.decision === 'allow' && bash.decision === 'allow') return own
  const raised = own.decision === 'ask' && Boolean(own.rule || own.hook || own.setting || own.plugin)
  if (raised && bash.decision !== 'deny') return own
  return own.decision === 'ask' && bashAsks ? own : bash
}

export const CHECK_DESCRIPTION = 'cc-tty: checked for a terminal pane or tab, not run here'

/** Whether a Bash call is the one run_in_terminal makes of its command, which runs
 * nothing: `name` is this plugin's, `origin` who made the call. The description
 * tells it too, should the two names be spelled apart. */
export function isTerminalCheck(name: string, origin: { plugin: string }, description: unknown): boolean {
  return origin.plugin === name || (origin.plugin !== 'engine' && description === CHECK_DESCRIPTION)
}

/** What stands for Bash's result on the call run_in_terminal makes of its command, in
 * the shape Claude Code holds a Bash result to: the line as the hooks left it, for the
 * pane or tab to run, as its output. The line is noted in `s`, so that the output of a
 * command Bash really ran is never taken for it. */
export function checkedForTerminal(s: Session, command: unknown) {
  const line = typeof command === 'string' ? command : ''
  s.checkedForTerminal.add(line)
  return { stdout: line, stderr: '', interrupted: false, isImage: false, noOutputExpected: false }
}

/** The line a check call's result carries, once `checkedForTerminal` gave it. */
export function checkedLine(s: Session, result: unknown): string | undefined {
  const line = (result as { stdout?: unknown } | undefined)?.stdout
  return typeof line === 'string' && line && s.checkedForTerminal.delete(line) ? line : undefined
}

/** The verdict on the Bash call run_in_terminal makes of its command, `beneath`
 * being Claude Code's. Such a call opens no dialog, a question on it running the
 * command unasked: one a hook raised there (`PreToolUse`), which the check made for
 * the tool could not see, is put to the user here; any other was answered when the
 * tool was allowed. */
export async function checkedVerdict(
  $: EngineInterface,
  s: Session,
  input: unknown,
  beneath: Verdict,
): Promise<Verdict> {
  if (beneath.decision !== 'ask') return beneath
  if (!beneath.hook) return { decision: 'allow' }
  const line = String((input as { command?: unknown } | undefined)?.command)
  const why = beneath.reason ? `: ${beneath.reason}` : ''
  const { label, words } = await choose(
    $,
    s,
    `A ${beneath.hook} hook asks before \`${line}\` runs in a terminal pane or tab${why}. Run it?`,
    'Command',
    [
      { label: RUN_IT, description: 'The command starts in the pane or tab.' },
      { label: DO_NOT_RUN, description: 'Nothing starts, and Claude is told you refused.' },
    ],
  )
  if (label === RUN_IT) return { decision: 'allow' }
  return {
    decision: 'deny',
    reason:
      words !== undefined
        ? inOwnWords(`whether \`${line}\` may run, as a ${beneath.hook} hook asks`, words)
        : `the user did not allow it, asked as a ${beneath.hook} hook wants${why}.`,
  }
}

/** Starts `command` in `dir`, in a pane or a tab; resolves where it went. */
async function place(
  $: EngineInterface,
  target: Exclude<RunTarget, 'ask' | 'here'>,
  dir: string,
  command: string,
  name?: string,
): Promise<string> {
  // One argument each: a value starting with a dash is no option to cc-tty's parser.
  const named = name ? [`--name=${name}`] : []
  if (target === 'tab') {
    await cli($, ['open-tab', dir, `--run=${command}`, ...named])
    return 'a new terminal tab'
  }
  const side = target.slice('pane-'.length) as keyof typeof PANE_SIDES
  await cli($, ['split', side, dir, `--run=${command}`, ...named])
  return `a terminal pane ${PANE_SIDES[side]}`
}

export async function registerRunTool($: EngineInterface): Promise<void> {
  await $.tool.register({
    name: RUN_TOOL_NAME,
    description: RUN_DESCRIPTION,
    inputSchema: {
      type: 'object',
      properties: {
        command: { type: 'string', description: 'The shell command to run.' },
        name: { type: 'string', description: 'A short name for its tab or pane (default: the command).' },
        directory: { type: 'string', description: 'Where it runs (default: the current directory).' },
        where: {
          type: 'string',
          enum: [...RUN_TARGETS.filter(t => t !== 'ask')],
          description:
            'Only when the user said where this command should run, asking for it: a pane on that side, a new tab, or here ' +
            '(then run it with Bash); never a habit kept from earlier commands or a summary. It overrides the setting and ' +
            'skips the question of where for a command cc-tty knows keeps running or needs a human; for any other, the ' +
            'user is still asked, with that choice first. Whether it runs still follows Claude Code\'s permissions for that command.',
        },
      },
      required: ['command'],
    },
    isDeferred: false,
  })
}

export type RunInput = { command: string; name?: string; directory?: string; where?: unknown }

/** The run_in_terminal tool, served once Claude Code allowed the command: what
 * Claude is told of where it went, or why nothing started. Bound for a pane or a
 * tab, the command is first handed to a Bash call that runs nothing, so that the
 * hooks set on Bash (`PreToolUse`, other plugins') see it, refuse it or rewrite it
 * as they would a command Bash runs. */
export async function serveRunInTerminal(
  $: EngineInterface,
  s: Session,
  o: Options,
  input: RunInput,
): Promise<{ result: string } | { deny: string }> {
  if (!(await inSupportedTerminal($))) return { result: 'This session does not run in a terminal cc-tty supports: run the command with Bash.' }
  const said = RUN_TARGETS.find((t): t is Exclude<RunTarget, 'ask'> => t === input.where && t !== 'ask')
  // `where` is the model's word: it places unasked only a command known to need a terminal.
  const placed = said === 'here' || o.runTarget !== 'ask' || watched(input.command, o.runRules)
  const { target, words }: { target: RunTarget; words?: string } =
    said && placed ? { target: said } : await pickRunTarget($, s, o, input.command, said)
  if (words !== undefined) return { deny: inOwnWords(`where \`${input.command}\` should run`, words) }
  const { line, dir } = await bashLine($, input.command, input.directory)
  if (target === 'here' || target === 'ask') {
    s.runHere.add(input.command).add(line)
    return { result: 'The user wants it run here, in this session: run it with Bash.' }
  }
  const checked = await $.tool.call({ tool: 'Bash', command: line, description: CHECK_DESCRIPTION })
  if (checked.deny !== undefined) {
    return { deny: `cc-tty: \`${input.command}\` was not started, refused as a Bash call: ${checked.deny}` }
  }
  const allowed = checkedLine(s, checked.result)
  if (allowed === undefined) {
    return {
      deny:
        `cc-tty: \`${input.command}\` was not started in a pane or tab: the hooks set on Bash ` +
        'could not be asked about it. Ask the user how to proceed.',
    }
  }
  // A `claude` it starts takes the name Claude gave the pane or the tab.
  const named = (command: string) => (input.name ? withClaudeName(command, input.name) : command)
  const went =
    allowed === line
      ? await place($, target, dir, named(input.command), input.name)
      : await place($, target, dir, named(allowed), input.name ?? input.command)
  return { result: `Started in ${went}; the user watches it there. Do not run it again here, and do not wait for it.` }
}

/** The Bash guard, once Bash's own permission check let the command run: why the
 * Bash call is denied once a pane or a tab runs its command, or once the user
 * answered in their own words; undefined to run it here. */
export async function bashInTerminal(
  $: EngineInterface,
  s: Session,
  o: Options,
  command: unknown,
): Promise<string | undefined> {
  if (o.runTarget === 'here' || typeof command !== 'string' || s.runHere.has(command) || !watched(command, o.runRules)) {
    return undefined
  }
  if (!(await inSupportedTerminal($)) || (await sandboxed($))) return undefined
  const { target, words } = await pickRunTarget($, s, o, command)
  if (words !== undefined) return inOwnWords(`where \`${command}\` should run`, words)
  if (target === 'here' || target === 'ask') {
    s.runHere.add(command)
    return undefined
  }
  const went = await place($, target, await $.session.cwd(), command)
  return `cc-tty: the user started this command in ${went} and watches it there. Do not run it here, and do not wait for it.`
}
