// What a moderator reads before everyone sees it (architecture stage 367): the version its owner asks for,
// whole, with what it changes, and under it the answers. It takes the chat's place, because code is not
// read in a narrow column.
import { useEffect, useState } from 'react';

import {
  type Decision, KIND_WORD, type ReviewItem, type ReviewRow, StoreRefused, decide, reviewItem, reviewLine,
} from '../catalogue';
import { useShell } from '../shell/ShellContext';
import { useStore } from '../shell/store';
import { type SkillView, installSkill } from '../skills';
import { type UserExample, copyExample } from '../userExamples';
import { TakeDownButton } from './CatalogueButtons';
import { ItemActions } from './ItemActions';
import { Changes, ItemDetail, WorkflowDetail } from './ItemDetail';
import { ReasonButton } from './ReasonButton';
import { REVIEW, openRow, readQueue, review, show } from './reviewQueue';

const say = (note: string) => review.set((s) => ({ ...s, note }));

export function ReviewPane() {
  const shell = useShell();
  const row = useStore(review, openRow);
  const next = useStore(review, (s) => s.queue?.items[0]);
  const note = useStore(review, (s) => s.note);
  // Read from its beginning when another item, or another version of it, is what waits.
  if (row) return <Reading key={`${row.id} ${row.version}`} row={row} />;
  return (
    <div className="reviewpane pluginpanel">
      <div className="review-read"><div>
        {note && <p role="status">{note}</p>}
        <p className="plugin-when">{next ? 'Something else waits.' : 'Nothing else waits for you.'}</p>
        <div className="skill-actions">
          {next && <button type="button" className="demoback" onClick={() => review.set((s) => ({ ...s, openId: next.id, note: '' }))}>Read {next.name}</button>}
          <button type="button" className="demoback" onClick={() => shell.closeMain(REVIEW)}>Close</button>
        </div>
      </div></div>
    </div>
  );
}

function Reading({ row }: { row: ReviewRow }) {
  const shell = useShell();
  const { cfg } = shell;
  const note = useStore(review, (s) => s.note);
  const [whole, setWhole] = useState<ReviewItem | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    reviewItem(cfg, row.id).then(setWhole).catch((e) => say(String(e?.message || e)));
  }, [cfg, row.id]);

  const attempt = async (run: () => Promise<void>) => {
    setBusy(true); say('');
    try { await run(); } catch (e: any) { say(String(e?.message || e)); }
    finally { setBusy(false); }
  };
  const answer = async (action: Decision, said: string, reason?: string) => {
    try { show(await decide(cfg, row.id, action, { version: whole?.version, reason }), said); }
    catch (e) {
      // Someone else decided, or its owner asked for another version: read what waits now.
      if (e instanceof StoreRefused && e.status === 409) { await readQueue(cfg, e.message); return; }
      throw e;
    }
  };
  const { says, approve } = reviewLine(row);
  const workflow = whole && row.kind === 'workflow' ? whole.item as UserExample : null;
  const item = whole && !workflow ? { ...whole.item as SkillView, review: whole.version } : null;
  return (
    <div className="reviewpane pluginpanel">
      <div className="viewpane-head">
        <strong>{row.name}</strong>
        <span className="viewpane-from">{KIND_WORD[row.kind]} by {row.author}</span>
        <button type="button" className="demoback" onClick={() => shell.closeMain(REVIEW)}>Close</button>
      </div>
      <div className="review-read"><div>
        <p>{row.description}</p>
        <p className="plugin-when">{says}</p>
        {row.sentBack && <p>{row.takenDown ? 'Taken down' : 'Sent back before'} with these words: “{row.sentBack}”</p>}
        {row.reports.length > 0 && (
          <>
            <h5>What people reported</h5>
            <ul className="skill-issues">
              {row.reports.map((r, i) => <li key={i} className="is-warning">{r.reason} ({r.at.slice(0, 10)})</li>)}
            </ul>
          </>
        )}
        {whole?.changes && (
          <>
            <h5>What changes for everyone</h5>
            {whole.changes.length ? <Changes changes={whole.changes} /> : <div className="plugin-when">Nothing in its files.</div>}
          </>
        )}
        {whole ? <h5>{whole.changes ? 'The whole new version' : 'All of it'}</h5> : !note && <div className="plugin-when">Loading…</div>}
        {workflow && <WorkflowDetail detail={workflow} cfg={cfg} />}
        {item && <ItemDetail detail={item} cfg={cfg} />}
      </div></div>
      {whole && (
        <div className="review-answer"><div>
          {note && <p role="status">{note}</p>}
          <div className="skill-actions">
            {row.takenDown ? (
              <button type="button" className="demoback" disabled={busy}
                      title="Its owner can share it and ask to list it again. This does not list it"
                      onClick={() => attempt(() => answer('restore', `Gave ${row.name} back to its owner, who can ask to list it again.`))}>Restore</button>
            ) : (
              <>
                {approve && (
                  <>
                    <button type="button" className="demoback go" disabled={busy}
                            onClick={() => attempt(() => answer('approve', `Approved. Everyone sees this version of ${row.name}.`))}>{approve}</button>
                    <ReasonButton label="Send back…" disabled={busy} ask="What does its owner have to change?"
                                  hint="Its owner reads this with the item." button="Send back"
                                  onSend={(why) => answer('send_back', `Sent ${row.name} back to its owner.`, why)} />
                  </>
                )}
                {row.reports.length > 0 && (
                  <button type="button" className="demoback" disabled={busy} title="Close the reports and change nothing else"
                          onClick={() => attempt(() => answer('dismiss', `Closed the reports on ${row.name}.`))}>Dismiss the reports</button>
                )}
                <TakeDownButton cfg={cfg} id={row.id} name={row.name} busy={busy} onDone={(said, queue) => show(queue, said)} />
                {workflow && (
                  <button type="button" className="demoback" disabled={busy}
                          title="A copy of your own, to run it from Workflows. Delete it when you are done"
                          onClick={() => attempt(async () => {
                            await copyExample(cfg, row.id, whole.version);
                            say('Copied to your own workflows, where you can run it. Delete the copy when you are done.');
                          })}>Copy it to try it</button>
                )}
                {item && row.wants && item.installedVersion !== whole.version && (
                  <button type="button" className="demoback" disabled={busy}
                          title="For your own turns only. Uninstall it when you are done"
                          onClick={() => attempt(async () => {
                            const mine = await installSkill(cfg, row.id, whole.version);
                            setWhole({ ...whole, item: { ...whole.item as SkillView, installed: true, installedVersion: mine.installedVersion } });
                            say('Installed for your own turns, from your next message. You uninstall it under Installed.');
                          })}>Install it to try it</button>
                )}
                {item && <ItemActions item={item} busy={busy} attempt={attempt} />}
              </>
            )}
          </div>
        </div></div>
      )}
    </div>
  );
}
