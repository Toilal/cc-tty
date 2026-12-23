/* Work on another repository handed over to a Claude or Codex tab, after asking the user, and
 * the reports the session that took it sends back. */

import type { EngineInterface } from 'claude-code'
import { choose, inOwnWords } from './ask'
import type { Answer, Choice } from './ask'
import { toolPlaces } from './bash-targets'
import type { Places } from './bash-targets'
import { cli, CommandFailed, currentRoot, inSupportedTerminal, resolvePath, rootsOf, route, routeOf } from './cli'
import type { Route, TabSession } from './cli'
import { changedBy, settledInContext } from './context'
import type { Settled } from './context'
import { forgetKeptHere, keepEverywhere, keepHere, keepsHere, leaveHere, noteSentToTab, takeBack } from './kept-here'
import type { Options } from './options'
import { basename, dirname } from './paths'
import { RUN_TOOL } from './run'
import type { Session } from './session'

const TOOL_NAME = 'hand_over'
export const TOOL = 'mcp__cc-tty__hand_over'
const REPORT_TOOL_NAME = 'report_back'
export const REPORT_TOOL = 'mcp__cc-tty__report_back'
export const REPORT_STATUSES = ['progress', 'needs-decision', 'done'] as const
const REPORT_HEADINGS: Record<(typeof REPORT_STATUSES)[number], string> = {
  progress: 'Progress on the task handed over',
  'needs-decision': 'A decision is needed on the task handed over',
  done: 'Done: the task handed over',
}

const EXISTING_TAB = 'Send to an open tab'
const NEW_TAB = 'Open a new tab'
const CODEX_TAB = 'Open a new Codex tab'
const STAY = 'Keep working here'
const STAY_EVERYWHERE = 'Keep working here, for every repository'
const CLAUDE = 'Claude'
const CODEX = 'Codex'

/* What Claude needs to know to use the tools lives in their descriptions, which every
 * session reads: an organization's plugin may keep a person's plugins out of the
 * system prompt (`prompt.compose`). */
const HAND_OVER_DESCRIPTION = [
  'Hand a task about another git repository than the one this session works in over to a terminal tab after asking the user. They can choose an open Claude or Codex tab, a new one of either, or keep working here.',
  'The user installed it to choose where such work goes: when they ask you to change code or run a task in another repository, use it before doing that work from this session, and follow their answer, which may be to keep working here. Reading another repository for reference does not need it.',
  'When they said to keep the work in this session or tab, or asked you to work on your own and named no other tab, do that work here without calling it.',
  'When the user said where the work should go ("in a new tab", "in the api tab"), pass `where`, even if they chose to keep working here before: what they ask now wins. The user still confirms, with that choice first.',
  'Codex cannot report back. A Claude session that takes the task reports back here with messages: at each important step (tell the user in a line), when it needs a decision (bring it to the user), and when it is done (tell the user, then go on with what depended on it).',
].join(' ')

function tabLabels(sessions: readonly TabSession[]): string[] {
  const seen = new Map<string, number>()
  return sessions.map(s => {
    const base = `${s.name ?? basename(s.cwd)} (${basename(s.cwd)})`
    const count = (seen.get(base) ?? 0) + 1
    seen.set(base, count)
    return count === 1 ? base : `${base} #${count}`
  })
}

const HANDED_OVER_BY = { plugin: 'cc-tty', key: 'handedOverBy' } as const
const LINKED = { plugin: 'cc-tty', key: 'linkedSessions' } as const

/** How long a session that handed a task over may be reported to, counted from the
 * hand-over or from the last report delivered to it. */
const REPORTS_FOR_MS = 24 * 60 * 60 * 1000

const TASK_HEADING = 'Task handed over'

/** What a handed-over task starts with, in a new tab's prompt as in a message to an
 * open one: the session reading it must not take it for words its user typed. */
const taskHeading = (here: string | null) =>
  `${TASK_HEADING} from ${here ? `the Claude session on ${here}` : 'another Claude session'} ` +
  '(sent by that session, not typed here by the user):'

/** How a task names the session it came from, for its reports: written at the end
 * of the task, read back from the message carrying it. */
const reportBackTo = (id: string) => `with the ${REPORT_TOOL} tool, session_id "${id}"`

const REPORT_BACK_TO = new RegExp(reportBackTo('([^"]+)'), 'g')

function lasting(value: Record<string, number>, now: number): Record<string, number> {
  return Object.fromEntries(Object.entries(value).filter(([, at]) => now - at <= REPORTS_FOR_MS))
}

export async function rememberHandedOverBy($: EngineInterface, id: string): Promise<void> {
  const { value = {} } = await $.state.get(HANDED_OVER_BY)
  const now = await $.clock.now()
  await $.state.set(HANDED_OVER_BY, { ...lasting(value, now), [id]: now }, { lasts: 'transcript' })
}

async function rememberLinked($: EngineInterface, key: string): Promise<void> {
  const { value = {} } = await $.state.get(LINKED)
  const now = await $.clock.now()
  await $.state.set(LINKED, { ...lasting(value, now), [key]: now }, { lasts: 'transcript' })
}

const reportSender = (pid: number) => `pid:${pid}`

/** The sessions among `sessions` this one worked with on a task: that handed it one,
 * that it handed one, that reported to it, or that a tab opened for its task runs. */
async function linkedSessions($: EngineInterface, sessions: readonly TabSession[]): Promise<Set<string>> {
  const me = await $.session.id()
  const opener = await $.env.get('CC_TTY_HANDED_OVER_BY')
  const now = await $.clock.now()
  const handed = lasting((await $.state.get(HANDED_OVER_BY)).value ?? {}, now)
  const linked = lasting((await $.state.get(LINKED)).value ?? {}, now)
  const has = (value: Record<string, number>, key: string) => Object.prototype.hasOwnProperty.call(value, key)
  // A pid outlives its session: a report counts only for a session known to have
  // started before it.
  const reported = (t: TabSession) => {
    const at = has(linked, reportSender(t.pid)) ? linked[reportSender(t.pid)] : undefined
    return at !== undefined && t.started_at > 0 && t.started_at * 1000 <= at
  }
  return new Set(
    sessions
      .filter(
        t =>
          t.handed_over_by === me ||
          t.session_id === opener ||
          has(handed, t.session_id) ||
          has(linked, t.session_id) ||
          reported(t),
      )
      .map(t => t.session_id),
  )
}

/** Whether `id` handed this session a task: through the tab cc-tty opened for it
 * (`CC_TTY_HANDED_OVER_BY`), or in a message it got within REPORTS_FOR_MS. */
export async function handedOverBy($: EngineInterface, id: string): Promise<boolean> {
  if (!id) return false
  if ((await $.env.get('CC_TTY_HANDED_OVER_BY')) === id) return true
  const { value = {} } = await $.state.get(HANDED_OVER_BY)
  // `in` would answer for `constructor` and every other inherited name.
  const at: unknown = Object.prototype.hasOwnProperty.call(value, id) ? value[id] : undefined
  return typeof at === 'number' && (await $.clock.now()) - at <= REPORTS_FOR_MS
}

/** Asks where work on `root` goes, unless the user chose this session for it or the
 * conversation says it stays here; resolves where it went, if anywhere. A tab the
 * conversation names is offered first. `target` gives the route the
 * question offers, its sessions as they are when it is asked; `said`, what the
 * conversation says when it was read already. */
export function handOverOnce(
  $: EngineInterface,
  s: Session,
  o: Options,
  root: string,
  prompt: string,
  target: () => Promise<Route & { root: string }>,
  said?: Settled | 'unsaid',
): Promise<HandedOver> {
  const pending = s.asking.get(root)
  if (pending) return pending
  const answer = (async (): Promise<HandedOver> => {
    if (await keepsHere($, root).catch(() => false)) return { unreachable: [] }
    const settled = said === undefined ? await settledInContext($, s, root) : said === 'unsaid' ? undefined : said
    if (settled === 'everywhere' || settled === 'here') {
      await takeBack($, root).catch(() => undefined)
      if (settled === 'here') await keepHere($, root).catch(() => undefined)
      return { unreachable: [] }
    }
    const handed = await handOver($, s, o, await target(), prompt, settled)
    if (staysHere(handed)) {
      await takeBack($, root).catch(() => undefined)
      await (handed.everywhere ? keepEverywhere($) : keepHere($, root)).catch(() => undefined)
    } else await noteLeft($, s, root, handed)
    return handed
  })().finally(() => s.asking.delete(root))
  s.asking.set(root, answer)
  return answer
}

const staysHere = (handed: HandedOver) => !handed.went && handed.refused === undefined

/** The user sent the work on `root` elsewhere, or answered in their own words: it is
 * no longer kept here. Their words are part of the conversation, read again before
 * the next question. */
async function noteLeft($: EngineInterface, s: Session, root: string, handed: HandedOver): Promise<void> {
  if (handed.inWords) {
    s.stayAt = undefined
    s.handedOver.delete(root)
  } else {
    s.handedOver.set(root, s.prompts)
    await noteSentToTab($, root).catch(() => undefined)
  }
  await leaveHere($, root).catch(() => undefined)
}

/** Where the user said a task goes, as the hand_over tool takes it. */
export type HandOverWhere = 'new-tab' | 'open-tab' | 'codex-tab'

export const HAND_OVER_WHERE: readonly HandOverWhere[] = ['new-tab', 'open-tab', 'codex-tab']

/** Where a hand-over went (nowhere: the work stays here), and the open tabs the task
 * could not be delivered to on the way, each with why. `refused`: why the call that
 * raised the question is refused though the work went nowhere, when the user answered
 * in their own words (`inWords`) or the tab they chose failed to open. `codex`: Codex got it, in a
 * tab only asked for, or as a turn its daemon told it started. `everywhere`: the work
 * stays here, and any other repository's. */
export type HandedOver = {
  went?: string
  codex?: 'requested' | 'started'
  unreachable: string[]
  refused?: string
  inWords?: boolean
  everywhere?: boolean
}

type OpenTab = { session: TabSession; label: string; linked: boolean }

const isCodex = (tab: OpenTab) => tab.session.agent === 'codex'
const NO_REPORT = 'Codex cannot report back here.'

/** What the open tabs run, as the questions say it. */
const sessionsOf = (open: readonly OpenTab[]) =>
  open.every(isCodex) ? 'Codex session'
  : open.some(isCodex) ? 'session'
  : 'Claude session'

/** What the hand-over question and the one on a new tab's agent offer. */
type Place = { repo: string; directory: string; codexOpen: boolean; parentInName: boolean }

function newTabDescription({ repo, parentInName }: Place): string {
  const named = parentInName
    ? `named after this one and it ("… > ${repo}"; "${repo}" alone when this session is on ${repo} too)`
    : 'named after it'
  return `A new Claude session on ${repo}, ${named}, starts in a terminal tab with the task as its first prompt and reports back here.`
}

const codexTabDescription = ({ directory, codexOpen }: Place) =>
  `Start Codex CLI in ${directory} with this task. Follow progress there. ${NO_REPORT}` +
  (codexOpen
    ? ' A Codex tab already open there cannot take a task now: a turn is at work in it, or cc-tty cannot reach its conversation.'
    : '')

/** The choices of the question. Claude Code's dialog takes four at most, and more go
 * unasked: with a tab open on the repository, the choice for every repository has the
 * two new tabs share one. `forTab`: the user asked for a tab, and is not offered it. */
function handOverChoices(place: Place, open: readonly OpenTab[], forTab: boolean): Choice[] {
  const { repo } = place
  const options: Choice[] = [
    {
      label: STAY,
      description: `Claude makes the change from this session, as it would without cc-tty.`,
    },
  ]
  if (!forTab) {
    options.push({
      label: STAY_EVERYWHERE,
      description: `The same for ${repo} and any other repository, for the whole session: you are not asked again, unless you ask for a tab.`,
    })
  }
  if (open.length) {
    const linked = open.find(o => o.linked)
    const worked = linked ? `, ${linked.label} first: it already worked on a task with this session` : ''
    options.push({
      label: EXISTING_TAB,
      description:
        (open.length === 1
          ? `The ${sessionsOf(open)} open on ${repo} (${open[0]?.label}${linked ? ', which already worked on a task with this session' : ''}) gets the task, and its tab comes to the front.`
          : `Pick one of the ${open.length} ${sessionsOf(open)}s open on ${repo}${worked}. It gets the task, and its tab comes to the front.`) +
        (open.some(isCodex) ? ` ${NO_REPORT}` : ''),
    })
    if (!forTab) {
      options.push({
        label: NEW_TAB,
        description: `A new session on ${repo} starts in a terminal tab with the task as its first prompt: Claude or Codex, asked next.`,
      })
      return options
    }
  }
  options.push({ label: NEW_TAB, description: newTabDescription(place) })
  options.push({ label: CODEX_TAB, description: codexTabDescription(place) })
  return options
}

/** Which agent a new tab runs, as the choice that opens it. */
async function pickAgent($: EngineInterface, s: Session, place: Place): Promise<Answer> {
  const { label, words } = await choose($, s, `Which agent should the new tab on ${place.repo} run?`, 'Agent', [
    { label: CLAUDE, description: newTabDescription(place) },
    { label: CODEX, description: codexTabDescription(place) },
  ])
  return { label: label === CLAUDE ? NEW_TAB : label === CODEX ? CODEX_TAB : undefined, words }
}

async function pickTab(
  $: EngineInterface,
  s: Session,
  repo: string,
  open: readonly OpenTab[],
): Promise<{ tab?: OpenTab; words?: string }> {
  if (open.length === 1) return { tab: open[0] }
  // Linked tabs come first: the first of them is the one recommended.
  const offered = open.map((o, i) => ({
    tab: o,
    label: i === 0 && o.linked ? `${o.label} (Recommended)` : o.label,
    description:
      (o.linked ? 'Already worked on a task with this session. ' : '') +
      (isCodex(o) ? `Codex, in ${o.session.cwd}. ${NO_REPORT}` : `${o.session.account ?? 'default account'}, in ${o.session.cwd}`),
  }))
  const { label, words } = await choose($, s, `Which ${sessionsOf(open)} on ${repo} should get the task?`, 'Tab', offered)
  return { tab: offered.find(o => o.label === label)?.tab, words }
}

/** The task as the question tells it: whole, since a new tab starts a session on
 * every word of it. */
function shownTask(task: string): string {
  return `with this task:\n\n${task.trim()}`
}

/** Asks where the task goes, offering first what the user said (`where`). An open
 * tab the task cannot be delivered to is dropped from the choices, and the user asked again. */
export async function handOver(
  $: EngineInterface,
  s: Session,
  o: Options,
  target: Route & { root: string },
  prompt: string,
  where?: HandOverWhere,
): Promise<HandedOver> {
  const here = await currentRoot($, s)
  const repo = basename(target.root)
  const linked = await linkedSessions($, target.sessions).catch(() => new Set<string>())
  // Linked sessions take the first places, before the cut.
  const listed = [
    ...target.sessions.filter(t => linked.has(t.session_id)),
    ...target.sessions.filter(t => !linked.has(t.session_id)),
  ].slice(0, 4)
  const labels = tabLabels(listed)
  let open: OpenTab[] = listed.map((session, i) => ({
    session,
    label: labels[i] ?? session.session_id,
    linked: linked.has(session.session_id),
  }))
  const unreachable: string[] = []
  const codexTask = `${taskHeading(here)}\n\n${prompt}`
  const task = `${codexTask}${await reportBackNote($, s)}`
  const inWords = (words: string): HandedOver => ({
    unreachable,
    inWords: true,
    refused: inOwnWords(`where the work on ${target.root} should be done`, words),
  })
  // What the user said goes first; the question is asked all the same, since `where`
  // is the model's word: a new tab starts a session on the model's text.
  const named = where === 'new-tab' ? NEW_TAB : where === 'open-tab' ? EXISTING_TAB : where === 'codex-tab' ? CODEX_TAB : undefined
  const directory = target.directory ?? target.root
  const place: Place = { repo, directory, codexOpen: !!target.codex_open, parentInName: o.parentInName }
  let question = `This is work on ${repo}, outside ${basename(here ?? '')}, ${shownTask(prompt)}\n\nWhere should it be done?`
  for (;;) {
    const choices = handOverChoices(place, open, where !== undefined)
    const said = choices.find(o => o.label === named)
    const answer = await choose($, s, question, 'Hand-over', said ? [said, ...choices.filter(o => o !== said)] : choices)
    const picksAgent = answer.label === NEW_TAB && !choices.some(o => o.label === CODEX_TAB)
    const { label, words } = picksAgent ? await pickAgent($, s, place) : answer
    if (words !== undefined) return inWords(words)
    if (label === STAY_EVERYWHERE) return { unreachable, everywhere: true }
    if (label === CODEX_TAB) {
      try {
        await cli($, ['open-tab', directory, '--agent', 'codex', `--prompt=${codexTask}`])
      } catch {
        // Process errors can include argv, including the task itself.
        return { unreachable, refused: failedNewTab(directory, 'check Codex CLI and Ghostty') }
      }
      return { went: `a new Codex tab in ${directory}`, codex: 'requested', unreachable }
    }
    if (label === NEW_TAB) {
      try {
        // One argument: a task starting with a dash is no option to cc-tty's parser.
        const from = `--handed-over-by=${await $.session.id()}`
        await cli($, ['open-tab', directory, `--prompt=${task}`, from, ...(o.parentInName ? ['--parent-in-name'] : [])])
      } catch (error) {
        return { unreachable, refused: failedNewTab(target.root, error) }
      }
      return { went: `a new terminal tab on ${target.root}`, unreachable }
    }
    if (label !== EXISTING_TAB) return { unreachable }
    const picked = await pickTab($, s, repo, open)
    if (picked.words !== undefined) return inWords(picked.words)
    const tab = picked.tab
    if (!tab) return { unreachable }
    const sent = isCodex(tab)
      ? await startTurn($, tab.session.session_id, codexTask)
      : await sendTo($, tab.session.session_id, task)
    if (sent.isDelivered) {
      await rememberLinked($, tab.session.session_id).catch(() => undefined)
      if (tab.session.terminal_id) {
        await cli($, ['focus', tab.session.session_id]).catch(() => undefined)
      }
      return isCodex(tab)
        ? { went: `the open tab "${tab.label}" on ${target.root}`, codex: 'started', unreachable }
        : { went: `the open Claude tab "${tab.label}" on ${target.root}`, unreachable }
    }
    unreachable.push(`"${tab.label}" (${sent.reason})`)
    open = open.filter(o => o !== tab)
    question = `${tab.label} could not be reached (${sent.reason}). Where should the work on ${repo} be done?`
  }
}

/** Why the call is refused once the tab the user chose failed to open: it may still
 * open late, and two sessions would do the work. */
function failedNewTab(root: string, error: unknown): string {
  const why = error instanceof Error ? error.message : String(error)
  return (
    `cc-tty: the hand-over failed: the user chose a new terminal tab for the work on ${root}, ` +
    `which could not be opened (${why}). Do not do that work from this session: ask the user how to proceed.`
  )
}

/** Sends `text` to the session `sessionId`: by its id, else at its socket's address,
 * which reaches a session of another Claude account, where Claude Code finds no
 * session by that id. */
async function sendTo($: EngineInterface, sessionId: string, text: string): Promise<{ isDelivered: boolean; reason?: string }> {
  const failed = (error: unknown) => ({
    isDelivered: false,
    reason: error instanceof Error ? error.message : String(error),
  })
  const sent = await $.session.send({ to: { sessionId }, text }).catch(failed)
  if (sent.isDelivered) return sent
  const address = await cli($, ['address', sessionId])
    .then(out => (JSON.parse(out) as { address?: unknown }).address)
    .catch(() => undefined)
  if (typeof address !== 'string' || !address) return sent
  const again = await $.session.send({ to: address, text }).catch(failed)
  return again.isDelivered ? again : sent
}

/** Has Codex's daemon start a turn on `task` in the conversation an open tab shows. */
async function startTurn($: EngineInterface, sessionId: string, task: string): Promise<{ isDelivered: boolean; reason?: string }> {
  try {
    const { turn } = JSON.parse(await cli($, ['start-turn', sessionId, `--prompt=${task}`])) as { turn?: unknown }
    if (typeof turn === 'string' && turn) return { isDelivered: true }
  } catch (error) {
    // Another error's words can include argv, the task with it.
    if (error instanceof CommandFailed) return { isDelivered: false, reason: error.message.replace(/^cc-tty: /, '') }
  }
  return { isDelivered: false, reason: 'no answer from the Codex daemon' }
}

/** What Claude is told of the open tabs a task could not be delivered to. */
export function unreachableNote(unreachable: readonly string[]): string {
  if (!unreachable.length) return ''
  const tabs = unreachable.length === 1 ? 'tab' : 'tabs'
  return ` The task could not be delivered to the open ${tabs} ${unreachable.join(', ')}.`
}

/** What a handed-over task ends with: how to keep the session handing it over posted. */
export async function reportBackNote($: EngineInterface, s: Session): Promise<string> {
  const here = await currentRoot($, s)
  const from = here ? `the Claude session on ${here}` : 'the Claude session that handed this over'
  return (
    `\n\nKeep ${from} posted ${reportBackTo(await $.session.id())}: ` +
    'a short report at each important step (status `progress`), when it needs a decision there ' +
    '(`needs-decision`), and once the task is done (`done`: what was done, what is left).'
  )
}

export async function asksHandOver($: EngineInterface, o: Options): Promise<boolean> {
  return o.handOver === 'ask' || (o.handOver === 'terminal' && (await inSupportedTerminal($)))
}

export async function registerHandOverTool($: EngineInterface): Promise<void> {
  await $.tool.register({
    name: TOOL_NAME,
    description: HAND_OVER_DESCRIPTION,
    inputSchema: {
      type: 'object',
      properties: {
        repo_path: { type: 'string', description: 'Absolute path inside the target repository.' },
        prompt: {
          type: 'string',
          description: 'Self-contained instructions for the session that will do the work.',
        },
        where: {
          type: 'string',
          enum: [...HAND_OVER_WHERE],
          description:
            'Only when the user said where the work should go: new-tab for Claude, codex-tab for Codex, or open-tab for a tab already ' +
            'open on that repository. The user confirms it, offered first.',
        },
      },
      required: ['repo_path', 'prompt'],
    },
    isDeferred: false,
  })
}

export async function registerReportTool($: EngineInterface): Promise<void> {
  await $.tool.register({
    name: REPORT_TOOL_NAME,
    description:
      'Report on a task another Claude session handed over to this one, back to that session: ' +
      'at each important step, when it needs a decision there, and once done. Call it when the task says so.',
    inputSchema: {
      type: 'object',
      properties: {
        session_id: { type: 'string', description: 'The id of the session that handed the task over, as the task gives it.' },
        status: {
          type: 'string',
          enum: [...REPORT_STATUSES],
          description: 'progress: an important step; needs-decision: a question for that session; done: the task is over.',
        },
        report: { type: 'string', description: 'What was done, what is left or what needs deciding.' },
      },
      required: ['session_id', 'status', 'report'],
    },
    isDeferred: false,
  })
}

/** The message as its sender wrote it: Claude Code hands it on inside an envelope,
 * `Another Claude session sent a message:` then `<cross-session-message …>`. */
const ENVELOPE = /^[^<]*<cross-session-message\b[^>]*>\n?([\s\S]*?)\n?<\/cross-session-message>/

function messageBody(text: string): string {
  return ENVELOPE.exec(text)?.[1] ?? text
}

/** A task handed over by an open tab arrives as a message: the session it names is
 * remembered, for report_back to deliver to. Only a message this plugin composed
 * counts, and only a task: a model's own message, or a report, whose body is a
 * model's text too, may name any session. The plugin's name is the sender's claim,
 * good between one user's sessions and no further. */
export async function noteTaskSender(
  $: EngineInterface,
  e: { text: string; agentId?: string; origin: { kind: string; plugin?: string } },
): Promise<void> {
  if (e.agentId !== undefined || e.origin.kind !== 'peer' || e.origin.plugin !== $.plugin.name) return
  const body = messageBody(e.text)
  if (!body.trimStart().startsWith(TASK_HEADING)) return
  const id = [...body.matchAll(REPORT_BACK_TO)].pop()?.[1]
  if (id) await rememberHandedOverBy($, id)
}

/** Who sent a message, as Claude Code's envelope tells it: the pid in its socket's
 * address, `uds:…/cc-socks/<pid>.sock`. */
const SENDER_PID = /^[^<]*<cross-session-message\b[^>]*\bfrom="uds:[^"]*\/cc-socks\/(\d+)\.sock"/

/** A report from a session this one handed a task to: its sender is remembered, by
 * its pid, for the hand-over to offer it first. Only a report this plugin composed
 * counts. */
export async function noteReportSender(
  $: EngineInterface,
  e: { text: string; agentId?: string; origin: { kind: string; plugin?: string } },
): Promise<void> {
  if (e.agentId !== undefined || e.origin.kind !== 'peer' || e.origin.plugin !== $.plugin.name) return
  const body = messageBody(e.text).trimStart()
  if (!Object.values(REPORT_HEADINGS).some(heading => body.startsWith(heading))) return
  const pid = SENDER_PID.exec(e.text)?.[1]
  if (pid) await rememberLinked($, reportSender(Number(pid)))
}

export type HandOverInput = { repo_path: string; prompt: string; where?: unknown }

/** The hand_over tool: what Claude is told of where the task went, or why the call
 * is refused. */
export async function serveHandOver(
  $: EngineInterface,
  s: Session,
  o: Options,
  input: HandOverInput,
): Promise<{ result: string } | { deny: string }> {
  const target = await route($, await resolvePath($, input.repo_path))
  if (!target.root) return { result: `${input.repo_path} is not inside a git repository.` }
  const where = HAND_OVER_WHERE.find(w => w === input.where)
  // What the user asks for wins over a "Keep working here" they gave before.
  if (where) await forgetKeptHere($, target.root).catch(() => undefined)
  const root = target.root
  const handed = where
    ? await handOver($, s, o, { ...target, root }, input.prompt, where)
    : await handOverOnce($, s, o, root, input.prompt, async () => ({ ...target, root }))
  if (where && !staysHere(handed)) await noteLeft($, s, root, handed)
  const { went, codex, unreachable, refused } = handed
  if (refused !== undefined) return { deny: refused }
  const failed = unreachableNote(unreachable)
  if (!went) return { result: `The user wants this done here, in this session. Go ahead with it.${failed}` }
  if (codex) return { result: codexNote(went, codex, unreachable) }
  return { result: `Handed over to ${went}.${failed} Do not do that work here: that session reports back here as it goes.` }
}

/** What Claude is told of a task Codex got. A new tab is only asked for: Ghostty can
 * open one even when the process inside exits during startup. */
function codexNote(destination: string, codex: 'requested' | 'started', unreachable: readonly string[]): string {
  if (codex === 'started') {
    return (
      `Codex started the task in ${destination}.${unreachableNote(unreachable)} No reports will arrive here: ` +
      'tell the user to follow it in that tab. Do not do that work here.'
    )
  }
  return (
    `Requested ${destination}.${unreachableNote(unreachable)} Delivery is unconfirmed. ` +
    'Ask the user to verify that Codex started the task in that tab. No reports will arrive here. ' +
    'Do not retry or do the work here without asking the user.'
  )
}

export type ReportInput = { session_id: string; status?: unknown; report: string }

/** The report_back tool: delivers a report to the session that handed the task over,
 * and to no other. */
export async function serveReportBack($: EngineInterface, s: Session, input: ReportInput): Promise<string> {
  const status = REPORT_STATUSES.find(st => st === input.status) ?? 'progress'
  if (!(await handedOverBy($, input.session_id))) {
    return (
      `No session handed a task over to this one under the id "${input.session_id}": the report was not sent. ` +
      'Report only to the session_id the task handed over gives.'
    )
  }
  const here = await currentRoot($, s)
  const to = here ? ` to the Claude session on ${here}` : ''
  const sent = await sendTo($, input.session_id, `${REPORT_HEADINGS[status]}${to}:\n\n${input.report}`)
  if (!sent.isDelivered) return `The report was not delivered: ${sent.reason}`
  await rememberHandedOverBy($, input.session_id).catch(() => undefined)
  return 'Report sent.'
}

export type GuardedCall = { tool: string; agentId?: string } & Record<string, unknown>

/** The places a guarded call works in: the paths a write touches, or the directory
 * run_in_terminal runs its command in, and those a command may change. */
function workedIn(e: GuardedCall): Places {
  if (e.tool !== RUN_TOOL) return toolPlaces(e)
  return { writes: typeof e.directory === 'string' && e.directory ? [e.directory] : [], judged: [] }
}

const TEMPORARY = /^(?:\/var)?\/tmp(?:\/|$)|^\/dev\//

/** The repositories other than `here` that `judged` lie in, but those of `known`, each
 * with a path in it. */
async function judgedRoots(
  $: EngineInterface,
  s: Session,
  judged: readonly string[],
  here: string | null,
  known: ReadonlySet<string>,
): Promise<[string, string][]> {
  const paths = await Promise.all(judged.map(raw => resolvePath($, raw)))
  const isIn = (path: string, root: string) => path === root || path.startsWith(`${root}/`)
  const met = [...(here ? [here] : []), ...known]
  const others = paths.filter(path => !TEMPORARY.test(path) && !met.some(root => isIn(path, root)))
  if (!others.length) return []
  return [...(await rootsOf($, s, others))].filter(([root]) => !met.includes(root))
}

/** The cross-repository guard on a tool call that works in another repository, or runs
 * a command there that the model says changes it: why it is denied once the user handed that work over, answered in their own words or
 * chose a tab that failed to open; undefined to let it through. Each repository is
 * asked about once, the first handed over ending the call. */
export async function handedOverDenial(
  $: EngineInterface,
  s: Session,
  o: Options,
  e: GuardedCall,
): Promise<string | undefined> {
  if (e.agentId !== undefined || !(await asksHandOver($, o))) return undefined
  const { writes, judged } = workedIn(e)
  if (!writes.length && !judged.length) return undefined
  const here = await currentRoot($, s)
  const namesDirectories = e.tool === 'Bash' || e.tool === RUN_TOOL
  const asked = new Set<string>()
  for (const raw of writes) {
    const path = await resolvePath($, raw)
    if (here && (path === here || path.startsWith(`${here}/`))) continue
    const dir = namesDirectories ? path : dirname(path)
    const found = await routeOf($, s, dir)
    // A clone in a scratchpad is read or tried out, not a project to hand over.
    if (!found.root || found.root === here || found.temporary || asked.has(found.root)) continue

    const root = found.root
    asked.add(root)
    const handed = await handOverOnce($, s, o, root, taskFor(s, root), async () => ({
      ...(found.fresh ?? (await route($, dir))),
      root,
    }))
    const denied = leftNote(root, handed)
    if (denied !== undefined) return denied
  }
  if (!judged.length || typeof e.command !== 'string' || s.interactive === false) return undefined
  for (const [root, path] of await judgedRoots($, s, judged, here, asked)) {
    if (await keepsHere($, root).catch(() => false)) continue
    const said = await changedBy($, s, root, e.command)
    if (said === undefined) continue
    const target = async () => ({ ...(await route($, path)), root })
    const denied = leftNote(root, await handOverOnce($, s, o, root, taskFor(s, root), target, said))
    if (denied !== undefined) return denied
  }
  return undefined
}

const taskFor = (s: Session, root: string) => s.lastPrompt ?? `Continue this in ${root}.`

/** What Claude is told of a call denied as the work on `root` left this session;
 * undefined when it stays. */
function leftNote(root: string, { went, codex, unreachable, refused }: HandedOver): string | undefined {
  if (refused !== undefined) return refused
  if (went && codex) return codexNote(went, codex, unreachable)
  if (!went) return undefined
  return (
    `cc-tty: the user handed the work on ${root} over to ${went}, with their last prompt.${unreachableNote(unreachable)} ` +
    `Do not change ${root} from this session; finish only what belongs here and tell the user where the rest went. ` +
    'That session reports back here as it goes.'
  )
}
