// Who may use this agent and what they may do in it (architecture stage 365): what the People list says, with no
// React in it. The rules are the server's (agent_runtime/access.py).
import type { Person, Right } from './api';

const RIGHTS: Record<Right, { rule: string; has: string; asks: string }> = {
  use: { rule: 'Use the agent', has: 'uses the agent', asks: 'to use the agent' },
  create: { rule: 'Make their own skills and tools', has: 'makes skills and tools', asks: 'to make skills and tools' },
  share: { rule: 'Share what they made', has: 'shares them', asks: 'to share what they made' },
  moderate: { rule: 'Review what others share', has: 'reviews what others share', asks: 'to review what others share' },
};
const ALL = Object.keys(RIGHTS) as Right[];

/** Who has a right without being named, from the role in the deployment's profile. */
export function byRole(role: string): string {
  if (role === 'nobody') return 'nobody: it is off here';
  if (role === 'everyone') return 'everyone signed in';
  return `${role === 'trusted user plus' ? 'trusted users plus' : `${role}s`} and above`.replace(/^super admins and above$/, 'super admins')
    .replace(/^(role \d+)s /, '$1 ');
}
export const rules = (roles: Record<Right, string>): { rule: string; who: string }[] =>
  ALL.map((right) => ({ rule: RIGHTS[right].rule, who: byRole(roles[right]) }));

/** What a person can be named for on top of using the agent: not what everyone may, nor what is off here. */
export const extras = (roles: Record<Right, string>): { right: Right; label: string }[] =>
  ALL.filter((right) => right !== 'use' && !['nobody', 'everyone'].includes(roles[right]))
    .map((right) => ({ right, label: RIGHTS[right].rule }));

/** An account's id without what every id here begins with. */
export const shortId = (id: string): string => id.replace(/^https?:\/\/cilogon\.org\//, '');
export const nameOf = (person: Person): string => person.note || person.asked?.note || shortId(person.id);
export const mayOf = (person: Person): string => {
  const more = person.rights.filter((right) => right !== 'use');
  return (more.length ? more : (['use'] as Right[])).map((right) => RIGHTS[right].has).join(' · ');
};
export const asksFor = (right: Right): string => `asks ${RIGHTS[right].asks}`;

export type Named = Pick<Person, 'id' | 'rights' | 'note'>;
/** The answers to a request. No is what the person had before, which for most is nothing. */
export const yes = (p: Person): Named => ({ id: p.id, rights: [...new Set([...p.rights, p.asked!.right])], note: p.note || p.asked!.note });
export const no = (p: Person): Named => ({ id: p.id, rights: p.rights, note: p.note });

/** A person as the form has them. A right they were given that the form does not offer now stays theirs. */
export function named(id: string, note: string, ticked: Right[], had: Right[], offered: Right[]): Named {
  return { id: id.trim(), note: note.trim(), rights: ['use', ...ticked.filter((r) => offered.includes(r)),
    ...had.filter((r) => r !== 'use' && !offered.includes(r))] };
}

/** A daily limit as typed: nothing is everyone's limit, undefined is none that can be read. */
export const limitFrom = (typed: string): number | 'unlimited' | null | undefined => {
  const text = typed.trim().toLowerCase();
  if (!text) return null;
  return text === 'unlimited' ? text : Number(text) >= 0 && Number.isFinite(Number(text)) ? Number(text) : undefined;
};
