/* The places a Bash command line writes, and those a command it runs may change without
 * the tables here knowing, read from its text alone, for the cross-repository question: a
 * courtesy before Claude changes another repository, not a boundary. What runs
 * out of sight stays unseen: `eval`, `bash -c`, scripts, variables, a `cd` made by an
 * earlier call. Its twin is the CLI's `cc_tty/bash_targets.py`: a change to one is made
 * to the other, its case in `tests/fixtures/bash-targets.ts`. */

import { basename } from './paths'
import { lex } from './shell'
import type { Token, Word } from './shell'
import { optionsOf, unwrap } from './wrappers'

const WRITING_REDIRECTS = new Set(['>', '>>', '>|', '&>', '&>>', '<>'])

/** Where commands run: a path as written, `.` the starting directory, null once a
 * `cd` went where the text does not say. */
type Place = string | null
/** The directories `pushd` left, the last one first. */
type Stack = { readonly place: Place; readonly below: Stack } | null
type Context = { readonly cwd: Place; readonly previous: Place; readonly stack: Stack }

/** `writes`: the places a command line writes. `judged`: those a command no table knows
 * may change, for a model to tell. */
type Found = { writes: Place[]; judged: Place[] }

/** `path` from `from`, as written: absolute and home paths as they are. */
function placeOf(from: Place, path: string): Place {
  if (path.startsWith('/') || path === '~' || path.startsWith('~/')) return path
  if (from === null) return null
  if (path === '.' || path === './') return from
  return from === '.' ? path : `${from}/${path}`
}

/** The words of a command that are no options, `values` the options taking a value;
 * each with the option values met (`--prefix=x`, `--prefix x`, `-tx` or `-ft x`). */
function operands(args: readonly Word[], values: readonly string[] = []): { operands: Word[]; options: Map<string, Word> } {
  const found: Word[] = []
  const options = new Map<string, Word>()
  for (let k = 0; k < args.length; k++) {
    const arg = args[k]
    if (arg === undefined) continue
    if (arg.text === '--' && !arg.dynamic) {
      found.push(...args.slice(k + 1))
      break
    }
    if (arg.text.startsWith('-') && arg.text !== '-') {
      const { names, value, takesNext } = optionsOf(arg, values)
      const name = names[names.length - 1] ?? ''
      const given = takesNext ? args[++k] : value
      if (given !== undefined && values.includes(name)) options.set(name, given)
      continue
    }
    found.push(arg)
  }
  return { operands: found, options }
}

const GIT_WRITES = new Set([
  'commit', 'push', 'pull', 'merge', 'rebase', 'reset', 'checkout', 'switch', 'restore', 'add', 'rm', 'mv',
  'cherry-pick', 'revert', 'apply', 'am', 'clean', 'init', 'submodule',
])
const GIT_GLOBAL_VALUES = ['-C', '-c', '--git-dir', '--work-tree', '--namespace', '--exec-path', '--config-env']
const GIT_PLACES = ['-C', '--git-dir', '--work-tree']
const TAG_LISTING = /^(?:-l|--list|-v|--verify|-n\d*|--(?:no-)?contains|--(?:no-)?merged|--points-at)(?:=|$)/
const BRANCH_WRITING = /^(?:-[dDmMcCfu]|--delete|--move|--copy|--force|--set-upstream-to|--unset-upstream|--edit-description)(?:=|$)/
const BRANCH_LISTING = /^(?:-l|--list|-a|--all|-r|--remotes|-vv?|--show-current|--(?:no-)?contains|--(?:no-)?merged|--points-at|--sort|--format|--column)(?:=|$)/
const WORKTREE_WRITES = new Set(['add', 'remove', 'move', 'prune', 'repair', 'lock', 'unlock'])

function gitWrites(sub: string, rest: readonly string[]): boolean {
  const positional = rest.some(a => !a.startsWith('-'))
  switch (sub) {
    case 'stash':
      return rest[0] !== 'list' && rest[0] !== 'show'
    case 'tag':
      return !rest.some(a => TAG_LISTING.test(a)) && (positional || rest.some(a => a === '-d' || a === '--delete'))
    case 'branch':
      return rest.some(a => BRANCH_WRITING.test(a)) || (positional && !rest.some(a => BRANCH_LISTING.test(a)))
    case 'worktree':
      return WORKTREE_WRITES.has(rest[0] ?? '')
    default:
      return GIT_WRITES.has(sub)
  }
}

/** The repository a `--git-dir` belongs to: the directory holding its `.git`. */
const repositoryOf = (gitDir: string) => gitDir.replace(/(^|\/)\.git\/*$/, '') || (gitDir.startsWith('/') ? '/' : '.')

/** Where git works: its `-C` directories, each from the one before, and from there
 * the working tree and the repository that `--work-tree` and `--git-dir` name. */
function git(ctx: Context, args: readonly Word[]): Place[] {
  let dir = '.'
  let workTree = '.'
  let repository = '.'
  let k = 0
  for (; k < args.length; k++) {
    const arg = args[k]
    if (arg === undefined || !arg.text.startsWith('-')) break
    const eq = arg.text.indexOf('=')
    const name = eq > 0 ? arg.text.slice(0, eq) : arg.text
    if (!GIT_GLOBAL_VALUES.includes(name)) continue
    const value = eq > 0 ? { ...arg, text: arg.text.slice(eq + 1) } : args[++k]
    if (value === undefined || !GIT_PLACES.includes(name)) continue
    if (value.dynamic) return []
    if (name === '-C') dir = placeOf(dir, value.text) ?? dir
    else if (name === '--work-tree') workTree = value.text
    else repository = repositoryOf(value.text)
  }
  const sub = args[k]
  if (sub === undefined || sub.dynamic) return []
  if (!gitWrites(sub.text, args.slice(k + 1).map(a => a.text))) return []
  const from = placeOf(ctx.cwd, dir)
  return [placeOf(from, workTree), placeOf(from, repository)]
}

/** Package managers and their kin: which subcommands write, and the options naming
 * the directory they work in. */
const PROJECT_TOOLS: Record<string, { writes: string[]; dirs: string[]; bare?: true }> = {
  npm: { writes: ['install', 'i', 'ci', 'add', 'remove', 'rm', 'uninstall', 'un', 'update', 'up', 'upgrade', 'version', 'publish', 'link', 'unlink', 'prune', 'dedupe'], dirs: ['--prefix', '-C'] },
  pnpm: { writes: ['install', 'i', 'add', 'remove', 'rm', 'uninstall', 'un', 'update', 'up', 'upgrade', 'version', 'publish', 'link', 'unlink', 'prune', 'dedupe'], dirs: ['-C', '--dir', '--prefix'] },
  yarn: { writes: ['install', 'add', 'remove', 'upgrade', 'up', 'version', 'publish', 'link', 'unlink', 'dedupe'], dirs: ['--cwd'], bare: true },
  bun: { writes: ['install', 'i', 'add', 'a', 'remove', 'rm', 'update', 'upgrade', 'publish', 'link', 'unlink'], dirs: ['--cwd'] },
  uv: { writes: ['add', 'remove', 'lock', 'sync', 'version'], dirs: ['--directory', '--project'] },
  pip: { writes: ['install', 'uninstall'], dirs: [] },
  pip3: { writes: ['install', 'uninstall'], dirs: [] },
  poetry: { writes: ['add', 'remove', 'lock', 'install', 'update'], dirs: ['-C', '--directory'] },
  cargo: { writes: ['add', 'remove', 'update', 'fix', 'fmt'], dirs: ['-C'] },
  go: { writes: ['get', 'mod', 'fmt'], dirs: ['-C'] },
  gh: { writes: ['pr', 'release'], dirs: [] },
}

const GH_WRITES = new Set(['create', 'merge'])

function projectTool(ctx: Context, name: string, args: readonly Word[]): Place[] | undefined {
  const tool = PROJECT_TOOLS[name]
  if (tool === undefined) return undefined
  const { operands: words, options } = operands(args, tool.dirs)
  const [sub, second] = words.map(w => w.text)
  if (name === 'cargo' && sub === 'fmt' && args.some(a => a.text === '--check')) return []
  const writes =
    sub === undefined
      ? tool.bare === true
      : name === 'go' && sub === 'mod'
        ? second === 'tidy'
        : name === 'gh'
          ? GH_WRITES.has(second ?? '')
          : tool.writes.includes(sub)
  if (!writes) return undefined
  const dir = tool.dirs.map(d => options.get(d)).find(w => w !== undefined)
  return dir?.dynamic ? [] : [placeOf(ctx.cwd, dir?.text ?? '.')]
}

/** Whether a formatter only tells what it would change. */
function onlyChecks(name: string, args: readonly Word[]): boolean {
  if (name !== 'black' && name !== 'ruff') return false
  const end = args.findIndex(a => a.text === '--')
  const options = (end < 0 ? args : args.slice(0, end)).map(a => a.text)
  return options.includes('--check') || options.includes('--diff')
}

/** Formatters, writing the paths they are given or the directory they run in. */
function formatter(name: string, args: readonly Word[]): Word[] | undefined {
  const texts = args.map(a => a.text)
  const { operands: words } = operands(args)
  if (name === 'ruff') {
    const [sub, ...paths] = words
    return sub?.text === 'format' || texts.includes('--fix') ? paths : undefined
  }
  if (name === 'black') return words
  if (name === 'prettier') return texts.includes('--write') || texts.includes('-w') ? words : undefined
  if (name === 'eslint') return texts.includes('--fix') ? words : undefined
  if (name === 'gofmt') return texts.includes('-w') ? words : undefined
  return undefined
}

/** Commands writing the paths they are given, with the options taking a value. */
const PATH_COMMANDS: Record<string, string[]> = {
  rm: [],
  rmdir: [],
  mkdir: ['-m', '--mode'],
  touch: ['-d', '-t', '-r', '--date', '--reference'],
  tee: [],
  truncate: ['-s', '-r', '--size', '--reference'],
  chmod: ['--reference'],
  chown: ['--reference'],
  chgrp: ['--reference'],
  mv: ['-t', '-S', '--target-directory', '--suffix'],
  cp: ['-t', '-S', '--target-directory', '--suffix'],
  ln: ['-t', '-S', '--target-directory', '--suffix'],
}

function pathCommand(name: string, args: readonly Word[]): Word[] | undefined {
  const values = PATH_COMMANDS[name]
  if (values === undefined) return undefined
  const { operands: words, options } = operands(args, values)
  const target = options.get('-t') ?? options.get('--target-directory')
  switch (name) {
    case 'chmod':
    case 'chown':
    case 'chgrp':
      return options.has('--reference') ? words : words.slice(1)
    case 'mv':
      return target ? [...words, target] : words
    case 'cp':
    case 'ln': {
      if (target) return [target]
      const last = words[words.length - 1]
      if (name === 'ln' && words.length === 1) return [{ text: '.', dynamic: false, subs: [] }]
      return words.length > 1 && last ? [last] : []
    }
    default:
      return words
  }
}

/** `sed -i` and `perl -i`: the files they edit in place. */
function inPlace(name: string, args: readonly Word[]): Word[] | undefined {
  const script = name === 'sed' ? 'ef' : 'eE'
  const attached = name === 'sed' ? 'l' : 'MmIxdDCl0'
  let editing = false
  let scripted = false
  const files: Word[] = []
  for (let k = 0; k < args.length; k++) {
    const arg = args[k]
    if (arg === undefined) continue
    const t = arg.text
    if (t === '--') {
      files.push(...args.slice(k + 1))
      break
    }
    if (t.startsWith('--')) {
      if (t.startsWith('--in-place')) editing = true
      else if (/^--(?:expression|file)(?:=|$)/.test(t)) {
        scripted = true
        if (!t.includes('=')) k++
      } else if (t === '--line-length') k++
      continue
    }
    if (t.startsWith('-') && t.length > 1) {
      for (let j = 1; j < t.length; j++) {
        const flag = t[j] ?? ''
        if (flag === 'i') {
          editing = true
          break
        }
        if (script.includes(flag) || attached.includes(flag)) {
          if (script.includes(flag)) scripted = true
          if (j === t.length - 1 && (script.includes(flag) || name === 'sed')) k++
          break
        }
      }
      continue
    }
    files.push(arg)
  }
  if (!editing) return undefined
  return scripted ? files : files.slice(1)
}

/** Commands known only to read, but under the options given; the formatters among them
 * have their writing forms read before. */
const READERS = new Map<string, RegExp | undefined>([
  ...[
    'cat', 'head', 'tail', 'less', 'more', 'bat', 'batcat', 'nl', 'tac', 'rev', 'od', 'hexdump', 'strings',
    'grep', 'egrep', 'fgrep', 'zgrep', 'rg', 'ag', 'ack', 'ls', 'eza', 'exa', 'stat', 'file', 'du', 'df', 'lsof',
    'wc', 'uniq', 'cut', 'tr', 'paste', 'join', 'column', 'fold', 'comm', 'cmp', 'diff', 'jq', 'cksum', 'md5sum',
    'sha1sum', 'sha256sum', 'sha512sum', 'basename', 'dirname', 'realpath', 'readlink', 'pwd', 'date', 'cal', 'seq',
    'expr', 'sleep', 'yes', 'which', 'whereis', 'man', 'id', 'whoami', 'hostname', 'uname', 'nproc', 'free', 'uptime',
    'ps', 'pgrep', 'pkill', 'kill', 'killall', 'printenv', 'tput', 'clear',
    'echo', 'printf', 'test', '[', '[[', 'true', 'false', ':', '.', 'source', 'export', 'set', 'unset', 'local',
    'declare', 'typeset', 'readonly', 'read', 'mapfile', 'readarray', 'let', 'shift', 'return', 'exit', 'break',
    'continue', 'wait', 'trap', 'type', 'hash', 'help', 'history', 'alias', 'unalias', 'shopt', 'umask', 'ulimit',
    'getopts', 'jobs', 'fg', 'bg', 'disown', 'dirs', 'times',
    'sed', 'prettier', 'eslint', 'gofmt', 'cc-tty',
  ].map((name): [string, undefined] => [name, undefined]),
  ['find', /^-(?:delete|exec|execdir|ok|okdir|fprint0?|fprintf|fls)$/],
  ['fd', /^(?:-[xX]|--exec(?:-batch)?)$/],
  ['sort', /^(?:-\w*o|--output)/],
  ['tree', /^(?:-o|--output)/],
  ['awk', /^(?:-i|--in)/],
  ['gawk', /^(?:-i|--in)/],
  ['yq', /^(?:-\w*i|--in-?place)/],
  ['xxd', /^-\w*r/],
])

const NODE_VALUED = ['-r', '--require', '--import', '--loader', '-C', '--conditions']
const SHELL_VALUED = ['-o', '-O', '--rcfile', '--init-file']

/** A program running the script it is given: its options taking a value, those whose
 * value is only ever the rest of the word (`-MDBI`), and those giving what it runs in
 * place of a script (`-c code`, `-m module`). */
type Interpreter = { valued: readonly string[]; attached?: readonly string[]; code?: readonly string[] }

const PYTHON: Interpreter = { valued: ['-W', '-X', '--check-hash-based-pycs'], code: ['-c', '-m'] }
const NODE: Interpreter = { valued: NODE_VALUED, code: ['-e', '-p', '--eval', '--print'] }

const INTERPRETERS = new Map<string, Interpreter>([
  ['python', PYTHON], ['pypy', PYTHON], ['node', NODE], ['tsx', NODE], ['ts-node', NODE],
  ['ruby', { valued: ['-I', '-r', '-C', '-E'], attached: ['-0', '-F', '-K', '-T', '-W', '-i', '-x'], code: ['-e'] }],
  ['perl', { valued: ['-I'], attached: ['-0', '-C', '-D', '-F', '-M', '-d', '-i', '-l', '-m', '-x'], code: ['-e', '-E'] }],
  ['php', { valued: ['-c', '-d', '-z'], code: ['-r', '-f'] }],
  ['lua', { valued: ['-l'], code: ['-e'] }],
  ['Rscript', { valued: [], code: ['-e'] }],
  ['osascript', { valued: ['-l'], code: ['-e'] }],
  ...['bash', 'sh', 'zsh', 'dash', 'ksh', 'fish'].map((name): [string, Interpreter] => [name, { valued: SHELL_VALUED }]),
])

/** Where the script an interpreter runs stands among its words, or the code it is
 * given; -1 for none, or another program. */
function scriptAt(name: string, args: readonly Word[]): number {
  const interpreter = INTERPRETERS.get(name.replace(/^(python|pypy)[\d.]+$/, '$1'))
  if (interpreter === undefined) return -1
  const { valued, attached, code = [] } = interpreter
  for (let k = 0; k < args.length; k++) {
    const arg = args[k]
    if (arg === undefined || !arg.text.startsWith('-') || arg.text === '-') return k
    const { names, takesNext } = optionsOf(arg, [...valued, ...code], attached)
    if (code.includes(names[names.length - 1] ?? '')) return takesNext ? k + 1 : k
    if (takesNext) k++
  }
  return -1
}

const NAMED_VALUE = /^-{0,2}[\w.-]+=([^]*)$/
const GLUED_PATH = /^-\w((?:\.{1,2}|~)?\/[^]*|\.\.)$/
const LEAVES = /^(?:\/|~(?:\/|$))|(?:^|\/)\.\.(?:\/|$)/

/** The places a command no table knows may change: the directory it runs in and the
 * paths it is given, an option's value included. The program names none, nor does the
 * script an interpreter runs: a tool kept in a repository does not work on it. */
function reached(ctx: Context, name: string, args: readonly Word[]): Place[] {
  const script = scriptAt(name, args)
  if (basename(args[script]?.text ?? '') === 'cc-tty') return []
  const places = [ctx.cwd]
  args.forEach(({ text, dynamic }, k) => {
    if (dynamic || k === script || text.includes('\n')) return
    const value = NAMED_VALUE.exec(text) ?? GLUED_PATH.exec(text)
    const given = value ? value[1] : text.startsWith('-') ? undefined : text
    // `-v folder:/mounted` names the folder, `https://…` and `host:/path` none.
    const path = given?.split(':/', 1)[0]
    // From the starting directory, only a path that leaves it names another place.
    if (path && (ctx.cwd !== '.' || LEAVES.test(path))) places.push(placeOf(ctx.cwd, path))
  })
  return places
}

const CD_OPTION = /^-[LPe@]+$/

/** The context a command runs in: the line's own, or one of its own once a wrapper
 * moved the command (`env -C dir`, `uv run --directory dir`). */
function movedBy(ctx: Context, dirs: readonly Word[]): Context {
  let { cwd } = ctx
  for (const dir of dirs) cwd = dir.dynamic ? null : placeOf(cwd, dir.text)
  return { ...ctx, cwd }
}

/** The context a `cd`, `pushd` or `popd` leaves; undefined for any other command. */
function moved(ctx: Context, name: string, args: readonly Word[]): Context | undefined {
  const { cwd, previous, stack } = ctx
  if (name === 'popd') return { cwd: stack ? stack.place : cwd, previous: cwd, stack: stack?.below ?? null }
  if (name !== 'cd' && name !== 'pushd') return undefined
  const first = args.findIndex(a => !CD_OPTION.test(a.text))
  const target = args[first]?.text === '--' ? args[first + 1] : args[first]
  const to = (place: Place): Context => ({
    cwd: place,
    previous: cwd,
    stack: name === 'pushd' ? { place: cwd, below: stack } : stack,
  })
  if (target === undefined) return to(name === 'cd' ? '~' : cwd)
  if (target.dynamic) return to(null)
  if (name === 'cd' && target.text === '-') return to(previous)
  return to(placeOf(cwd, target.text))
}

/** Reads a simple command run in `line`: the places it writes or may change added to
 * `out`, and the context it leaves. */
function simpleCommand(line: Context, words: readonly Word[], out: Found): Context {
  const command = unwrap(words)
  const head = command && words[command.head]
  if (!command || !head) return line
  const name = basename(head.text)
  const args = words.slice(command.head + 1)
  const ctx = movedBy(line, command.dirs)
  const after = moved(ctx, name, args)
  if (after) return command.dirs.length ? line : after
  const writes = written(ctx, name, args)
  if (writes) out.writes.push(...writes)
  else out.judged.push(...reached(ctx, name, args))
  return line
}

/** The places a command writes, none for one that only reads; undefined for a command
 * no table knows. */
function written(ctx: Context, name: string, args: readonly Word[]): Place[] | undefined {
  const placesOf = (paths: readonly Word[]) => paths.filter(p => !p.dynamic).map(p => placeOf(ctx.cwd, p.text))

  if (name === 'git') return git(ctx, args)
  const project = projectTool(ctx, name, args)
  if (project) return project
  const paths = pathCommand(name, args) ?? (name === 'sed' || name === 'perl' ? inPlace(name, args) : undefined)
  if (paths) return placesOf(paths)
  if (name === 'patch') {
    const { operands: files, options } = operands(args, ['-d', '--directory', '-i', '--input', '-o', '--output', '-p', '-B', '-r', '-z', '-D', '-F', '-V'])
    const dir = options.get('-d') ?? options.get('--directory')
    if (dir?.dynamic) return []
    const from = placeOf(ctx.cwd, dir?.text ?? '.')
    const file = files[0]
    if (file === undefined) return [from]
    return file.dynamic ? [] : [placeOf(from, file.text)]
  }
  if (onlyChecks(name, args)) return []
  const formatted = formatter(name, args)
  if (formatted) return formatted.length ? placesOf(formatted) : [ctx.cwd]
  if (args.some(a => a.text === '--fix' || a.text === '--write')) return [ctx.cwd]
  if (!READERS.has(name)) return undefined
  const writing = READERS.get(name)
  return writing && args.some(a => writing.test(a.text)) ? undefined : []
}

/** What each compound command ends with. */
const COMPOUNDS = new Map([
  ['{', '}'], ['if', 'fi'], ['for', 'done'], ['select', 'done'], ['while', 'done'], ['until', 'done'], ['case', 'esac'],
])
const CLOSERS = new Set(COMPOUNDS.values())
/** Loops whose first words are no command. */
const HEADED = new Set(['for', 'select'])
const BEFORE_COMMAND = new Set(['!', 'then', 'do', 'else', 'elif'])

/** A command list being read: the whole line, a subshell or a compound command, `close`
 * what ends it. Bash runs in a subshell each command of a pipeline of several and a
 * list ended by `&`: the context goes back to the one `pipeline` or `list` started
 * in. */
type Frame = {
  close?: string
  ctx: Context
  list: Context
  pipeline: Context
  isPiped: boolean
  /** After `|`, `&&` or `||`: a newline goes on with the list. */
  isJoined: boolean
  /** The body of a `function`: defined, not run, it moves nothing after it. */
  isBody: boolean
  /** Before the `)` of a `case` branch, where words are patterns. */
  isPattern: boolean
}

const frameFrom = (ctx: Context, close?: string, isBody = false): Frame => ({
  ...(close === undefined ? {} : { close }),
  ctx,
  list: ctx,
  pipeline: ctx,
  isPiped: false,
  isJoined: false,
  isBody,
  isPattern: close === 'esac',
})

function separate(frame: Frame, op: string): void {
  if (op === '\n' && frame.isJoined) return
  frame.isJoined = op === '|' || op === '&&' || op === '||'
  if (op === '|' || frame.isPiped) frame.ctx = frame.pipeline
  frame.isPiped = op === '|'
  if (frame.isPiped) return
  if (op === '&') frame.ctx = frame.list
  frame.pipeline = frame.ctx
  if (!frame.isJoined) frame.list = frame.ctx
  if (op === ';;') frame.isPattern = frame.close === 'esac'
}

/** The word after `time`, its options passed, when a compound command starts there. */
function timedCompound(words: readonly Word[], k: number): number | undefined {
  while (words[k]?.text === '-p' || words[k]?.text === '--') k++
  const text = words[k]?.text ?? ''
  return COMPOUNDS.has(text) || text === '!' ? k : undefined
}

/** Whether the word after `>&` names a descriptor (`2`, `2-`, `-`), not a file. */
const DESCRIPTOR = /^(?:\d+-?|-)$/

/** Walks a command list, each subshell and compound command in a frame of its own. */
function walk(start: Context, tokens: readonly Token[], out: Found): void {
  let frame = frameFrom(start)
  const around: Frame[] = []
  let subshells = 0
  let k = 0

  const enter = (close: string, isBody = false) => {
    around.push(frame)
    frame = frameFrom(frame.ctx, close, isBody)
  }
  const leave = () => {
    const inner = frame
    frame = around.pop() ?? frame
    return inner
  }
  const closeParenthesis = () => {
    if (frame.close === 'esac') frame = { ...frameFrom(frame.list, 'esac'), isPattern: false }
    else if (subshells > 0) {
      while (leave().close !== ')');
      subshells--
    }
  }
  /** Past the reserved words before a command, the compound commands they start or end
   * entered or left; `outside`, the context the last one left started in. */
  const reserved = (words: readonly Word[]): { head: number; outside: Context | undefined } => {
    let outside: Context | undefined
    let isBody = false
    let head = 0
    for (; head < words.length; head++) {
      const { text = '', dynamic = false } = words[head] ?? {}
      if (dynamic) break
      if (frame.isPattern && text === 'in') continue
      if (frame.isPattern && text !== 'esac') break
      const close = COMPOUNDS.get(text)
      if (close !== undefined) {
        enter(close, isBody)
        isBody = false
        if (HEADED.has(text)) return { head: words.length, outside }
        if (text === 'case') head++
      } else if (CLOSERS.has(text) && text === frame.close) {
        const inner = leave()
        outside = frame.ctx
        if (!inner.isBody) frame.ctx = inner.ctx
      } else if (text === 'function') {
        isBody = true
        head++
      } else if (text === 'time') {
        const timed = timedCompound(words, head + 1)
        if (timed === undefined) break
        head = timed - 1
      } else if (!BEFORE_COMMAND.has(text)) break
    }
    return { head: frame.isPattern ? words.length : head, outside }
  }

  while (k < tokens.length) {
    const token = tokens[k]
    if (token === undefined) break
    if (token.kind === 'op') {
      k++
      if (token.op === ')') closeParenthesis()
      else if (token.op !== '(') separate(frame, token.op)
      else if (!frame.isPattern) {
        frame.isJoined = false
        enter(')')
        subshells++
      }
      continue
    }
    const words: Word[] = []
    const files: { op: string; target: Word }[] = []
    const subs: Token[][] = []
    for (; k < tokens.length; k++) {
      const t = tokens[k]
      if (t === undefined || t.kind === 'op') break
      const target = t.kind === 'redirect' ? tokens[k + 1] : t
      if (target?.kind !== 'word') continue
      subs.push(...target.subs)
      if (t.kind === 'redirect') {
        k++
        files.push({ op: t.op, target })
      } else words.push(target)
    }
    frame.isJoined = false
    const { head, outside } = reserved(words)
    const ctx = outside ?? frame.ctx
    for (const sub of subs) walk(ctx, sub, out)
    for (const { op, target } of files) {
      const isFile = WRITING_REDIRECTS.has(op) || (op === '>&' && !DESCRIPTOR.test(target.text))
      if (isFile && !target.dynamic && !target.text.startsWith('/dev/')) out.writes.push(placeOf(ctx.cwd, target.text))
    }
    frame.ctx = simpleCommand(frame.ctx, words.slice(head), out)
  }
}

/** The places a command line writes, and those only a model can tell whether it changes,
 * as written; `.` is the starting directory. */
export type Places = { writes: string[]; judged: string[] }

const named = (places: readonly Place[]) => [...new Set(places.filter((p): p is string => p !== null))]

export function bashPlaces(command: string): Places {
  const out: Found = { writes: [], judged: [] }
  try {
    walk({ cwd: '.', previous: null, stack: null }, lex(command, 0, false).tokens, out)
  } catch {
    // What was read before the failure still stands.
  }
  return { writes: named(out.writes), judged: named(out.judged) }
}

/** The places a tool call writes or may change: none for a command that only reads. */
export function toolPlaces(e: { tool: string } & Record<string, unknown>): Places {
  if (e.tool === 'Bash') return bashPlaces(typeof e.command === 'string' ? e.command : '')
  const path = [e.file_path, e.notebook_path].find(p => typeof p === 'string')
  return { writes: typeof path === 'string' ? [path] : [], judged: [] }
}
