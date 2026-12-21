import { atom, read, update } from 'claude-code'
import type { Register, RenderElement } from 'claude-code'
import { cancelReading, noteAnswer, scheduleReading } from './answers'
import { withDescriptions } from './ask'
import { drawAbove, drawHint } from './band'
import { bandModel } from './band-model'
import type { Announced, Walked } from './band-model'
import { inSupportedTerminal } from './cli'
import { noteUserText } from './context'
import {
  asksHandOver,
  handedOverDenial,
  noteReportSender,
  noteTaskSender,
  registerHandOverTool,
  registerReportTool,
  rememberHandedOverBy,
  REPORT_TOOL,
  serveHandOver,
  serveReportBack,
  TOOL,
} from './hand-over'
import type { GuardedCall, HandOverInput, ReportInput } from './hand-over'
import { WALK_DIGITS, walkStep } from './keys'
import { noteStart } from './naming'
import { BANDS, DEFAULT_AUTO_SWITCH_DELAY, DEFAULT_CLASSIFY_ANSWERS_DELAY, HAND_OVER_MODES, KEYBOARDS, ORDERS, RUN_TARGETS, SETTINGS } from './options'
import type { Options } from './options'
import {
  bashInTerminal,
  CHECK_DESCRIPTION,
  checkedForTerminal,
  checkedVerdict,
  isTerminalCheck,
  registerRunTool,
  RUN_TOOL,
  runVerdict,
  serveRunInTerminal,
} from './run'
import type { RunInput } from './run'
import { newSession } from './session'
import { attentionOf, signal } from './signal'
import { bandTakes, cancelAnnounced, noteKeystroke, startWatching, tellWatcher, walk } from './watcher'

// Named here as in watcher.ts: the engine's scan wants the state a file reads named
// in that file.
const ANNOUNCED = atom({ plugin: 'cc-tty', key: 'announced' } as const, null as Announced | null)
const TRAIL = atom({ plugin: 'cc-tty', key: 'trail' } as const, null as Walked | null)

/** Whether a Bash permission check is for the call run_in_terminal makes of its
 * command: a call, not a query of what Claude Code would decide. */
const isCheckCall = (name: string, e: { tool_use_id?: string; input: unknown }, origin: { plugin: string }) =>
  e.tool_use_id !== undefined &&
  isTerminalCheck(name, origin, (e.input as { description?: unknown } | undefined)?.description)

const entries = (value: unknown): string[] =>
  (Array.isArray(value) ? value : [value]).filter((v): v is string => typeof v === 'string' && v.trim() !== '')

/** The options as the plugin's configuration gives them, a value out of place taken
 * for its default. */
function optionsOf(options: unknown): Options {
  const settings = (options ?? {}) as Record<string, unknown>
  const delay = Number(settings.auto_switch_delay)
  const readDelay = Number(settings.classify_answers_delay)
  const band = BANDS.find(b => b === settings.band) ?? 'hint'
  return {
    runTarget: RUN_TARGETS.find(t => t === settings.run_commands) ?? 'ask',
    runRules: { also: entries(settings.run_commands_also), never: entries(settings.run_commands_never) },
    handOver: HAND_OVER_MODES.find(m => m === settings.hand_over) ?? 'ask',
    parentInName: settings.parent_in_name === true,
    autoName: settings.auto_name !== false,
    notify: SETTINGS.find(n => n === settings.notify) ?? 'all',
    autoSwitch: SETTINGS.find(n => n === settings.auto_switch) ?? 'off',
    autoSwitchDelay: Number.isFinite(delay) && delay >= 1 ? delay : DEFAULT_AUTO_SWITCH_DELAY,
    order: ORDERS.find(o => o === settings.order) ?? 'tabs',
    bandAlways: band !== 'switches',
    bandInHint: band === 'hint',
    keyboard: KEYBOARDS.find(k => k === settings.keyboard) ?? 'ctrl-arrow',
    classifyAnswers: settings.classify_answers !== false,
    classifyAnswersDelay: Number.isFinite(readDelay) && readDelay >= 0 ? readDelay : DEFAULT_CLASSIFY_ANSWERS_DELAY,
  }
}

export const register: Register = (on, options) => {
  const o = optionsOf(options)
  const s = newSession()

  on('session.state', ($, e, next) => {
    if (e.status === 'busy') s.turns++
    const now = attentionOf(e, s.lastAttention)
    if (now !== undefined && now !== s.lastAttention) {
      s.lastAttention = now
      signal($, s, o, now)
      if (now === 'done') scheduleReading($, s, o)
      else cancelReading(s)
    }
    return next(e)
  }).catch(($, e, next) => next(e))

  on('turn.complete', ($, e, next) => {
    if (e.agentId === undefined && e.reason === 'answer') noteAnswer(s, e.answer)
    return next(e)
  }).catch(($, e, next) => next(e))

  on('session.start', async ($, e, next) => {
    s.interactive = e.isInteractive
    if (o.autoName) noteStart($, s, { interactive: e.isInteractive })
    if (await asksHandOver($, o).catch(() => true)) await registerHandOverTool($)
    await registerReportTool($)
    const handedBy = await $.env.get('CC_TTY_HANDED_OVER_BY').catch(() => undefined)
    if (handedBy) await rememberHandedOverBy($, handedBy).catch(() => undefined)
    const inTerminal = await inSupportedTerminal($).catch(() => false)
    if (o.runTarget !== 'here' && inTerminal) await registerRunTool($)
    if (e.isInteractive && inTerminal) {
      if (o.autoSwitch !== 'off' || o.bandAlways) await startWatching($, s, o)
      else void tellWatcher($, o).catch(() => undefined)
    }
    return next(e)
  })

  on('classic.SessionStart', ($, e, next) => {
    if (o.autoName) noteStart($, s, { source: e.source })
    return next(e)
  }).catch(($, e, next) => next(e))

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    // Claude Code's survey answers digits too: the band yields to it.
    if (e.props.hasSurvey || (o.bandInHint && e.surface === 'terminal')) return next(e)
    const m = bandModel(await read($, TRAIL), await read($, ANNOUNCED), o.keyboard, s.picked)
    return m === null ? next(e) : drawAbove($, s, o, e, m)
  }).catch(($, e, next) => next(e))

  // The mode labels sit at the right end of the prompt's footer: the round goes there,
  // before them, taking no row of its own.
  on('ui.render', { component: 'SessionMode' }, async ($, e, next) => {
    if (!o.bandInHint || e.surface !== 'terminal') return next(e)
    const m = bandModel(await read($, TRAIL), await read($, ANNOUNCED), o.keyboard, s.picked)
    if (m === null) return next(e)
    return drawHint($, e, m, e.props.modes.length > 0 ? await next(e) : null)
  }).catch(($, e, next) => next(e))

  on('ui.key', ($, e, next) => {
    const trail = s.shownTrail
    const step = e.component === 'Prompt' && bandTakes(s, o.keyboard) ? walkStep(o.keyboard, e) : undefined
    if (step !== undefined) {
      void noteKeystroke($, s, o).catch(() => undefined)
      walk($, s, o, step)
      return {}
    }
    const passed = next(e)
    void noteKeystroke($, s, o).catch(() => undefined)
    if (trail && !o.bandAlways) {
      s.dismissedTrail = trail.movedAt
      s.shownTrail = null
      void update($, TRAIL, () => null).catch(() => undefined)
    }
    return passed
  }).catch(($, e, next) => next(e))

  on('prompt.edit', async ($, e, next) => {
    // A walking digit that slipped past `ui.key` still never lands in the empty box.
    if (e.key && !e.key.ctrl && !e.key.meta && o.keyboard === 'pad' && WALK_DIGITS[e.key.key] && !e.text && bandTakes(s, o.keyboard)) {
      return { text: e.text, cursor: e.cursor }
    }
    if ((await read($, ANNOUNCED)) !== null) void cancelAnnounced($, 'prompt edited').catch(() => undefined)
    const edited = await next(e)
    s.edits++
    s.draftEmpty = !edited.text
    return edited
  }).catch(($, e, next) => next(e))

  // The automatic `/rename` is no business of the conversation: its answer is not
  // drawn (its echo line is the engine's, which no hook reaches; a `/rename` the
  // person types keeps its answer).
  on('ui.render', { component: 'CommandOutput' }, ($, e, next) => {
    if (e.props.command !== 'rename' || !s.autoRenames.has(e.props.args)) return next(e)
    const { Box } = $.ui.resolve(e)
    return h(Box, {}) as RenderElement
  })

  on('prompt.submit', ($, e, next) => {
    if (!e.command && !e.isMeta) s.lastPrompt = e.text
    noteUserText(s, e.origin, e.isMeta)
    s.edits++
    s.draftEmpty = true
    return next(e)
   }).catch(($, e, next) => next(e))

  // A prompt typed over a running turn joins the conversation later than it is submitted.
  on('session.append', { door: ['prompt', 'command', 'delivery', 'attachment'] }, ($, e, next) => {
    if (e.agentId === undefined) noteUserText(s, e.origin, e.message.isMeta)
    return next(e)
  }).catch(($, e, next) => next(e))

  // A task handed over by an open tab arrives as a message: the session it names is
  // remembered, for report_back to deliver to; a report's sender, for the hand-over
  // to offer first.
  on('session.receive', async ($, e, next) => {
    await noteTaskSender($, e)
    await noteReportSender($, e)
    return next(e)
  }).catch(($, e, next) => next(e))

  on('tool.call', { tool: 'AskUserQuestion' }, ($, e, next) => next(withDescriptions(s, e))).catch(
    ($, e, next) => next(e),
  )

  on('tool.call', { tool: TOOL }, ($, e) => serveHandOver($, s, o, e as unknown as HandOverInput)).catch(($, e, next) =>
    next.called ? next(e) : { deny: 'cc-tty: the hand-over failed; ask the user how to proceed.' },
  )

  on('tool.call', { tool: REPORT_TOOL }, async ($, e) => ({
    result: await serveReportBack($, s, e as unknown as ReportInput),
  })).catch(($, e, next) =>
    next.called ? next(e) : { result: 'cc-tty: the report could not be sent; tell the user.' },
  )

  on('tool.check', { tool: RUN_TOOL }, async ($, e, next) => runVerdict($, await next(e), e.input)).catch(() => ({
    decision: 'ask' as const,
    reason: 'cc-tty could not ask Claude Code about this command: run it in a terminal pane or tab?',
  }))

  // Served once allowed: the command meets Claude Code's permissions first.
  on('tool.run', { tool: RUN_TOOL }, ($, e) => serveRunInTerminal($, s, o, e as unknown as RunInput)).catch(
    ($, e, next) =>
      next.called
        ? next(e)
        : {
            deny:
              `cc-tty: could not open a pane or tab (${next.error.message ?? next.error.kind}); ` +
              'ask the user how to proceed.',
          },
  )

  // The Bash call run_in_terminal makes of its command: a question raised on it is
  // settled here, since the engine opens no dialog for a plugin's own call.
  on('tool.check', { tool: 'Bash' }, async ($, e, next) => {
    const beneath = await next(e)
    return isCheckCall($.plugin.name, e, next.origin) ? checkedVerdict($, s, e.input, beneath) : beneath
  }).catch(($, e, next) =>
    isCheckCall($.plugin.name, e, next.origin)
      ? { decision: 'deny' as const, reason: 'cc-tty could not settle a question raised on this command.' }
      : next(e),
  )

  // Once Bash's own permission check let the command run: a pane runs it as allowed.
  // The call run_in_terminal makes ends here, nothing run.
  on('tool.run', { tool: 'Bash' }, async ($, e, next) => {
    const call = e as unknown as { command?: unknown; description?: unknown; run_in_background?: unknown }
    if (isTerminalCheck($.plugin.name, next.origin, call.description)) return { result: checkedForTerminal(s, call.command) }
    // Claude already keeps a background command out of the way, and reads its output.
    if (e.agentId !== undefined || call.run_in_background === true) return next(e)
    const deny = await bashInTerminal($, s, o, call.command)
    return deny === undefined ? next(e) : { deny }
  }).catch(($, e, next) =>
    // Whatever failed, the call run_in_terminal makes of its command must not run it here.
    (e as unknown as { description?: unknown }).description === CHECK_DESCRIPTION ||
    next.origin?.plugin === $.plugin.name
      ? { deny: 'cc-tty could not check this command for a terminal pane or tab.' }
      : next(e),
  )

  on('tool.call', { tool: ['Edit', 'Write', 'NotebookEdit', 'Bash', RUN_TOOL] }, async ($, e, next) => {
    const deny = await handedOverDenial($, s, o, e as unknown as GuardedCall)
    return deny === undefined ? next(e) : { deny }
  }).catch(($, e, next) => next(e))
}
