import { expect, test } from 'claude-code/testing'
import { askingIndexes, bandModel, cut, fitNames, fitQuestions, nextQuestion, nextWorking, position, reason, takesKeys } from '../../hooks/band-model'
import type { BandModel, Walked } from '../../hooks/band-model'
import { KEYBOARDS } from '../../hooks/options'

const trail = (states: string[], index = 0, extra: Partial<Walked> = {}): Walked => ({
  sessions: states.map((_, i) => `s${i}`),
  names: states.map((_, i) => `n${i}`),
  states,
  index,
  movedAt: 0,
  byHand: false,
  ...extra,
})

test('position: the full dot is the session shown, the others in their state', () => {
  expect(position(trail(['', 'done', 'working', 'waiting'])).map(d => d.text).join('')).toBe('●◌⭘⭘')
  expect(position(trail(['', 'waiting'])).map(d => d.color)).toEqual([undefined, '#FF8C00'])
  expect(position(trail(Array(21).fill(''), 4))).toEqual([{ text: '5/21' }])
})

test('the questions waiting elsewhere, the oldest first', () => {
  const t = trail(['waiting', 'waiting', 'done', 'waiting', 'waiting', 'waiting'], 0, { since: [1, 30, 0, 10, 20, 40] })
  expect(askingIndexes(t)).toEqual([3, 4, 1, 5])
  expect(bandModel(t, null, 'ctrl-arrow', null)?.questions).toEqual(['? n3, n4, n1 +1', '(Ctrl ↑)'])
  expect(bandModel(trail(['', 'done']), null, 'ctrl-arrow', null)?.questions).toBeNull()
})

test('a question the user has been to see leaves the questions waiting, its dot kept', () => {
  const t = trail(['done', 'waiting', 'waiting'], 0, { since: [0, 10, 20], queued: [false, false, true] })
  expect(askingIndexes(t)).toEqual([2])
  expect(bandModel(t, null, 'ctrl-arrow', null)?.questions).toEqual(['? n2', '(Ctrl ↑)'])
  expect(nextQuestion(t, null)).toBe(2)
  expect(nextQuestion({ ...t, queued: [false, false, false] }, null)).toBe(-1)
  expect(position(t).map(d => d.color)).toEqual(['success', '#FF8C00', '#FF8C00'])
})

test('the question key visits the questions one after the other, the oldest first, then round again', () => {
  const asked = (index: number) => trail(['done', 'waiting', 'waiting', 'waiting'], index, { since: [0, 30, 10, 20] })
  const visited: number[] = []
  let at = 0
  for (let press = 0; press < 4; press++) {
    at = nextQuestion(asked(at), null)
    visited.push(at)
  }
  expect(visited).toEqual([2, 3, 1, 2])
})

test('held down, the question key runs through the questions from the one picked', () => {
  const t = trail(['done', 'waiting', 'waiting', 'waiting'], 0, { since: [0, 30, 10, 20] })
  expect(nextQuestion(t, 's2')).toBe(3)
  expect(nextQuestion(t, 's1')).toBe(2)
})

test('the question key goes nowhere without a question elsewhere', () => {
  expect(nextQuestion(trail(['waiting', 'done']), null)).toBe(-1)
  expect(nextQuestion(trail(['done', 'working']), null)).toBe(-1)
})

test('nextWorking goes round from the session picked', () => {
  const t = trail(['', 'working', 'done', 'waiting'])
  expect(nextWorking(t, null)).toBe(1)
  expect(nextWorking(t, 's1')).toBe(3)
  expect(nextWorking(t, 's3')).toBe(1)
  expect(nextWorking(trail(['', 'done']), null)).toBe(-1)
})

test('reason says why a switch is announced', () => {
  expect(reason({ toName: 'api', kind: 'waiting', seconds: 3, frame: 0 })).toBe('api waits for your answer')
  expect(reason({ toName: 'api', kind: 'done', seconds: 3, frame: 0 })).toBe('api finished its turn')
})

test('no band while this session is alone and nothing is announced', () => {
  expect(bandModel(null, null, 'ctrl-arrow', null)).toBeNull()
  expect(bandModel(trail(['']), null, 'ctrl-arrow', null)).toBeNull()
})

test('the sessions around this one, with their keys', () => {
  const m = bandModel(trail(['', 'done', 'working'], 1), null, 'ctrl-arrow', null)
  expect(m?.back).toEqual({ name: 'n0', keys: '(Ctrl ←)', label: '(Ctrl ←) ◀ n0', marked: false })
  expect(m?.forth).toEqual({ name: 'n2', keys: '(Ctrl →)', label: 'n2 ▶ (Ctrl →)', marked: false })
  expect(m?.here).toBe('n1')
  expect(m?.working).toEqual(['1 session working', '(Ctrl ↓)'])
  expect(m?.countdown).toBeNull()
  expect(m?.typed).toBe(false)
})

test('an announced switch counts down at its button, or names a target elsewhere', () => {
  const t = trail(['', 'waiting', 'done', 'done'], 0)
  const next = bandModel(t, { toName: 'n1', kind: 'waiting', seconds: 4, frame: 0 }, 'pad', null)
  expect(next?.forth.marked).toBe(true)
  expect(next?.countdown).toEqual({ target: null, text: '⠋ 4s' })
  expect(next?.why).toBe('n1 waits for your answer')
  const back = bandModel(t, { toName: 'n3', kind: 'return', seconds: 2, frame: 1 }, 'pad', null)
  expect(back?.back.marked).toBe(true)
  const elsewhere = bandModel(t, { toName: 'n2', kind: 'done', seconds: 2, frame: 0 }, 'pad', null)
  expect(elsewhere?.countdown?.target).toBe('n2')
  expect(elsewhere?.back.marked || elsewhere?.forth.marked).toBe(false)
})

test('walked by hand, the band offers to resume the switches', () => {
  expect(bandModel(trail(['', 'waiting'], 0, { byHand: true }), null, 'pad', null)?.resume).toBe('(5) ')
  expect(bandModel(trail(['', 'waiting'], 0, { byHand: true }), null, 'ctrl-arrow', null)?.resume).toBe('')
  expect(bandModel(trail(['', 'waiting']), null, 'pad', null)?.resume).toBeNull()
})

const ALONE = trail(['done'])
const TWO = trail(['done', 'done'])
const SWITCH = { toName: 'api', kind: 'waiting', seconds: 4, frame: 0 }
const LONG_GONE = Infinity

test('alone with no switch announced, no walking key is the band’s, whatever the layout', () => {
  for (const keyboard of KEYBOARDS) {
    expect(takesKeys(ALONE, null, keyboard, null, true, LONG_GONE)).toBe(false)
    expect(takesKeys(null, null, keyboard, null, true, LONG_GONE)).toBe(false)
  }
})

test('with a second session, or a switch announced, the walking keys are the band’s', () => {
  for (const keyboard of KEYBOARDS) {
    expect(takesKeys(TWO, null, keyboard, null, true, LONG_GONE)).toBe(true)
    expect(takesKeys(ALONE, SWITCH, keyboard, null, true, LONG_GONE)).toBe(true)
  }
})

test('with a draft in the box, the keys held with a modifier still walk, the keypad’s alone type', () => {
  expect(takesKeys(TWO, null, 'ctrl-arrow', null, false, LONG_GONE)).toBe(true)
  expect(takesKeys(TWO, null, 'ctrl-pad', null, false, LONG_GONE)).toBe(true)
  expect(takesKeys(TWO, null, 'pad', null, false, LONG_GONE)).toBe(false)
})

test('a walking key pressed as the band goes away is still the band’s for a moment', () => {
  expect(takesKeys(ALONE, null, 'ctrl-arrow', null, true, 1499)).toBe(true)
  expect(takesKeys(ALONE, null, 'ctrl-arrow', null, true, 1500)).toBe(false)
})

const LONG = ['a', 'b', 'c'].map(letter => letter.repeat(40))
const named = (m: BandModel) => [m.back.label, m.here, m.forth.label]
const columns = (m: BandModel) => named(m).join('  ').length

function longNamed(): BandModel {
  const m = bandModel({ ...trail(['done', 'done', 'done'], 1), names: LONG }, null, 'ctrl-arrow', null)
  if (m === null) throw new Error('no band')
  return m
}

test('cut shortens a name to an ellipsis', () => {
  expect(cut('documentation', 6)).toBe('docum…')
  expect(cut('api', 6)).toBe('api')
})

test('a row wide enough keeps every name whole', () => {
  expect(named(fitNames(longNamed(), 200, columns))).toEqual([`(Ctrl ←) ◀ ${LONG[0]}`, LONG[1], `${LONG[2]} ▶ (Ctrl →)`])
})

test('a narrower row cuts the neighbours’ names, the session shown keeping its own', () => {
  const fit = fitNames(longNamed(), 100, columns)
  expect(columns(fit)).toBe(100)
  expect(fit.here).toBe(LONG[1])
  expect(fit.back.label).toBe(`(Ctrl ←) ◀ ${'a'.repeat(16)}…`)
  expect(fit.forth.label).toBe(`${'c'.repeat(16)}… ▶ (Ctrl →)`)
})

test('narrower still, the neighbours’ names give way and the session shown is cut last', () => {
  const dropped = fitNames(longNamed(), 70, columns)
  expect(named(dropped)).toEqual(['(Ctrl ←) ◀', LONG[1], '▶ (Ctrl →)'])
  const cutHere = fitNames(longNamed(), 40, columns)
  expect(columns(cutHere)).toBe(40)
  expect(named(cutHere)).toEqual(['(Ctrl ←) ◀', `${'b'.repeat(15)}…`, '▶ (Ctrl →)'])
})

test('the names of the questions are cut, then give way to their count', () => {
  const asked = bandModel({ ...trail(['waiting', 'done', 'waiting'], 1), names: LONG }, null, 'ctrl-arrow', null)
  if (asked === null) throw new Error('no band')
  const label = (m: BandModel) => m.questions?.[0] ?? ''
  const width = (m: BandModel) => label(m).length
  expect(label(fitQuestions(asked, 200, width))).toBe(`? ${LONG[0]}, ${LONG[2]}`)
  expect(label(fitQuestions(asked, 24, width))).toBe(`? ${'a'.repeat(9)}…, ${'c'.repeat(9)}…`)
  expect(label(fitQuestions(asked, 8, width))).toBe('? 2')
})
