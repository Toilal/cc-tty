/* Questions to the user in Claude Code's own dialog, each choice saying what it
 * leads to. */

import type { EngineInterface } from 'claude-code'
import type { Session } from './session'

export type Choice = { label: string; description: string }

/** How a question ended: the label picked, or the words the user typed in place of
 * a choice; neither when nobody answered. */
export type Answer = { label?: string; words?: string }

/** Claude Code refuses a question of more than about 2,000 characters, unshown. */
const QUESTION_CHARS = 1_900

/** `question` as the dialog takes it: a longer one by its start and its end, once the
 * conversation shows it whole, above the dialog. */
function asDialogTakes($: EngineInterface, question: string): string {
  if (question.length <= QUESTION_CHARS) return question
  for (let at = 0; at < question.length; at += QUESTION_CHARS) $.ui.log(question.slice(at, at + QUESTION_CHARS))
  const note = `\n\n[… cut here: the whole text, ${question.length} characters, is in the conversation above …]\n\n`
  const half = Math.floor((QUESTION_CHARS - note.length) / 2)
  return question.slice(0, half) + note + question.slice(-half)
}

/** Claude Code refused the question itself: the user never saw it, and chose nothing. */
const isUnshown = (error: unknown) => String(error).includes('InputValidationError')

/** Asks in Claude Code's own question dialog, each option saying what it leads to.
 * Rejects when Claude Code refuses to show the question. */
export async function choose(
  $: EngineInterface,
  s: Session,
  text: string,
  header: string,
  options: Choice[],
): Promise<Answer> {
  const question = asDialogTakes($, text)
  s.described.set(question, options)
  try {
    const answer = await $.ui.ask(question, { options: options.map(o => o.label), header })
    if (options.some(o => o.label === answer)) return { label: answer }
    return answer.trim() ? { words: answer } : {}
  } catch (error) {
    if (isUnshown(error)) throw error
    return {}
  } finally {
    s.described.delete(question)
  }
}

/** Why a call is refused once the user answered its question in their own words:
 * Claude reads them, and nothing was done or remembered for them. */
export const inOwnWords = (asked: string, words: string) =>
  `cc-tty asked the user ${asked}. They picked no option and answered in their own words: "${words}". ` +
  'Nothing was done and nothing is remembered: read their answer and act on it.'

/** An AskUserQuestion call with the descriptions of the plugin's own choices, which
 * `$.ui.ask` cannot carry. */
export function withDescriptions<T>(s: Session, e: T): T {
  const asked = e as unknown as { questions?: { question: string; options?: { label: string }[] }[] }
  if (!asked.questions?.some(q => s.described.has(q.question))) return e
  const questions = asked.questions.map(q => {
    const choices = s.described.get(q.question)
    if (!choices) return q
    return {
      ...q,
      options: (q.options ?? []).map(o => ({
        ...o,
        description: choices.find(c => c.label === o.label)?.description ?? '',
      })),
    }
  })
  return { ...e, questions }
}
