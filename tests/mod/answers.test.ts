import type { On } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'
import { verdictOf } from '../../hooks/answers'

const RAN = { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false }
const USAGE = { input_tokens: 1, output_tokens: 1, cache_creation_input_tokens: 0, cache_read_input_tokens: 0 }

const BUSY = { status: 'busy' } as const
const IDLE = { status: 'idle' } as const
const WAITING = { status: 'waiting', waitingFor: 'permission prompt' } as const
const DELAY = { options: { classify_answers_delay: 30 } }
const DELAY_MS = 30_000

/** A session whose `signal` processes are recorded, and whose model answers `reply`
 * (a refusal for undefined; `hold`: `you` once the test calls `release`), each
 * answer read noted. */
function machine(on: On, reply: string | undefined) {
  const signals: string[] = []
  const bells: string[] = []
  const read: string[] = []
  const held = { release: () => {} }
  const clock = mock.clock(on, { now: 1_000_000 })
  on('session.id', () => ({ value: 's1' }))
  on('session.state', (_, e) => ({ status: e.status }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  on('process.run', (_, e) => {
    if (e.argv[2] === 'signal') {
      signals.push(e.argv[3] ?? '')
      bells.push(e.argv.filter(arg => arg === '--bell' || arg === '--unless-focused').join(' '))
    }
    return { value: RAN }
  })
  on('model.complete', (_, e) => {
    read.push(e.prompt)
    if (reply === 'hold') {
      return new Promise(resolve => {
        held.release = () => resolve({ value: { isAnswered: true as const, text: 'you', usage: USAGE } })
      })
    }
    return reply === undefined ? { deny: 'the organization blocks this model' } : { value: { isAnswered: true as const, text: reply, usage: USAGE } }
  })
  return { signals, bells, read, clock, held }
}

const answer = (text: string, agentId?: string) => ({
  answer: text,
  durationMs: 1,
  isAborted: false,
  turnId: 't1',
  reason: 'answer' as const,
  ...(agentId === undefined ? {} : { agentId }),
})

test('an answer that asks the user waits for them as a question does, read as the turn ends', async ($, on) => {
  const m = machine(on, 'you')

  await $.session.state(BUSY)
  await $.turn.complete(answer('À toi : lance la pipeline avec TF_TARGETS, puis dis-moi.'))
  await $.session.state(IDLE)
  await m.clock.settle()

  expect(m.read).toHaveLength(1)
  expect(m.read[0]).toContain('lance la pipeline')
  expect(m.signals).toEqual(['working', 'done', 'waiting'])
})

test('its bell rings only where the user is not before the session', async ($, on) => {
  const m = machine(on, 'you')

  await $.session.state(BUSY)
  await $.turn.complete(answer('Shall I go on?'))
  await $.session.state(IDLE)
  await m.clock.settle()

  expect(m.signals).toEqual(['working', 'done', 'waiting'])
  expect(m.bells).toEqual(['', '--bell', '--bell --unless-focused'])
})

test('an answer that finished the work stays a finished turn', async ($, on) => {
  const m = machine(on, 'done')

  await $.session.state(BUSY)
  await $.turn.complete(answer('Merged, released, nothing left.'))
  await $.session.state(IDLE)
  await m.clock.settle()

  expect(m.read).toHaveLength(1)
  expect(m.signals).toEqual(['working', 'done'])
})

test('a turn the user answers before the delay is never read', DELAY, async ($, on) => {
  const m = machine(on, 'you')

  await $.session.state(BUSY)
  await $.turn.complete(answer('Shall I go on?'))
  await $.session.state(IDLE)
  await m.clock.advance(DELAY_MS / 2)
  await $.session.state(BUSY)
  await m.clock.advance(DELAY_MS)
  await m.clock.settle()

  expect(m.read).toEqual([])
  expect(m.signals).toEqual(['working', 'done', 'working'])
})

test('a session that moved on while its answer was read keeps its new state', DELAY, async ($, on) => {
  const m = machine(on, 'hold')

  await $.session.state(BUSY)
  await $.turn.complete(answer('Shall I go on?'))
  await $.session.state(IDLE)
  await m.clock.advance(DELAY_MS)
  await $.session.state(WAITING)
  m.held.release()
  await m.clock.settle()

  expect(m.signals).toEqual(['working', 'done', 'waiting'])
})

test('a failed or refused call leaves the turn finished', async ($, on) => {
  const m = machine(on, undefined)

  await $.session.state(BUSY)
  await $.turn.complete(answer('Shall I go on?'))
  await $.session.state(IDLE)
  await m.clock.settle()

  expect(m.signals).toEqual(['working', 'done'])
})

test('a subagent\'s answer is not the session\'s', async ($, on) => {
  const m = machine(on, 'you')

  await $.session.state(BUSY)
  await $.turn.complete(answer('Shall I go on?', 'a1'))
  await $.session.state(IDLE)
  await m.clock.settle()

  expect(m.read).toEqual([])
})

test('classify_answers off reads nothing', { options: { classify_answers: false } }, async ($, on) => {
  const m = machine(on, 'you')

  await $.session.state(BUSY)
  await $.turn.complete(answer('Shall I go on?'))
  await $.session.state(IDLE)
  await m.clock.settle()

  expect(m.read).toEqual([])
  expect(m.signals).toEqual(['working', 'done'])
})

test('classify_answers_delay sets how long the session stays idle first', { options: { classify_answers_delay: 5 } }, async ($, on) => {
  const m = machine(on, 'you')

  await $.session.state(BUSY)
  await $.turn.complete(answer('Shall I go on?'))
  await $.session.state(IDLE)
  await m.clock.advance(4_000)
  await m.clock.settle()
  expect(m.read).toEqual([])

  await m.clock.advance(1_000)
  await m.clock.settle()
  expect(m.signals).toEqual(['working', 'done', 'waiting'])
})

test('the reply is read by its first word', () => {
  expect(verdictOf('you')).toBe('waiting')
  expect(verdictOf(' You.')).toBe('waiting')
  expect(verdictOf('done')).toBe('done')
  expect(verdictOf('continues')).toBe('done')
  expect(verdictOf('maybe you')).toBeUndefined()
  expect(verdictOf('')).toBeUndefined()
})
