/* "Keep working here": the repositories the user chose to work on from this session,
 * or every one, kept with the transcript. */

import type { EngineInterface } from 'claude-code'

const KEPT_HERE = { plugin: 'cc-tty', key: 'keptHere' } as const
const KEPT_EVERYWHERE = { plugin: 'cc-tty', key: 'keptEverywhere' } as const
const SENT_TO_TAB = { plugin: 'cc-tty', key: 'sentToTab' } as const

/** How long "Keep working here" holds for a repository this session leaves alone. */
const KEEP_HERE_MS = 60 * 60 * 1000

/** Whether the user chose to work on every repository from this session, or on `root`
 * and touched it within KEEP_HERE_MS; touching it renews that choice. */
export async function keepsHere($: EngineInterface, root: string): Promise<boolean> {
  const everywhere = (await $.state.get(KEPT_EVERYWHERE)).value
  if (everywhere && !everywhere.but.includes(root)) return true
  const { value = {} } = await $.state.get(KEPT_HERE)
  const now = await $.clock.now()
  const touched = value[root]
  if (touched === undefined || now - touched > KEEP_HERE_MS) return false
  await keepHere($, root, now)
  return true
}

export async function keepHere($: EngineInterface, root: string, now?: number): Promise<void> {
  const { value = {} } = await $.state.get(KEPT_HERE)
  const at = now ?? (await $.clock.now())
  await $.state.set(KEPT_HERE, { ...value, [root]: at }, { lasts: 'transcript' })
}

export async function forgetKeptHere($: EngineInterface, root: string): Promise<void> {
  const { value = {} } = await $.state.get(KEPT_HERE)
  if (!(root in value)) return
  const { [root]: _forgotten, ...others } = value
  await $.state.set(KEPT_HERE, others, { lasts: 'transcript' })
}

export async function keepEverywhere($: EngineInterface): Promise<void> {
  await $.state.set(KEPT_EVERYWHERE, { but: [] }, { lasts: 'transcript' })
}

/** The work on `root` went to a tab: it is no longer kept here, whatever was chosen
 * for every repository. */
export async function leaveHere($: EngineInterface, root: string): Promise<void> {
  await forgetKeptHere($, root)
  const { value } = await $.state.get(KEPT_EVERYWHERE)
  if (!value || value.but.includes(root)) return
  await $.state.set(KEPT_EVERYWHERE, { but: [...value.but, root] }, { lasts: 'transcript' })
}

/** Whether the user sent the work on `root` to a tab, and did not have it done here
 * since. */
export async function isSentToTab($: EngineInterface, root: string): Promise<boolean> {
  return ((await $.state.get(SENT_TO_TAB)).value ?? []).includes(root)
}

export async function noteSentToTab($: EngineInterface, root: string): Promise<void> {
  if (await isSentToTab($, root)) return
  const { value = [] } = await $.state.get(SENT_TO_TAB)
  await $.state.set(SENT_TO_TAB, [...value, root], { lasts: 'transcript' })
}

/** The work on `root` is done here again. */
export async function takeBack($: EngineInterface, root: string): Promise<void> {
  if (!(await isSentToTab($, root))) return
  const { value = [] } = await $.state.get(SENT_TO_TAB)
  await $.state.set(SENT_TO_TAB, value.filter(r => r !== root), { lasts: 'transcript' })
}
