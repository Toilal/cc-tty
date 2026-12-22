/* cc-tty's CLI, which does the machine's work for the mod, and what the mod asks
 * of it about repositories and paths. */

import type { EngineInterface } from 'claude-code'
import { joinPath } from './paths'
import type { Session } from './session'

export type TabSession = {
  session_id: string
  agent?: string
  pid: number
  cwd: string
  name: string | null
  account: string | null
  terminal_id: string | null
  /** Seconds since the epoch. */
  started_at: number
  /** The session a tab cc-tty opened for a task was handed it by. */
  handed_over_by: string | null
}

/** `temporary`: the repository lies in a temporary directory (a scratchpad).
 * `directory`: where a new session on it starts, its root but for a bare repository,
 * whose root holds no file to work on. */
export type Route = { root: string | null; sessions: TabSession[]; codex_open?: boolean; temporary: boolean; directory?: string | null }

/** How long a cc-tty command may take: a hook waits on it, and the tool call
 * the guard holds with it. Those that drive Ghostty or Codex's daemon get above the CLI's own worst
 * case (a split waits up to 10 s for its pane and reads the accessibility tree, 15 s
 * at most, twice; `osascript` gets 30 s on macOS); those that read files and
 * processes, far less. */
const DRIVING_TERMINAL_MS = 60_000
const READING_MS = 10_000
const DRIVING_COMMANDS = new Set(['open-tab', 'split', 'focus', 'start-turn'])
const DRIVING_WAITING_MOVES = new Set(['to', 'back', 'forward'])

function cliTimeout(args: readonly string[]): number {
  const [command = '', sub = ''] = args
  const driving = DRIVING_COMMANDS.has(command) || (command === 'waiting' && DRIVING_WAITING_MOVES.has(sub))
  return driving ? DRIVING_TERMINAL_MS : READING_MS
}

/** A cc-tty command that ran and failed, in its own words. */
export class CommandFailed extends Error {}

export async function cli($: EngineInterface, args: string[]): Promise<string> {
  const ran = await $.process.run(['python3', `${$.plugin.root}/scripts/cc-tty`, ...args], {
    timeoutMs: cliTimeout(args),
  })
  if (ran.exitCode !== 0) throw new CommandFailed(ran.stderr.trim() || `cc-tty ${args[0]} failed`)
  return ran.stdout
}

export async function route($: EngineInterface, path: string): Promise<Route> {
  return JSON.parse(await cli($, ['route', path])) as Route
}

/** The repository a directory the guard met lies in, without the sessions a
 * question asks for afresh. One in no repository is looked at again after
 * UNROUTED_MS: a clone or a `git init` since. */
export type Routed = { root: string | null; temporary: boolean; at: number }

const UNROUTED_MS = 60_000
const MAX_ROUTED = 200

function remember(s: Session, path: string, routed: Routed): void {
  s.routed.delete(path)
  const oldest = s.routed.keys().next()
  if (s.routed.size >= MAX_ROUTED && !oldest.done) s.routed.delete(oldest.value)
  s.routed.set(path, routed)
}

/** The repository `dir` lies in, from what the guard met or a `route` process;
 * `fresh`: the route, when one ran. */
export async function routeOf($: EngineInterface, s: Session, dir: string): Promise<Routed & { fresh?: Route }> {
  const now = await $.clock.now()
  const known = s.routed.get(dir)
  if (known && (known.root !== null || now - known.at < UNROUTED_MS)) return known
  const fresh = await route($, dir)
  const found = { root: fresh.root, temporary: fresh.temporary, at: now }
  remember(s, dir, found)
  return { ...found, fresh }
}

/** How many paths `roots` is given at once: a command line has a longest length. */
const ROOTS_AT_ONCE = 500

/** The repositories `paths` lie in, met or found together, each with the first
 * path in it; none for those in no repository, or in a temporary directory. */
export async function rootsOf($: EngineInterface, s: Session, paths: readonly string[]): Promise<Map<string, string>> {
  const now = await $.clock.now()
  const known = (path: string) => {
    const routed = s.routed.get(path)
    return routed && (routed.root !== null || now - routed.at < UNROUTED_MS) ? routed : undefined
  }
  const missing = [...new Set(paths)].filter(path => !known(path))
  const found: Omit<Routed, 'at'>[] = []
  for (let k = 0; k < missing.length; k += ROOTS_AT_ONCE) {
    found.push(...(JSON.parse(await cli($, ['roots', ...missing.slice(k, k + ROOTS_AT_ONCE)])) as Omit<Routed, 'at'>[]))
  }
  const fresh = new Map(missing.map((path, k) => [path, { root: null, temporary: false, ...found[k], at: now }]))
  const roots = new Map<string, string>()
  for (const path of paths) {
    const { root = null, temporary = false } = fresh.get(path) ?? known(path) ?? {}
    if (root !== null && !temporary && !roots.has(root)) roots.set(root, path)
  }
  for (const [path, routed] of fresh) remember(s, path, routed)
  return roots
}

async function findRoot($: EngineInterface): Promise<string | null> {
  const root = await $.session.root()
  return (await route($, root)).root ?? root
}

/** The session's repository, found once; a failure is tried again on the next call. */
export function currentRoot($: EngineInterface, s: Session): Promise<string | null> {
  s.root ??= findRoot($).catch((error: unknown) => {
    s.root = undefined
    throw error
  })
  return s.root
}

export async function resolvePath($: EngineInterface, raw: string): Promise<string> {
  const path =
    raw === '~' || raw.startsWith('~/') ? `${(await $.env.get('HOME')) ?? ''}${raw.slice(1)}` : raw
  return joinPath(await $.session.cwd(), path)
}

/** Whether the session draws in a Ghostty terminal, which sets both variables
 * (`procs.in_supported_terminal` in the CLI). Another terminal started from a terminal tab (an
 * editor's, a multiplexer) inherits the surface and names itself. */
export async function inSupportedTerminal($: EngineInterface): Promise<boolean> {
  const terminal = await $.env.get('TERM_PROGRAM')
  if (terminal) return terminal === 'ghostty'
  return Boolean(await $.env.get('GHOSTTY_SURFACE_ID'))
}
