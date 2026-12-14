/* What the band of the sessions shows, worked out from the watcher's list and the
 * switch it announced: the dots, the sessions around this one, the questions waiting,
 * the sessions at work. */

import { backKeys, keyName, layout, nextKeys, pressZero, resumeKeys, WALK_KEY_GRACE_MS } from './keys'
import type { Keyboard } from './options'

/** A switch the watcher announced away from this session, as the band shows it:
 * where to, why, the whole seconds left and the spinner's frame. */
export type Announced = { toName: string; kind: string; seconds: number; frame: number }

/** The band's list, as this session shows it: every session in Ghostty, its state
 * (`waiting`, `done`, `working`, or empty when unknown), whether it is still in the
 * queue (not visited since), this session's place, when the user last walked it, and
 * whether walking it paused the switches. */
export type Walked = {
  sessions: string[]
  names: string[]
  states: string[]
  since?: number[]
  queued?: boolean[]
  index: number
  movedAt: number
  byHand: boolean
}

/** Where Back (-1) or Next (1) goes: the session before or after in the list. */
export function neighbour(t: Walked, step: -1 | 1): number | undefined {
  const n = t.names.length
  return n > 1 ? (t.index + step + n) % n : undefined
}

export const SPINNER = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'

/** The band's place shown: the session picked, else this one. */
export function pickedIndex(t: Walked, picked: string | null): number {
  const i = picked === null ? -1 : t.sessions.indexOf(picked)
  return i >= 0 ? i : t.index
}

/** A session's dot, in its state's color if any. */
export type Dot = { text: string; color?: string }

/** Past this many sessions, the round's dots give way to a count. */
const MAX_DOTS = 20

export const QUESTION_COLOR = '#FF8C00'

/** What the band offers in orange, the questions waiting, and its grey key hint. */
function offer(names: string[], keyboard: Keyboard): [string, string] | null {
  const label = questionsLabel(names)
  return label ? [label, pressZero(keyboard)] : null
}

/** A state's color in the dots: a question orange, a finished turn green, a session
 * at work red (busy). */
const STATE_COLORS: Record<string, string> = { waiting: QUESTION_COLOR, done: 'success', working: 'error' }

/** Where the user stands in the list: a dot per session in its state's color, the
 * full one theirs, a dotted one for a finished turn (nothing going on there), a heavy
 * one for a question or a session at work; a count past MAX_DOTS. */
export function position(t: Walked): Dot[] {
  if (t.names.length > MAX_DOTS) return [{ text: `${t.index + 1}/${t.names.length}` }]
  return t.names.map((_, i) => {
    const state = t.states?.[i] ?? ''
    return { text: i === t.index ? '●' : state === 'done' ? '◌' : state === 'working' || state === 'waiting' ? '⭘' : '○', color: STATE_COLORS[state] }
  })
}

/** The sessions asking a question the user has not been to see, the oldest question
 * first. */
function askingOrder(t: Walked): number[] {
  const found = (t.states ?? []).flatMap((s, j) => (s === 'waiting' && t.queued?.[j] !== false ? [j] : []))
  return found.sort((a, b) => (t.since?.[a] ?? 0) - (t.since?.[b] ?? 0) || a - b)
}

/** The questions the band offers: those of the sessions other than the one shown. */
export function askingIndexes(t: Walked): number[] {
  return askingOrder(t).filter(j => j !== t.index)
}

/** Where the question key goes from the session picked: the question after its own,
 * the oldest first and round them, the oldest from a session that asks none; -1
 * for none elsewhere. */
export function nextQuestion(t: Walked, picked: string | null): number {
  const from = pickedIndex(t, picked)
  const questions = askingOrder(t)
  const at = questions.indexOf(from)
  const next = questions[(at + 1) % questions.length]
  return next === undefined || next === from ? -1 : next
}

/** A session busy with its task: at work, or asking a question about it. */
const busy = (state: string | undefined) => state === 'working' || state === 'waiting'

/** The next busy session after the one picked, round the list; -1 for none. */
export function nextWorking(t: Walked, picked: string | null): number {
  const n = t.names.length
  const from = pickedIndex(t, picked)
  for (let k = 1; k < n; k++) {
    const i = (from + k) % n
    if (busy(t.states?.[i])) return i
  }
  return -1
}

/** `3 sessions working` and the key that goes through them: every busy session, the
 * one shown too; a single one only when at work elsewhere (a question has its own
 * key); null when there is nowhere to go. */
export function atWork(t: Walked, keyboard: Keyboard, picked: string | null): [string, string] | null {
  const states = t.states ?? []
  const n = states.filter(busy).length
  const from = pickedIndex(t, picked)
  const elsewhere = states.some((s, i) => s === 'working' && i !== from)
  if (nextWorking(t, picked) < 0 || (n < 2 && !elsewhere)) return null
  return [`${n} ${n === 1 ? 'session' : 'sessions'} working`, `(${keyName(keyboard, '1', '↓')})`]
}

const MAX_QUESTIONS_NAMED = 3

/** `? api, web, docs +2`: the questions waiting, the oldest first; '' for none. */
function questionsLabel(names: string[]): string {
  if (names.length === 0) return ''
  const more = names.length - MAX_QUESTIONS_NAMED
  return `? ${names.slice(0, MAX_QUESTIONS_NAMED).join(', ')}${more > 0 ? ` +${more}` : ''}`
}

/** Why the band counts down to a switch, for its note. */
export function reason(a: Announced): string {
  switch (a.kind) {
    case 'waiting':
      return `${a.toName} waits for your answer`
    case 'home':
      return `back to ${a.toName}, where the round started`
    case 'return':
      return `nothing done here: back to ${a.toName}`
    default:
      return `${a.toName} finished its turn`
  }
}

/** A button walking the band: the session it goes to (none: greyed out), its key,
 * its label with both, and whether the announced switch goes there. */
export type BandStep = { name?: string; keys: string; label: string; marked: boolean }

/** What both bands draw, the line above the prompt and the hint under it. */
export type BandModel = {
  /** A dot per session, or a count; `alone`: this session is the only one. */
  dots: Dot[]
  alone: boolean
  back: BandStep
  /** The session shown, '' when it has no name. */
  here: string
  forth: BandStep
  /** The announced switch's countdown, its `target` named when it goes neither back
   * nor forth. */
  countdown: { target: string | null; text: string } | null
  /** Walked by hand with a session to go to: the key that resumes the switches ('' for
   * none but the band's button); null when there is nothing to resume. */
  resume: string | null
  /** Why the switch is announced. */
  why: string | null
  /** Whether the walking keys are the keypad's, and typed with no modifier. */
  pad: boolean
  typed: boolean
  questions: [string, string] | null
  /** The sessions asking, by name, the oldest question first. */
  asking: string[]
  working: [string, string] | null
}

/** A neighbour's label: its name, `Back` or `Next` for none, nothing for one left
 * out (''). */
const backLabel = (keys: string, name: string | undefined) => `${keys} ◀${name === '' ? '' : ` ${name ?? 'Back'}`}`
const forthLabel = (keys: string, name: string | undefined) => `${name === '' ? '' : `${name ?? 'Next'} `}▶ ${keys}`

const NO_TRAIL: Walked = { sessions: [''], names: [''], states: [''], index: 0, movedAt: 0, byHand: false }

/** The band, null while this session is the only one and no switch is announced:
 * nowhere to go. An announced switch counts down at the button it goes to, Next
 * mostly, Back for a return. */
export function bandModel(
  trail: Walked | null,
  announced: Announced | null,
  keyboard: Keyboard,
  picked: string | null,
): BandModel | null {
  if (announced === null && (trail === null || trail.names.length <= 1)) return null
  const t = trail ?? NO_TRAIL
  const backIndex = neighbour(t, -1)
  const forthIndex = neighbour(t, 1)
  const previous = backIndex === undefined ? undefined : t.names[backIndex]
  const following = forthIndex === undefined ? undefined : t.names[forthIndex]
  const toForth = announced !== null && following !== undefined && announced.toName === following
  const toBack = announced !== null && !toForth && previous !== undefined && announced.toName === previous
  const { modifier, pad } = layout(keyboard)
  const asking = askingIndexes(t).map(i => t.names[i] ?? '')
  return {
    dots: position(t),
    alone: t.names.length <= 1,
    back: { name: previous, keys: backKeys(keyboard), label: backLabel(backKeys(keyboard), previous), marked: toBack },
    here: t.names[t.index] ?? '',
    forth: { name: following, keys: nextKeys(keyboard), label: forthLabel(nextKeys(keyboard), following), marked: toForth },
    countdown:
      announced === null
        ? null
        : { target: toBack || toForth ? null : announced.toName, text: `${SPINNER[announced.frame]} ${announced.seconds}s` },
    resume: t.byHand && following !== undefined ? resumeKeys(keyboard) : null,
    why: announced === null ? null : reason(announced),
    pad,
    typed: modifier === undefined,
    questions: offer(asking, keyboard),
    asking,
    working: atWork(t, keyboard, picked),
  }
}

/** Whether a walking key is the band's now: the band drawn, or gone for less than
 * WALK_KEY_GRACE_MS (a key typed as it went is dropped, not typed), and the key held
 * with its modifier or typed in the empty prompt box. */
export function takesKeys(
  trail: Walked | null,
  announced: Announced | null,
  keyboard: Keyboard,
  picked: string | null,
  draftEmpty: boolean,
  goneForMs: number,
): boolean {
  const typed = layout(keyboard).modifier === undefined
  const shown = bandModel(trail, announced, keyboard, picked) !== null
  return (draftEmpty || !typed) && (shown || goneForMs < WALK_KEY_GRACE_MS)
}

/** The fewest columns a name is cut to. */
const NAME_MIN = 4

/** A name cut to `width` columns, an ellipsis its last. */
export const cut = (name: string, width: number) => (name.length <= width ? name : `${name.slice(0, Math.max(width - 1, 0))}…`)

function named(m: BandModel, back: string | undefined, here: string, forth: string | undefined): BandModel {
  return {
    ...m,
    here,
    back: { ...m.back, label: backLabel(m.back.keys, back) },
    forth: { ...m.forth, label: forthLabel(m.forth.keys, forth) },
  }
}

/** The band with its names cut for a row of `columns`, as `width` measures it: the
 * neighbours' first, each to an ellipsis, then left out (the dots still place
 * them); the session shown keeps its name the longest. */
export function fitNames(m: BandModel, columns: number, width: (m: BandModel) => number): BandModel {
  if (width(m) <= columns) return m
  const back = m.back.name
  const forth = m.forth.name
  for (let n = Math.max(back?.length ?? 0, forth?.length ?? 0) - 1; n >= NAME_MIN; n--) {
    const fit = named(m, back && cut(back, n), m.here, forth && cut(forth, n))
    if (width(fit) <= columns) return fit
  }
  for (let n = m.here.length; n > NAME_MIN; n--) {
    const fit = named(m, back && '', cut(m.here, n), forth && '')
    if (width(fit) <= columns) return fit
  }
  return named(m, back && '', cut(m.here, NAME_MIN), forth && '')
}

/** The band with the names of the questions waiting cut for a row of `columns`,
 * then giving way to their count. */
export function fitQuestions(m: BandModel, columns: number, width: (m: BandModel) => number): BandModel {
  if (m.questions === null || width(m) <= columns) return m
  const press = m.questions[1]
  for (let n = Math.max(...m.asking.map(a => a.length)) - 1; n >= NAME_MIN; n--) {
    const fit: BandModel = { ...m, questions: [questionsLabel(m.asking.map(a => cut(a, n))), press] }
    if (width(fit) <= columns) return fit
  }
  return { ...m, questions: [`? ${m.asking.length}`, press] }
}
