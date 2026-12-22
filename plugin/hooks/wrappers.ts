/* The command a simple command runs, past what stands before it: assignments, shell
 * keywords, and the programs running the command after them (`env`, `sudo`,
 * `timeout 60`, `uv run`…). One table for every analysis of a Bash command line in
 * the mod; its twin is the CLI's `cc_tty/wrappers.py`: a change to one is made to
 * the other. */

import { basename } from './paths'
import type { Word } from './shell'

type Wrapper = {
  /** Options taking a value. */
  valued?: readonly string[]
  /** Options whose value, when they have one, is the rest of the word: `xargs -iX`. */
  attached?: readonly string[]
  /** Among the valued ones, those naming the directory the command runs in. */
  chdir?: readonly string[]
  /** Words before the command that are no options: `timeout`'s duration. */
  operands?: number
  /** Subcommands the command comes after (`uv run`): without one, the program is
   * the command itself (`uv sync`). */
  subcommands?: readonly string[]
  /** Options under which nothing runs: `command -v`. */
  inert?: readonly string[]
  /** Ends the command by itself. */
  bounded?: true
}

const UV_VALUED = ['-w', '--with', '--with-editable', '--with-requirements', '-p', '--python', '--index', '--default-index', '-i', '--index-url', '--extra-index-url', '-f', '--find-links', '-C', '--config-setting', '--config-file', '--cache-dir']

const WRAPPERS = new Map<string, Wrapper>([
  ['env', { valued: ['-u', '--unset', '-C', '--chdir', '-S', '--split-string'], chdir: ['-C', '--chdir'] }],
  ['sudo', { valued: ['-u', '--user', '-g', '--group', '-C', '--close-from', '-D', '--chdir', '-h', '--host', '-p', '--prompt', '-r', '--role', '-t', '--type', '-T', '--command-timeout', '-U', '--other-user'], chdir: ['-D', '--chdir'] }],
  ['time', { valued: ['-f', '--format', '-o', '--output'] }],
  ['exec', { valued: ['-a'] }],
  ['nohup', {}],
  ['command', { inert: ['-v', '-V'] }],
  ['builtin', {}],
  ['timeout', { valued: ['-k', '--kill-after', '-s', '--signal'], operands: 1, bounded: true }],
  ['nice', { valued: ['-n', '--adjustment'] }],
  ['stdbuf', { valued: ['-i', '--input', '-o', '--output', '-e', '--error'] }],
  ['xargs', { valued: ['-I', '-n', '--max-args', '-P', '--max-procs', '-L', '-d', '--delimiter', '-a', '--arg-file', '-E', '-s', '--max-chars'], attached: ['-e', '-i', '-l'] }],
  ['npx', { valued: ['-p', '--package', '-c', '--call'] }],
  ['bunx', { valued: ['-p', '--package'] }],
  ['uvx', { valued: ['--from', ...UV_VALUED] }],
  ['uv', { subcommands: ['run'], valued: ['--directory', '--project', '--package', '--env-file', '--extra', '--no-extra', '--group', '--only-group', '--no-group', ...UV_VALUED], chdir: ['--directory'] }],
  ['poetry', { subcommands: ['run'], valued: ['-C', '--directory', '-P', '--project'], chdir: ['-C', '--directory'] }],
  ['pnpm', { subcommands: ['exec', 'dlx'], valued: ['-C', '--dir', '-F', '--filter', '--package'], chdir: ['-C', '--dir'] }],
])

const KEYWORDS = new Set(['!', '{', 'then', 'do', 'else', 'elif', 'if', 'while', 'until'])
const ASSIGNMENT = /^[A-Za-z_][A-Za-z0-9_]*=/

/** The options of a word starting with `-`, read as `getopt` does: a long one alone,
 * with what follows its `=`; after a single dash, a letter each, up to the first that
 * `valued` names, which takes the rest of the word as its `value`, or that `attached`
 * names. `takesNext` when the last takes the next word. */
export function optionsOf(
  word: Word,
  valued: readonly string[],
  attached: readonly string[] = [],
): { names: string[]; value?: Word; takesNext: boolean } {
  const { text } = word
  if (text.startsWith('--')) {
    const eq = text.indexOf('=')
    if (eq > 0) return { names: [text.slice(0, eq)], value: { ...word, text: text.slice(eq + 1) }, takesNext: false }
    return { names: [text], takesNext: valued.includes(text) }
  }
  const names: string[] = []
  for (let k = 1; k < text.length; k++) {
    const name = `-${text[k]}`
    names.push(name)
    if (attached.includes(name)) break
    if (!valued.includes(name)) continue
    // An expansion as the value leaves no text: `-C${dir}` reads `-C`.
    if (k === text.length - 1 && !word.dynamic) return { names, takesNext: true }
    return { names, value: { ...word, text: text.slice(k + 1).replace(/^=/, '') }, takesNext: false }
  }
  return { names, takesNext: false }
}

/** Past a wrapper's options from `k`, the directories they name added to `dirs`;
 * undefined under an option that runs nothing. */
function pastOptions(words: readonly Word[], k: number, wrapper: Wrapper, dirs: Word[]): number | undefined {
  for (; k < words.length; k++) {
    const word = words[k]
    if (word === undefined) break
    const text = word.text
    if (text === '--') return k + 1
    if (!text.startsWith('-') || text === '-') return k
    const { names, value, takesNext } = optionsOf(word, wrapper.valued ?? [], wrapper.attached)
    if (names.some(name => wrapper.inert?.includes(name))) return undefined
    const given = takesNext ? words[++k] : value
    if (given !== undefined && wrapper.chdir?.includes(names[names.length - 1] ?? '')) dirs.push(given)
  }
  return k
}

/** Where a simple command's program stands among its words, `dirs` the directories
 * its wrappers move it to, in turn, `bounded` when one of them ends it. */
export type Unwrapped = { head: number; dirs: Word[]; bounded: boolean }

/** The command the words run, past assignments, keywords and wrappers; undefined
 * when there is none or the text does not name its program. */
export function unwrap(words: readonly Word[]): Unwrapped | undefined {
  const dirs: Word[] = []
  let bounded = false
  let k = 0
  for (;;) {
    const word = words[k]
    if (word === undefined) return undefined
    if (ASSIGNMENT.test(word.text) || (KEYWORDS.has(word.text) && !word.dynamic)) {
      k++
      continue
    }
    if (word.dynamic) return undefined
    const wrapper = WRAPPERS.get(basename(word.text))
    if (wrapper === undefined) return { head: k, dirs, bounded }
    const named: Word[] = []
    let next = pastOptions(words, k + 1, wrapper, named)
    if (next !== undefined && wrapper.subcommands) {
      if (!wrapper.subcommands.includes(words[next]?.text ?? '')) return { head: k, dirs, bounded }
      next = pastOptions(words, next + 1, wrapper, named)
    }
    if (next === undefined) return undefined
    dirs.push(...named)
    if (wrapper.bounded) bounded = true
    k = next + (wrapper.operands ?? 0)
  }
}
