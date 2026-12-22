import { expect, test } from 'claude-code/testing'
import { bashPlaces, toolPlaces } from '../../hooks/bash-targets'
import { lex } from '../../hooks/shell'
import CASES from '../fixtures/bash-targets'

type Broken = { text: string; repeat?: number; prefix?: string }

const broken = (c: Broken) => (c.prefix ?? '') + c.text.repeat(c.repeat ?? 1)

for (const [command, writes, judged = []] of CASES.rows as [string, string[], string[]?][]) {
  test(`bashPlaces(${JSON.stringify(command)})`, () => {
    expect(bashPlaces(command)).toEqual({ writes, judged })
  })
}

for (const [k, command] of (CASES.broken as Broken[]).map(broken).entries()) {
  test(`neither it nor the lexer throws on broken line ${k}: ${JSON.stringify(command.slice(0, 30))}`, () => {
    expect(() => bashPlaces(command)).not.toThrow()
    expect(() => lex(command, 0, false)).not.toThrow()
  })
}

test('commands nested past the depth of a recursion limit are read', () => {
  for (const { open, inner, close, after, cases } of [CASES.subshells, CASES.groups]) {
    for (const { depth, targets } of cases) {
      expect(bashPlaces(`${open.repeat(depth)}${inner}${close.repeat(depth)}${after}`).writes).toEqual(targets)
    }
  }
})

test('substitutions nested past the limit are left unread, what stands around them is read', () => {
  const { open, inner, close, after, cases } = CASES.nesting
  for (const { depth, targets } of cases) {
    expect(bashPlaces(`${open.repeat(depth)}${inner}${close.repeat(depth)}${after}`).writes).toEqual(targets)
  }
})

test('toolPlaces: a file tool writes its path, Bash what its command writes or may change', () => {
  const writes = (path: string) => ({ writes: [path], judged: [] })
  expect(toolPlaces({ tool: 'Edit', file_path: '/w/other/a.py' })).toEqual(writes('/w/other/a.py'))
  expect(toolPlaces({ tool: 'NotebookEdit', notebook_path: 'n.ipynb' })).toEqual(writes('n.ipynb'))
  expect(toolPlaces({ tool: 'Bash', command: 'rm -rf /w/other/src' })).toEqual(writes('/w/other/src'))
  expect(toolPlaces({ tool: 'Bash', command: 'cd /w/other && ./x' })).toEqual({ writes: [], judged: ['/w/other'] })
  expect(toolPlaces({ tool: 'Bash', command: 'git log' })).toEqual({ writes: [], judged: [] })
  expect(toolPlaces({ tool: 'Bash' })).toEqual({ writes: [], judged: [] })
})
