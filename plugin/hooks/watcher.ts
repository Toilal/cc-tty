/* The band's side of the watcher (`cc-tty waiting`): its files followed, the
 * switches it announces, the walks the user takes. */

import { atom, read, update } from 'claude-code'
import type { EngineInterface } from 'claude-code'
import { bandModel, nextQuestion, nextWorking, pickedIndex, SPINNER, takesKeys } from './band-model'
import type { Announced, Walked } from './band-model'
import { cli } from './cli'
import type { WalkStep } from './keys'
import type { Keyboard, Options } from './options'
import type { Session } from './session'

const SPINNER_MS = 100

const ANNOUNCED_POLL_MS = 500

/** How often the watcher's files are looked at when nothing moves: with other
 * sessions on the band, and alone. */
export const FOLLOW_MS = 1000

const FOLLOW_ALONE_MS = 3000

/** How often at most a keystroke is noted for the watcher. */
const KEYSTROKE_NOTE_MS = 500

/** Notes for the watcher that a key was pressed here (`<dir>/keyboard`): unlike the
 * mouse, a key always means the user is at work. */
export async function noteKeystroke($: EngineInterface, s: Session, o: Options): Promise<void> {
  if (o.autoSwitch === 'off') return
  const now = await $.clock.now()
  if (!s.waitingDir || now - s.keystrokeNotedAt < KEYSTROKE_NOTE_MS) return
  s.keystrokeNotedAt = now
  await $.fs.write(`${s.waitingDir}/keyboard`, String(now / 1000))
}

// Each file that reads or writes a state value names it itself: the engine's scan
// lists a module's state from references written in the file using them.
const ANNOUNCED = atom({ plugin: 'cc-tty', key: 'announced' } as const, null as Announced | null)
const TRAIL = atom({ plugin: 'cc-tty', key: 'trail' } as const, null as Walked | null)

type PendingFile = {
  from_session: string
  to_name: string
  kind: string
  announced_at: number
  deadline: number
}

type TrailFile = { sessions: string[]; names: string[]; index: number; moved_at: number }

type RosterFile = { session: string; name: string; state: string; since?: number; queued: boolean }[]

/** How long the trail's band stays in a session the round brought the user to. */
const TRAIL_BAND_MS = 30_000

const SETTLE_MS = 600

/** How long a walk by hand holds the switches, from its last step
 * (`waiting.files.BY_HAND_SECONDS`). */
export const BY_HAND_MS = 10 * 60_000

/** A step on the band, from a key or from a button (`atOnce`: a press does not
 * repeat): the switches again, or the pick moved. */
export function walk($: EngineInterface, s: Session, o: Options, step: WalkStep, atOnce = false): void {
  if (step === 'resume') {
    if (s.shownTrail?.byHand) void resumeAutoSwitch($).catch(() => undefined)
    return
  }
  pick($, s, o, step, atOnce)
}

/** Moves the pick back or forward, round the list, to its first or last session, to
 * the next question, or on to the next session at work, round the list: what the
 * user follows once nothing waits for them. Its tab comes to the front once the
 * keys rest, or `atOnce`. */
function pick($: EngineInterface, s: Session, o: Options, step: Exclude<WalkStep, 'resume'>, atOnce: boolean): void {
  const t = s.shownTrail
  if (t === null) return
  const n = t.names.length
  const from = pickedIndex(t, s.picked)
  const i =
    step === 'first' ? 0
    : step === 'last' ? n - 1
    : step === 'question' ? nextQuestion(t, s.picked)
    : step === 'working' ? nextWorking(t, s.picked)
    : (from + (step === 'back' ? -1 : 1) + n) % n
  if (i < 0 || i >= n || i === from) return
  s.picked = t.sessions[i] ?? null
  s.pickedToAnswer = step === 'question'
  void update($, TRAIL, () => ({ ...t, index: i })).catch(() => undefined)
  s.settling?.cancel()
  s.settling = undefined
  if (atOnce) void settle($, s, o).catch(() => undefined)
  else s.settling = $.clock.after(SETTLE_MS, () => void settle($, s, o).catch(() => undefined))
}

async function settle($: EngineInterface, s: Session, o: Options): Promise<void> {
  s.settling = undefined
  const target = s.picked
  const t = s.shownTrail
  const toAnswer = s.pickedToAnswer
  s.picked = null
  s.pickedToAnswer = false
  if (target === null || t === null || target === t.sessions[t.index] || s.walking) {
    if (t !== null) await update($, TRAIL, () => t)
    return
  }
  s.walking = true
  try {
    const pause = o.bandAlways && o.autoSwitch !== 'off'
    const answer = toAnswer ? ['--answer'] : []
    await cli($, ['waiting', 'to', target, '--from', await $.session.id(), ...(pause ? ['--pause'] : []), ...answer])
  } finally {
    s.walking = false
  }
}

/** A file of the watcher's, read again only when it changed (`files`: the
 * directory's listing); null when absent. */
async function readWatched<T>(
  $: EngineInterface,
  s: Session,
  dir: string,
  files: Map<string, { mtimeMs: number; size: number }>,
  name: string,
): Promise<T | null> {
  const entry = files.get(name)
  if (!entry) {
    s.watched.delete(name)
    return null
  }
  const known = s.watched.get(name)
  if (known && known.mtimeMs === entry.mtimeMs && known.size === entry.size) return known.value as T
  const value = JSON.parse(await $.fs.read(`${dir}/${name}`)) as T
  s.watched.set(name, { mtimeMs: entry.mtimeMs, size: entry.size, value })
  return value
}

/** Follows what the watcher writes in `dir`, for the band: the countdown of a switch
 * away from this session (`pending.json`), else the round's trail (`trail.json`)
 * followed by the rest of the queue (`sessions.json`) when this session is on it,
 * shown in each of its sessions so that walking it finds the band already drawn. A draft in the prompt box calls a switch
 * off: the user was writing. One listing of `dir` a look, its files read again only
 * once changed; returns the sessions listed and when to look again. */
export async function followWatcher(
  $: EngineInterface,
  s: Session,
  o: Options,
  dir: string,
  sessionId: string,
): Promise<{ listed: string[]; nextMs: number }> {
  const now = await $.clock.now()
  s.polledAt = now
  const files = new Map((await $.fs.list(dir)).map(f => [f.name, f]))
  let announced: Announced | null = null
  const pending = await readWatched<PendingFile>($, s, dir, files, 'pending.json')
  if (pending?.from_session === sessionId) {
    if (!s.draftEmpty) {
      await cancelAnnounced($, 'a draft in the prompt box')
      return { listed: [], nextMs: ANNOUNCED_POLL_MS }
    }
    const left = Math.max(0, pending.deadline - now / 1000)
    const frame = (await read($, ANNOUNCED))?.frame ?? 0
    announced = { toName: pending.to_name, kind: pending.kind, seconds: Math.ceil(left), frame }
  }
  let trail: Walked | null = null
  const roster = (await readWatched<RosterFile>($, s, dir, files, 'sessions.json')) ?? []
  const file = await readWatched<TrailFile>($, s, dir, files, 'trail.json')
  const walkedHere =
    file !== null &&
    file.sessions.includes(sessionId) &&
    now - file.moved_at * 1000 < TRAIL_BAND_MS &&
    s.dismissedTrail !== file.moved_at
  // Walking by hand pauses the switches for a while: the band then offers to resume
  // them while a session waits, which needs it on screen.
  const walkedAt = files.get('by-hand')?.mtimeMs
  const byHand = o.autoSwitch !== 'off' && walkedAt !== undefined && now - walkedAt < BY_HAND_MS
  const resumable = byHand && roster.some(r => r.queued && r.session !== sessionId)
  if (o.bandAlways || walkedHere || announced || resumable) {
    const mine = roster.findIndex(r => r.session === sessionId)
    const listed = mine >= 0 ? roster : [{ session: sessionId, name: '', state: '', queued: false }, ...roster]
    trail = {
      sessions: listed.map(r => r.session),
      names: listed.map(r => r.name),
      states: listed.map(r => r.state),
      since: listed.map(r => r.since ?? 0),
      queued: listed.map(r => r.queued),
      index: Math.max(mine, 0),
      movedAt: file?.moved_at ?? 0,
      byHand,
    }
  }
  if (JSON.stringify(await read($, ANNOUNCED)) !== JSON.stringify(announced)) {
    await update($, ANNOUNCED, () => announced)
  }
  if (announced && !s.spinning) {
    s.spinning = $.clock.every(SPINNER_MS, () => {
      void update($, ANNOUNCED, a => a && { ...a, frame: (a.frame + 1) % SPINNER.length }).catch(() => undefined)
    })
  } else if (!announced && s.spinning) {
    s.spinning.cancel()
    s.spinning = undefined
  }
  if (bandShown(s, o.keyboard) && bandModel(trail, announced, o.keyboard, s.picked) === null) s.bandGoneAt = now
  s.shownTrail = trail
  s.shownAnnounced = announced
  const shown = trail && { ...trail, index: pickedIndex(trail, s.picked) }
  if (JSON.stringify(await read($, TRAIL)) !== JSON.stringify(shown)) await update($, TRAIL, () => shown)
  const reload = loadedFromCheckout($.plugin.root) ? await readWatched<number>($, s, dir, files, 'reload') : null
  if (reload !== null && reload * 1000 > s.startedAt && !s.reloading) {
    s.reloading = true
    await $.command.run({ command: 'reload-plugins' })
  }
  const listed = roster.map(r => r.session)
  const moving = pending !== null || walkedHere
  return { listed, nextMs: moving ? ANNOUNCED_POLL_MS : listed.length > 1 ? FOLLOW_MS : FOLLOW_ALONE_MS }
}

const TAB_SESSION_REFRESH_MS = 10_000

async function tabSessionOf($: EngineInterface, own: string): Promise<string> {
  return (await cli($, ['waiting', 'id', own]).catch(() => own)).trim() || own
}

export async function cancelAnnounced($: EngineInterface, why: string): Promise<void> {
  await update($, ANNOUNCED, () => null)
  await cli($, ['waiting', 'cancel', why])
}

/** Whether the band is drawn, as the model both bands draw from has it. */
function bandShown(s: Session, keyboard: Keyboard): boolean {
  return bandModel(s.shownTrail, s.shownAnnounced, keyboard, s.picked) !== null
}

/** Whether a walking key belongs to the band now, from what the session last saw
 * of it: a key cannot wait on state. */
export function bandTakes(s: Session, keyboard: Keyboard): boolean {
  return takesKeys(s.shownTrail, s.shownAnnounced, keyboard, s.picked, s.draftEmpty, s.polledAt - s.bandGoneAt)
}

export async function resumeAutoSwitch($: EngineInterface): Promise<void> {
  await update($, TRAIL, t => t && { ...t, byHand: false })
  await cli($, ['waiting', 'resume'])
}

/** Starts the watcher if needed and gives it this session's options as they are
 * now: its record keeps those of its last state otherwise, until the next one. The
 * Codex sessions follow them too. */
export async function tellWatcher($: EngineInterface, o: Options): Promise<void> {
  const switches = ['--auto-switch', o.autoSwitch, '--delay', String(o.autoSwitchDelay)]
  const session = ['--session', await $.session.id(), '--notify', o.notify, ...switches, '--hand-over', o.handOver]
  await cli($, ['waiting', 'start', '--order', o.order, ...session])
}

/** Follows the watcher for the band from now on, starting it if needed: its files
 * looked at again and again, as often as `followWatcher` says. */
/** Whether the plugin runs from a checkout (a dev install), not from Claude Code's
 * plugin cache: only then does `cc-tty waiting reload` reload it. */
export function loadedFromCheckout(root: string): boolean {
  return !root.replace(/\\/g, '/').includes('/plugins/cache/')
}

/** Whether the prompt box holds a draft as the mod loads (a reload finds it as the
 * user left it): read once, the box's edits telling the rest. */
async function noteDraftAtLoad($: EngineInterface, s: Session): Promise<void> {
  const edits = s.edits
  const empty = !(await $.prompt.read()).text
  // An edit made while the box was read knows better.
  if (s.edits === edits) s.draftEmpty = empty
}

export async function startWatching($: EngineInterface, s: Session, o: Options): Promise<void> {
  s.startedAt = await $.clock.now()
  await noteDraftAtLoad($, s).catch(() => undefined)
  const dir = (await cli($, ['waiting', 'where']).catch(() => '')).trim()
  if (!dir) return
  s.waitingDir = dir
  void tellWatcher($, o).catch(() => undefined)
  const own = await $.session.id()
  // The watcher knows the session by its tab's id, which a conversation Claude
  // moves to the background no longer runs under: asked again only while the
  // band does not list the id this session goes by.
  let tabSession = own
  let tabAskedAt = -Infinity
  const follow = async (): Promise<number> => {
    const { listed, nextMs } = await followWatcher($, s, o, dir, tabSession)
    const now = await $.clock.now()
    if (listed.length > 0 && !listed.includes(tabSession) && now - tabAskedAt >= TAB_SESSION_REFRESH_MS) {
      tabAskedAt = now
      void tabSessionOf($, own).then(id => (tabSession = id))
    }
    return nextMs
  }
  const again = (): void => {
    void follow()
      .catch(() => FOLLOW_MS)
      .then(ms => {
        $.clock.after(ms, again)
      })
  }
  again()
}
