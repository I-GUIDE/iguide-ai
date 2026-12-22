/** The question a turn ends on (the server's `question` event; agent_runtime/ask_user.py).
 *
 *  The agent asks when something only the user can settle is open, or when a step needs their
 *  approval. Asking ends the turn: the question is the turn's answer text, and this event
 *  carries the same question with its options so they can be drawn as choices. The reply is an
 *  ordinary next message, so a choice is sent exactly as if it had been typed.
 */

export interface QuestionOption { label: string; description?: string }

export interface AgentQuestion {
  /** `ask_user`: the model's question. `approval`: a step the server will not run unapproved. */
  kind: 'ask_user' | 'approval';
  question: string;
  options: QuestionOption[];
  /** For an approval, the call that is waiting. Shown so the user knows what they approve. */
  call?: { name: string; args: Record<string, unknown> };
}

const MAX_OPTIONS = 4;

/** One `question` event payload, reduced to what the UI draws. Null when there is no question
 *  text: a payload we cannot show is not a question, and the turn's answer text still stands. */
export function parseQuestion(p: any): AgentQuestion | null {
  const src = p && typeof p === 'object' ? (typeof p.question === 'string' ? p : p.detail) : null;
  if (!src || typeof src.question !== 'string' || !src.question.trim()) return null;
  const options: QuestionOption[] = [];
  for (const o of Array.isArray(src.options) ? src.options : []) {
    const label = typeof o === 'string' ? o : (o && typeof o.label === 'string' ? o.label : '');
    if (!label.trim() || options.some((x) => x.label === label.trim())) continue;
    const description = o && typeof o.description === 'string' && o.description.trim() ? o.description.trim() : undefined;
    options.push(description ? { label: label.trim(), description } : { label: label.trim() });
    if (options.length === MAX_OPTIONS) break;
  }
  const call = src.call && typeof src.call === 'object' && typeof src.call.name === 'string'
    ? { name: src.call.name, args: (src.call.args && typeof src.call.args === 'object') ? src.call.args : {} }
    : undefined;
  return { kind: src.kind === 'approval' ? 'approval' : 'ask_user', question: src.question.trim(),
           options, ...(call ? { call } : {}) };
}

type Call = NonNullable<AgentQuestion['call']>;

/** Characters that do not show, or that reorder a line, written out: what the user approves is what
 *  they read. The server does the same to a command in a question (ask_user.code_block). */
const visible = (s: string): string => s.replace(/[\p{Cc}\p{Cf}\u2028\u2029]/gu,
  (c) => (c === '\n' || c === '\t' ? c : `\\u${c.codePointAt(0)!.toString(16).padStart(4, '0')}`));

/** The waiting call in one line, for the approval card: `embed_zones(file_id: "file_…", …)`. */
export function describeCall(call: Call, limit = 160): string {
  const parts = Object.entries(call.args || {}).map(([k, v]) => `${k}: ${JSON.stringify(v)}`);
  const text = visible(`${call.name}(${parts.join(', ')})`);
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text;
}

/** Every argument of the waiting call, whole, or null when the one line already shows it whole. */
export function wholeCall(call: Call): { name: string; value: string }[] | null {
  if (describeCall(call) === describeCall(call, Infinity)) return null;
  return Object.entries(call.args || {}).map(([name, v]) => (
    { name, value: visible(typeof v === 'string' ? v : JSON.stringify(v, null, 2)) }));
}

/** A question as plain text, where no markdown is drawn (the browser's own dialog). */
export const plainText = (question: string): string => question
  .replace(/^(`{3,})\w*\n([\s\S]*?)\n\1$/gm, '$2').replace(/`([^`\n]+)`/g, '$1');
