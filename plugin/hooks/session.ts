/* What one session's mod keeps between its hooks. */

import type { Timer } from 'claude-code'
import type { Choice } from './ask'
import type { Announced, Walked } from './band-model'
import type { Routed } from './cli'
import type { HandedOver } from './hand-over'
import type { Attention, Signal } from './signal'

/** What one session's mod keeps between its hooks: created by `register`, passed
 * along next to `$`, never at module level. */
export type Session = {
  /** The user's last prompt, the task a hand-over started by the guard carries. */
  lastPrompt: string | undefined
  /** How many times the user wrote so far, commands included, a text counted as it is
   * submitted and again as it joins the conversation. */
  prompts: number
  /** `prompts` when the conversation was last read as keeping the work on every
   * repository here: it holds while the two are equal. */
  stayAt: number | undefined
  /** The repositories whose work the user sent to a tab, with `prompts` then: asked
   * about without reading the conversation while the two are equal. */
  handedOver: Map<string, number>
  /** Whether someone is there to answer a question, once the session's start told. */
  interactive: boolean | undefined
  /** Commands the user chose to run here: not offered a pane again. */
  runHere: Set<string>
  /** The session's repository, found once; a failure is tried again on the next call. */
  root: Promise<string | null> | undefined
  /** Questions on their way, by repository: tool calls made together ask once. */
  asking: Map<string, Promise<HandedOver>>
  routed: Map<string, Routed>
  lastAttention: Attention | undefined
  /** The turns the session has started (each `busy`), and the main loop's last
   * answer, with the turn it ended. */
  turns: number
  lastAnswer: { turn: number; text: string } | undefined
  /** The reading of the last answer, once the session has stayed idle long enough. */
  reading: Timer | undefined
  /** The state to record next, once the `signal` process running ends. */
  unsignalled: Signal | undefined
  signalling: boolean
  /** Turns the spinner while a switch is announced. */
  spinning: Timer | undefined
  waitingDir: string | undefined
  keystrokeNotedAt: number
  /** The watcher's files as last read, by name, with the size and time they had. */
  watched: Map<string, { mtimeMs: number; size: number; value: unknown }>
  /** The trail band this session showed when the user typed here: put away for good. */
  dismissedTrail: number | undefined
  /** The band's list and the switch announced as last followed, as the `ui.key` hook
   * reads them: a key cannot wait on state. */
  shownTrail: Walked | null
  shownAnnounced: Announced | null
  /** When the band went away by itself: a walking key typed as it did is dropped. */
  bandGoneAt: number
  /** A key's hooks must answer within 50 ms, or the key goes on into the prompt box:
   * held down, a walking key repeats faster than awaiting anything allows. What the
   * decision needs is kept here instead: when the band was last followed, whether the
   * prompt box is empty (each edit, each poll), whether a walk is under way. */
  polledAt: number
  draftEmpty: boolean
  /** The edits and submits of the prompt box so far. */
  edits: number
  walking: boolean
  /** The session the walking keys picked, not gone to yet: held down, they move the
   * band's pick in place (the tab switch would stop the key's repeat), and the switch
   * happens once they rest for SETTLE_MS, longer than a key takes to start repeating. */
  picked: string | null
  /** Whether the pick is the question 0 went to: answered, the watcher brings the
   * user back. */
  pickedToAnswer: boolean
  settling: Timer | undefined
  /** When this session's mod started, and whether it asked for its reload: a reload
   * asked for after (`cc-tty waiting reload`) reloads it. */
  startedAt: number
  reloading: boolean
  /** The names `/rename` was run with by this mod, whose answer it hides. */
  autoRenames: Set<string>
  /** What the session's start told, heard in either order: whether a person is at
   * the prompt (`session.start`), why it started (`classic.SessionStart`). */
  startedInteractive: boolean | undefined
  startSource: string | undefined
  namingDecided: boolean
  /** `$.ui.ask` takes labels only: its AskUserQuestion call gets their descriptions
   * here. */
  described: Map<string, Choice[]>
  /** The lines run_in_terminal's check calls let through, until it reads them back. */
  checkedForTerminal: Set<string>
}

export function newSession(): Session {
  return {
    lastPrompt: undefined,
    prompts: 0,
    stayAt: undefined,
    handedOver: new Map(),
    interactive: undefined,
    runHere: new Set(),
    root: undefined,
    asking: new Map(),
    routed: new Map(),
    lastAttention: undefined,
    turns: 0,
    lastAnswer: undefined,
    reading: undefined,
    unsignalled: undefined,
    signalling: false,
    spinning: undefined,
    waitingDir: undefined,
    keystrokeNotedAt: 0,
    watched: new Map(),
    dismissedTrail: undefined,
    shownTrail: null,
    shownAnnounced: null,
    bandGoneAt: -Infinity,
    polledAt: 0,
    draftEmpty: true,
    edits: 0,
    walking: false,
    picked: null,
    pickedToAnswer: false,
    settling: undefined,
    startedAt: Infinity,
    reloading: false,
    autoRenames: new Set(),
    startedInteractive: undefined,
    startSource: undefined,
    namingDecided: false,
    described: new Map(),
    checkedForTerminal: new Set(),
  }
}
