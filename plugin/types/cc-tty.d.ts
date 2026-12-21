declare module 'claude-code' {
  interface PluginState {
    'cc-tty': {
      /** Repositories the user chose to work on from a session, with when it last
       * touched each (ms since the epoch). */
      keptHere: Record<string, number>
      /** Set once the user chose to work on every repository from the session: all but
       * those whose work they sent to a tab since. */
      keptEverywhere: { but: string[] }
      /** The repositories whose work the user sent to a tab, until they have it done
       * here again. */
      sentToTab: string[]
      /** The sessions that handed this one a task, with when (ms since the epoch):
       * the only ones its reports go to. */
      handedOverBy: Record<string, number>
      /** The sessions this one exchanged tasks or reports with, with when it last did
       * (ms since the epoch): a session id, or `pid:N` for a report's sender. The
       * hand-over offers them first; reports never go by it. */
      linkedSessions: Record<string, number>
      /** The switch the watcher announced away from this session, for its band:
       * where to, why (`waiting`, `done`, `home`, `return`), the seconds left and
       * the spinner's frame. */
      announced: { toName: string; kind: string; seconds: number; frame: number } | null
      /** The band's list as this session shows it: every session in Ghostty (ids,
       * names), its state (`waiting`, `done`, `working`, or empty), the place shown
       * (this session's, or the one the walking keys picked), when the user last
       * walked it, and whether walking it paused the switches. */
      trail: { sessions: string[]; names: string[]; states: string[]; since?: number[]; index: number; movedAt: number; byHand: boolean } | null
    }
  }
}
