/* The session's attention (working, waiting for its user, done), recorded for
 * `cc-tty ps`, `next` and the band's queue. */

import type { EngineInterface, SessionState } from 'claude-code'
import { cli } from './cli'
import type { Options, Setting } from './options'
import type { Session } from './session'

export type Attention = 'working' | 'waiting' | 'done'

/** A state to record; `unlessFocused`: its bell rings only when the user is not
 * before the session's terminal. */
export type Signal = { state: Attention; unlessFocused: boolean }

/** Whether a `notify` or `auto_switch` setting covers a session in `state`. */
const covers = (setting: Setting, state: Attention) =>
  state === 'waiting' ? setting !== 'off' : state === 'done' && setting === 'all'

/** Records whether the session works or waits for its user (`cc-tty ps`,
 * `next`, the band's queue), ringing its tab when it starts waiting as `notify`
 * says. Never awaited: the conversation goes on whatever becomes of it. One
 * `signal` process at a time, each writing the session's record: run together, the
 * last to write would win, not the latest state. A state replaced before its turn
 * is never sent. */
export function signal($: EngineInterface, s: Session, o: Options, state: Attention, unlessFocused = false): void {
  s.unsignalled = { state, unlessFocused }
  if (s.signalling) return
  s.signalling = true
  void drainSignals($, s, o)
}

async function drainSignals($: EngineInterface, s: Session, o: Options): Promise<void> {
  try {
    while (s.unsignalled !== undefined) {
      const next = s.unsignalled
      s.unsignalled = undefined
      await sendSignal($, o, next).catch(() => undefined)
    }
  } finally {
    s.signalling = false
  }
}

async function sendSignal($: EngineInterface, o: Options, { state, unlessFocused }: Signal): Promise<void> {
  const id = await $.session.id()
  const bell = covers(o.notify, state) ? ['--bell', ...(unlessFocused ? ['--unless-focused'] : [])] : []
  const focus = [
    '--notify', o.notify, '--auto-switch', o.autoSwitch, '--delay', String(o.autoSwitchDelay),
    '--order', o.order, '--hand-over', o.handOver,
  ]
  await cli($, ['signal', state, '--session', id, ...bell, ...focus])
}

/** What Claude Code's state means for the user: `idle` is a finished turn only
 * after work or a question, not a session that just started. */
export function attentionOf(state: SessionState, last: Attention | undefined): Attention | undefined {
  if (state.status === 'busy') return 'working'
  if (state.status === 'waiting') return 'waiting'
  return last === undefined ? undefined : 'done'
}
