import { useEffect, useMemo, useState } from 'react';

import { countsLine, filterByTitle, groupByDay, REPLY } from '../chatList';
import type { SessionSummary } from '../sessionStore';
import { TRY_RUN } from '../tryRun';
import { copyText, menuHandlers, type MenuEntry } from '../contextMenu';

// The Chats section of the left panel (architecture stage 146): History, moved. It was a 420 px
// overlay, top right, listing every past conversation over the chat it belonged to. Everything it
// did stays: opening a conversation, deleting one with a confirmation line, the delete held while
// that conversation's answer is still coming, the empty state, and where conversations are kept,
// which differs in token mode. The list, its refresh, a new conversation and the delete itself are
// the shell's (App.tsx); this draws them, and adds the search and the day groups.

type Replies = Record<string, string>;

interface Props {
  sessions: SessionSummary[];
  busy: boolean;
  tokenMode: boolean;
  /** How turns stand at the server, by their keys; null when it cannot say. */
  askReplies: (keys: string[]) => Promise<Replies | null>;
  isOpen: (id: string) => boolean;
  onOpen: (id: string) => void;
  onNew: () => void;
  /** The row asking "Delete …?", the row being deleted, and a delete that failed. */
  confirmDelete: string | null;
  deletingId: string | null;
  deleteError: { id: string; text: string } | null;
  onAskDelete: (id: string) => void;
  onCancelDelete: () => void;
  onDelete: (id: string, withFiles: boolean) => void;
}

/** How the replies stand that other conversations were left waiting for: asked while one is still running and the page
 *  is being looked at. */
function useReplies(keys: string, ask: Props['askReplies']): Replies {
  const [replies, setReplies] = useState<Replies>({});
  useEffect(() => {
    if (!keys) return undefined;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let over = false;
    const look = async () => {
      if (document.hidden) return;
      const got = await ask(keys.split(','));
      if (over) return;
      if (got) setReplies(got);
      clearTimeout(timer);
      if (!got || Object.values(got).includes('running')) timer = setTimeout(look, 5000);
    };
    void look();
    document.addEventListener('visibilitychange', look);
    return () => { over = true; clearTimeout(timer); document.removeEventListener('visibilitychange', look); };
  }, [keys, ask]);
  return replies;
}

export function ChatsSection(p: Props) {
  const [query, setQuery] = useState('');
  const [withFiles, setWithFiles] = useState(false);
  const replies = useReplies(p.sessions.filter((s) => s.turnKey && !p.isOpen(s.id)).map((s) => s.turnKey).join(','), p.askReplies);
  const shown = useMemo(() => filterByTitle(p.sessions, query), [p.sessions, query]);
  const groups = useMemo(() => groupByDay(shown), [shown]);
  return (
    <div className="chats" aria-label="Conversations">
      <div className="chats-head">
        <input type="search" className="chats-search" placeholder="Search conversations"
               aria-label="Search conversations by title" value={query}
               onChange={(e) => setQuery(e.target.value)} />
        <button type="button" className="chats-new" onClick={p.onNew}>New conversation</button>
      </div>
      {/* Where they are kept is DIFFERENT in token mode, and the account badge already promises
          that conversations follow the account to another browser. */}
      {!p.sessions.length && (
        <p className="chats-empty">
          No saved conversations yet.{' '}
          {TRY_RUN ? 'Conversations with a change that is being tried are not kept.' : p.tokenMode
            ? 'They will be saved to your I-GUIDE account and follow you to another browser.'
            : 'They are kept in this browser only.'}
        </p>
      )}
      {!!p.sessions.length && !shown.length && (
        <p className="chats-empty" role="status">No conversation's title has “{query.trim()}”. The search reads titles only.</p>
      )}
      {groups.map((g) => (
        <section key={g.group} className="chats-group" aria-label={g.group}>
          <h3 className="chats-grouphead">{g.group}</h3>
          <ul className="chats-list">
            {g.rows.map((s) => {
              const open = p.isOpen(s.id);
              const reply = open || !s.turnKey ? undefined : replies[s.turnKey];
              const running = open ? p.busy : reply === 'running';
              // Right-click (stage 327): open, copy the title, delete through the row's own
              // confirmation line. There is no rename: nothing stores a title the user chose.
              const menu = (): MenuEntry[] => [
                { label: open ? 'Open (it is open)' : 'Open', disabled: open ? 'This conversation is open' : undefined,
                  run: () => p.onOpen(s.id) },
                { label: 'Copy the title', run: () => void copyText(s.title) },
                'sep',
                { label: 'Delete…', danger: true,
                  disabled: running ? 'Wait for the answer to finish before deleting this conversation'
                    : p.deletingId === s.id ? 'Deleting' : undefined,
                  run: () => { setWithFiles(false); p.onAskDelete(s.id); } },
              ];
              return (
                <li key={s.id} className={`chats-row${open ? ' current' : ''}`} {...menuHandlers(`Conversation ${s.title}`, menu)}>
                  <button type="button" className="chats-open" onClick={() => p.onOpen(s.id)}
                          title={`${s.title}: open and continue`} aria-current={open ? 'true' : undefined}>
                    <span className="chats-title">{s.title}</span>
                    <span className="chats-meta">
                      {reply && <><span className={`chats-reply ${reply}`}>{REPLY[reply]}</span>{' · '}</>}
                      {countsLine(s, g.group)}
                    </span>
                  </button>
                  {p.confirmDelete === s.id ? (
                    <span className="chats-confirm" role="group" aria-label="Confirm delete">
                      <span>{p.tokenMode ? 'Delete from your account?' : 'Delete from this browser?'}</span>
                      {p.tokenMode && (
                        <label title="Every file you sent or got here. Links to them stop working.">
                          <input type="checkbox" checked={withFiles} onChange={(e) => setWithFiles(e.target.checked)} />
                          {' '}and its files
                        </label>
                      )}
                      <button type="button" className="hbtn hdanger" onClick={() => p.onDelete(s.id, p.tokenMode && withFiles)}>Delete</button>
                      <button type="button" className="hbtn" onClick={p.onCancelDelete}>Cancel</button>
                    </span>
                  ) : p.deletingId === s.id ? (
                    <span className="chats-meta chats-deleting">Deleting…</span>
                  ) : (
                    // A turn still running here ends with a save that would recreate it.
                    <button type="button" className="chats-del" aria-label={`Delete "${s.title}"`}
                      disabled={running}
                      title={running
                        ? 'Wait for the answer to finish before deleting this conversation'
                        : 'Delete this conversation'}
                      onClick={() => { setWithFiles(false); p.onAskDelete(s.id); }}>×</button>
                  )}
                  {p.deleteError?.id === s.id && (
                    <p className="chats-err" role="alert">{p.deleteError.text}</p>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}
