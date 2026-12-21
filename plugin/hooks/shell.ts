/* A Bash command line split into words and operators as the shell reads it, from its
 * text alone: quotes removed, heredoc bodies and comments dropped, substitutions
 * kept apart, those inside double quotes too. Its twin is the CLI's
 * `cc_tty/shell.py`: a change to one is made to the other, its case in
 * `tests/fixtures/bash-targets.ts`. */

/** A word as the shell would pass it, its quotes removed; `dynamic` when it holds an
 * expansion (`$x`, a backtick, `$(…)`), whose value the text does not give. `subs`:
 * the command lists of its substitutions, run in subshells. */
export type Word = { text: string; dynamic: boolean; subs: Token[][] }

export type Token =
  | ({ kind: 'word' } & Word)
  | { kind: 'op'; op: string }
  | { kind: 'redirect'; op: string }

const SPECIAL_PARAMETER = /[A-Za-z_0-9?@*#$!-]/

/** Substitutions nested deeper are not read: the lexer never runs out of stack. */
const MAX_NESTING = 32

export type Lexed = { tokens: Token[]; end: number }

/** Splits `src` from `start` into words and operators, up to its end or, `inside` a
 * substitution, the `)` that closes it; `nesting` counts the substitutions around. */
export function lex(src: string, start: number, inside: boolean, nesting = 0): Lexed {
  const tokens: Token[] = []
  let i = start
  let text = ''
  let inWord = false
  let quoted = false
  let dynamic = false
  let subs: Token[][] = []
  let depth = 0
  let heredocNext: boolean | null = null
  const heredocs: { delimiter: string; stripTabs: boolean }[] = []

  const flush = () => {
    if (!inWord) return
    if (heredocNext !== null) {
      heredocs.push({ delimiter: text, stripTabs: heredocNext })
      heredocNext = null
    }
    tokens.push({ kind: 'word', text, dynamic, subs })
    text = ''
    inWord = quoted = dynamic = false
    subs = []
  }
  const op = (value: string, length: number) => {
    flush()
    tokens.push({ kind: 'op', op: value })
    i += length
  }
  /** Past the parenthesis or brace closing the one at `i`. */
  const skipBalanced = (open: string, close: string) => {
    let level = 0
    for (; i < src.length; i++) {
      if (src[i] === open) level++
      else if (src[i] === close && --level === 0) break
    }
    i++
  }
  /** A `$(…)`, `<(…)` or `>(…)` from `i`. */
  const substitution = () => {
    inWord = dynamic = true
    i++
    if (nesting >= MAX_NESTING) return skipBalanced('(', ')')
    const inner = lex(src, i + 1, true, nesting + 1)
    subs.push(inner.tokens)
    i = inner.end + 1
  }
  /** A backtick substitution from `i`, its text read once its escapes are removed;
   * `inQuotes`, a `\"` is an escape too. */
  const backticks = (inQuotes: boolean) => {
    let body = ''
    for (i++; i < src.length && src[i] !== '`'; i++) {
      const escaped = src[i] === '\\' ? (src[i + 1] ?? '') : ''
      if (escaped !== '' && (escaped === '\\' || escaped === '`' || escaped === '$' || (inQuotes && escaped === '"'))) {
        body += escaped
        i++
      } else body += src[i]
    }
    i++
    inWord = dynamic = true
    if (nesting < MAX_NESTING) subs.push(lex(body, 0, false, nesting + 1).tokens)
  }
  /** A `$` at `i`: an expansion, or the character itself. */
  const dollar = () => {
    const next = src[i + 1] ?? ''
    inWord = true
    if (next === '(' && src[i + 2] === '(') {
      dynamic = true
      i++
      skipBalanced('(', ')')
    } else if (next === '(') substitution()
    else if (next === '{') {
      dynamic = true
      i++
      skipBalanced('{', '}')
    } else {
      if (SPECIAL_PARAMETER.test(next)) dynamic = true
      text += '$'
      i++
    }
  }
  const skipHeredocs = () => {
    for (const { delimiter, stripTabs } of heredocs.splice(0)) {
      while (i < src.length) {
        const eol = src.indexOf('\n', i)
        const lineEnd = eol < 0 ? src.length : eol
        const line = src.slice(i, lineEnd)
        i = lineEnd + 1
        if ((stripTabs ? line.replace(/^\t+/, '') : line) === delimiter) break
      }
    }
  }

  while (i < src.length) {
    const c = src[i] ?? ''
    const next = src[i + 1] ?? ''
    if (c === '\\') {
      if (next === '\n') i += 2
      else {
        if (next) text += next
        inWord = true
        i += 2
      }
    } else if (c === "'") {
      const close = src.indexOf("'", i + 1)
      const end = close < 0 ? src.length : close
      text += src.slice(i + 1, end)
      inWord = quoted = true
      i = end + 1
    } else if (c === '"') {
      inWord = quoted = true
      i++
      while (i < src.length && src[i] !== '"') {
        const d = src[i] ?? ''
        if (d === '\\' && '"\\$`\n'.includes(src[i + 1] ?? 'x')) {
          text += src[i + 1]
          i += 2
        } else if (d === '`') backticks(true)
        else if (d === '$') dollar()
        else {
          text += d
          i++
        }
      }
      i++
    } else if (c === '`') {
      backticks(false)
    } else if (c === '$') {
      if (next === "'") {
        inWord = true
        i++
      } else dollar()
    } else if ((c === '<' || c === '>') && next === '(') {
      substitution()
    } else if (c === '#' && !inWord) {
      while (i < src.length && src[i] !== '\n') i++
    } else if (c === ' ' || c === '\t' || c === '\r') {
      flush()
      i++
    } else if (c === '\n') {
      op('\n', 1)
      skipHeredocs()
    } else if (c === ';') {
      op(';', next === ';' ? 2 : 1)
    } else if (c === '&') {
      if (next === '&') op('&&', 2)
      else if (next === '>') {
        flush()
        const value = src[i + 2] === '>' ? '&>>' : '&>'
        tokens.push({ kind: 'redirect', op: value })
        i += value.length
      } else op('&', 1)
    } else if (c === '|') {
      op(next === '|' ? '||' : '|', next === '|' || next === '&' ? 2 : 1)
    } else if (c === '(') {
      depth++
      op('(', 1)
    } else if (c === ')') {
      if (inside && depth === 0) {
        flush()
        return { tokens, end: i }
      }
      depth--
      op(')', 1)
    } else if (c === '<' || c === '>') {
      // `2>file`: the digits name a descriptor, not a word.
      if (inWord && !quoted && !dynamic && /^\d+$/.test(text)) {
        text = ''
        inWord = false
      }
      flush()
      const value =
        ['<<<', '<<-', '>>', '>|', '>&', '<<', '<&', '<>'].find(o => src.startsWith(o, i)) ?? c
      if (value === '<<' || value === '<<-') heredocNext = value === '<<-'
      tokens.push({ kind: 'redirect', op: value === '<<-' ? '<<' : value })
      i += value.length
    } else {
      text += c
      inWord = true
      i++
    }
  }
  flush()
  return { tokens, end: src.length }
}
