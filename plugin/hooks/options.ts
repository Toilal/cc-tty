/* The plugin's options (`userConfig` in plugin.json), as the mod reads them when it
 * loads: one value for the module's life, passed along. */

import type { WatchRules } from './watched'

/** Which states a `notify` or `auto_switch` setting covers. */
export type Setting = 'all' | 'questions' | 'off'
export const SETTINGS: readonly Setting[] = ['all', 'questions', 'off']

/** Where `run_commands` sends a command to watch or answer. */
export type RunTarget = 'ask' | 'here' | 'tab' | `pane-${'right' | 'down' | 'left' | 'up'}`
export const RUN_TARGETS: readonly RunTarget[] = ['ask', 'here', 'tab', 'pane-right', 'pane-down', 'pane-left', 'pane-up']

/** Whether the cross-repository question is asked (the `hand_over` option): always,
 * in Ghostty only, or never. */
export const HAND_OVER_MODES = ['ask', 'terminal', 'here'] as const

/** Which keys walk the band (the `keyboard` option): the arrows or the keypad's
 * keys, with Ctrl, Shift or Alt, or the keypad's alone. */
export const KEYBOARDS = ['ctrl-arrow', 'shift-arrow', 'alt-arrow', 'pad', 'ctrl-pad', 'shift-pad', 'alt-pad'] as const
export type Keyboard = (typeof KEYBOARDS)[number]

/** How the band lists the sessions (`cc-tty waiting`'s `order`). */
export const ORDERS = ['tabs', 'waiting', 'oldest', 'newest'] as const
export const BANDS = ['hint', 'above', 'switches'] as const
export const DEFAULT_AUTO_SWITCH_DELAY = 3
export const DEFAULT_CLASSIFY_ANSWERS_DELAY = 0

export type Options = Readonly<{
  runTarget: RunTarget
  /** The commands `run_commands_also` and `run_commands_never` add to those offered
   * a pane or a tab, or take away. */
  runRules: WatchRules
  handOver: (typeof HAND_OVER_MODES)[number]
  /** The `parent_in_name` option: a tab opened for a hand-over named after the session
   * handing the task over too. */
  parentInName: boolean
  /** The `auto_name` option: new sessions named after their repository. */
  autoName: boolean
  notify: Setting
  autoSwitch: Setting
  autoSwitchDelay: number
  order: (typeof ORDERS)[number]
  /** The `band` option: the band in every session, all the time. */
  bandAlways: boolean
  /** `band` set to `hint`: the band as text at the end of the hint line under the
   * prompt. */
  bandInHint: boolean
  keyboard: Keyboard
  /** The `classify_answers` option: a finished turn whose answer leaves something
   * to the user waits for them as a question does, read once the session has stayed
   * idle `classifyAnswersDelay` seconds. */
  classifyAnswers: boolean
  classifyAnswersDelay: number
}>
