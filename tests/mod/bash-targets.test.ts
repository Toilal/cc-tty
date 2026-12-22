import { expect, test } from 'claude-code/testing'
import { bashTargets, toolTargets } from '../../hooks/bash-targets'
import { lex } from '../../hooks/shell'
import CASES from '../fixtures/bash-targets'

type Broken = { text: string; repeat?: number; prefix?: string }

const broken = (c: Broken) => (c.prefix ?? '') + c.text.repeat(c.repeat ?? 1)

for (const [command, targets] of CASES.rows as [string, string[]][]) {
  test(`bashTargets(${JSON.stringify(command)})`, () => {
    expect(bashTargets(command)).toEqual(targets)
  })
}

test('never throws, the lexer neither, however deep the substitutions', () => {
  for (const command of (CASES.broken as Broken[]).map(broken)) {
    expect(() => bashTargets(command)).not.toThrow()
    expect(() => lex(command, 0, false)).not.toThrow()
  }
})

test('commands nested past the depth of a recursion limit are read', () => {
  for (const { open, inner, close, after, cases } of [CASES.subshells, CASES.groups]) {
    for (const { depth, targets } of cases) {
      expect(bashTargets(`${open.repeat(depth)}${inner}${close.repeat(depth)}${after}`)).toEqual(targets)
    }
  }
})

test('substitutions nested past the limit are left unread, what stands around them is read', () => {
  const { open, inner, close, after, cases } = CASES.nesting
  for (const { depth, targets } of cases) {
    expect(bashTargets(`${open.repeat(depth)}${inner}${close.repeat(depth)}${after}`)).toEqual(targets)
  }
})

test('toolTargets: a file tool writes its path, Bash what its command writes', () => {
  expect(toolTargets({ tool: 'Edit', file_path: '/w/other/a.py' })).toEqual(['/w/other/a.py'])
  expect(toolTargets({ tool: 'NotebookEdit', notebook_path: 'n.ipynb' })).toEqual(['n.ipynb'])
  expect(toolTargets({ tool: 'Bash', command: 'rm -rf /w/other/src' })).toEqual(['/w/other/src'])
  expect(toolTargets({ tool: 'Bash', command: 'git log' })).toEqual([])
  expect(toolTargets({ tool: 'Bash' })).toEqual([])
})
