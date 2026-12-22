// What waits for a moderator (architecture stage 367): the skills, tools, subagents and workflows whose
// owners ask to list them, and what people reported. Each is read in the pane (ReviewPane.tsx) before it
// is decided about. The rules are the server's (agent_runtime/catalogue.py).
import { useEffect } from 'react';

import type { AgentConfig } from '../agentClient';
import { KIND_WORD, type ReviewRow, reviewLine } from '../catalogue';
import { useShell } from '../shell/ShellContext';
import { useStore } from '../shell/store';
import { REVIEW, readQueue, review } from './reviewQueue';

export function ReviewSection({ cfg }: { cfg: AgentConfig }) {
  const shell = useShell();
  const { queue, openId, note } = useStore(review, (s) => s);
  useEffect(() => { void readQueue(cfg); }, [cfg]);
  const card = (row: ReviewRow) => {
    const open = shell.mainOpen && shell.mainKey === REVIEW && openId === row.id;
    return (
      <li key={row.id} className="plugin-row">
        <div className="plugin-head">
          <code className="plugin-id">{row.name}</code>
          <span className="plugin-state skill-tool">{KIND_WORD[row.kind]}</span>
          <span className="plugin-kind">by {row.author}</span>
          {row.reports.length > 0 && <span className="plugin-state skill-update">{row.reports.length} report{row.reports.length === 1 ? '' : 's'}</span>}
        </div>
        <div className="plugin-about">{row.description}</div>
        <div className="plugin-when">{reviewLine(row).says}{row.since && ` (${row.since.slice(0, 10)})`}</div>
        <button type="button" className="demoback plugin-open" aria-pressed={open}
                onClick={() => {
                  review.set((s) => ({ ...s, openId: row.id, note: '' }));
                  shell.openMain(REVIEW); shell.foldSidebarIfNarrow();
                }}>Read it</button>
      </li>
    );
  };
  if (!queue) return <p className="pluginempty">{note || 'Loading…'}</p>;
  return (
    <>
      <p className="plugin-when">Everyone sees the version of an item that a moderator approved.</p>
      {queue.items.length ? <ul className="plugin-rows" aria-label="Waiting for a moderator">{queue.items.map(card)}</ul>
        : <p className="pluginempty">Nothing waits for you.</p>}
      {queue.takenDown.length > 0 && (
        <details className="review-down">
          <summary>Taken down ({queue.takenDown.length})</summary>
          <ul className="plugin-rows" aria-label="Taken down">{queue.takenDown.map(card)}</ul>
        </details>
      )}
    </>
  );
}
