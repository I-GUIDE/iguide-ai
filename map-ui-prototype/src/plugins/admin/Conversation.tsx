// A change as a conversation (architecture stage 347): what the admin asked, what was done about it,
// what the engine reported and how the checks went, with the box that says more at its end. The
// engine's steps are folded into one line each time; what it is doing now is under them.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { enterSends } from '../../components/enterSends';
import { useGrow } from '../../components/useGrow';
import { FINAL, STOPPABLE } from './api';
import { useAttached } from './attached';
import { type Block, type View, checkTitle, duration, isMoving, newest, plain, sentence, standing, standingOf, tally } from './standing';
import { Markdown, Picture, Pictured, Step } from './steps';
import { callSummary, callVerb, lastPicture } from './timeline';

const Spinner = () => <span className="tl-spinner" aria-hidden="true" />;

function Work({ block, live }: { block: Extract<Block, { type: 'work' }>; live: boolean }) {
  const [open, setOpen] = useState(false);
  const did = tally(block.steps);
  const words = [...block.steps].reverse().find((s) => s.type === 'say');
  const doing = block.steps.find((s) => s.type === 'tool' && !s.result);
  const picture = lastPicture(block.steps);
  return (
    <div className="adm-work">
      <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary>{live ? 'Working' : `Worked for ${duration(block.until - block.from)}`}{did && `: ${did}`}</summary>
        {open && <div className="adm-steps">{block.steps.map((s) => <Step key={s.key} row={s} />)}</div>}
      </details>
      {picture && !open && <Picture key={picture} name={picture} />}
      {live && !open && words?.type === 'say' && <Markdown text={words.text} />}
      {live && <p className="adm-now"><Spinner />{doing?.type === 'tool'
        ? <span>{callVerb(doing.name, true)} {callSummary(doing.name, doing.args)}</span> : <span>Thinking</span>}</p>}
    </div>
  );
}

/** What the newest card offers: the one thing an admin most often does next. */
type Offer = { label: string; act(): void };
const Offers = ({ offers }: { offers?: Offer[] }) => (offers?.length
  ? <p className="adm-offers">{offers.map((o) => <button key={o.label} type="button" onClick={o.act}>{o.label}</button>)}</p> : null);

function Verdict({ block, beside, offers }: { block: Extract<Block, { type: 'checks' }>; beside: boolean; offers?: Offer[] }) {
  if (!block.verdict) {
    return beside ? <p className="adm-now"><Spinner /><span>Checking it</span></p> : (
      <div className="adm-card">
        <strong>Checking it</strong>
        <ul className="adm-parts">{block.parts.map((p) => (
          <li key={p.name} className={p.ok === undefined ? 'now' : p.ok ? 'ok' : 'no'}>{p.ok === undefined && <Spinner />}{checkTitle(p.name)}</li>
        ))}</ul>
      </div>);
  }
  const passed = block.verdict === 'pass';
  return (
    <div className={`adm-card ${passed ? 'good' : 'bad'}`}>
      <strong>{standing(passed ? 'graded' : 'rejected').words}</strong>
      {block.reasons.length > 0 && <ul>{block.reasons.map((r) => <li key={r}>{plain(r)}</li>)}</ul>}
      <Offers offers={offers} />
    </div>);
}

/** `now`: it is where the change stands. A question before that has had its answer. */
function End({ block, now, offers }: { block: Extract<Block, { type: 'end' }>; now: boolean; offers?: Offer[] }) {
  const { state, pr_url: address } = block;
  if (state === 'opened') {
    return (
      <div className="adm-card good">
        <strong>{block.again ? 'Updated' : 'Proposed'}</strong>
        <p>{block.again ? 'The pull request has this version now.' : 'It is a draft pull request, for a person to review and merge.'}{' '}
          {address && <a href={address} target="_blank" rel="noreferrer">Open it on GitHub</a>}</p>
        <Offers offers={offers} />
      </div>);
  }
  const said = sentence(block.text);
  if (state === 'graded') return <p className="adm-note">{said} The change that passed its checks is as it was.</p>;
  return (
    <div className={`adm-card ${standing(state).tone}`}>
      <strong>{state === 'rejected' ? 'It is still the change that did not pass'
        : state === 'needs_input' && !now ? 'It waited for your answer' : standing(state).words}</strong>
      {state !== 'stopped' && <Markdown text={state === 'rejected' ? plain(block.text) : said} />}
      {block.pictures && <Pictured pictures={block.pictures} />}
      <Offers offers={offers} />
    </div>);
}

const ASK: Record<string, string> = {
  queued: 'Add to it', cloning: 'Add to it',
  working: 'Say more while it works',
  grading: 'Say more, and the checks stop',
  opening: 'It is being proposed',
  graded: 'Ask for more. It is checked again.',
  opened: 'Ask for more. It is checked again.',
  rejected: 'Say what to do about it',
  needs_input: 'Your answer',
};

/** When the engine reads what was said while it was under way. */
const READ: Record<string, string> = {
  queued: 'Read as it starts', cloning: 'Read as it starts',
  working: 'Read after its current step',
  grading: 'The checks stop for this',
};

/** Words for the box that the admin did not type: they read them and send them, or not. */
type Draft = { text: string } | null;

type OnSay = (text: string, files?: File[]) => Promise<boolean>;

/** `over`: how the change's pull request ended on GitHub, once it has. */
function Say({ state, over, sees, draft, onSay, onStop }: { state: string; over?: string; sees?: boolean; draft: Draft; onSay: OnSay; onStop(): void }) {
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const attached = useAttached(sees);
  const ask = ASK[state] || 'Say how to go on';
  useGrow(box, text || ask, 6);
  useEffect(() => {
    if (!draft) return;
    setText((typed) => (typed.trim() ? `${typed.trimEnd()}\n${draft.text}` : draft.text));
    box.current?.focus();
  }, [draft]);
  const moving = isMoving(state);
  const heard = FINAL.has(state) || STOPPABLE.has(state);
  const send = async () => {
    if (!text.trim() || sending || !heard) return;
    setSending(true);
    if (await onSay(text.trim(), attached.files)) { setText(''); attached.clear(); }
    setSending(false);
  };
  if (over && !moving) return <p className="adm-say-note">It was {over}. For anything more, start a new change.</p>;
  return (
    <div className="composer">
      <div className="box" {...attached.box}>
        {attached.list}
        {attached.button}
        <textarea ref={box} rows={1} value={text} disabled={sending || !heard} aria-label="Say something about this change"
                  placeholder={ask}
                  onChange={(e) => setText(e.target.value)}
                  onKeyDown={(e) => { if (enterSends(e)) { e.preventDefault(); void send(); } }} />
        {moving && (
          <button type="button" className="circle stop" onClick={onStop} disabled={!STOPPABLE.has(state)}
                  title="Stop. What was written is kept, and you can go on from it." aria-label="Stop">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>
          </button>
        )}
        <button type="button" className="circle send" onClick={() => void send()} disabled={!text.trim() || sending || !heard} title="Send" aria-label="Send">
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M7 11l5-5 5 5M12 6v12" /></svg>
        </button>
      </div>
    </div>
  );
}

export function Conversation({ blocks, state, proposed, over, sees, views, left, hidden, draft, onSay, onStop, onView }: {
  blocks: Block[]; state: string; proposed: boolean; over?: string; sees?: boolean; hidden: boolean; draft: Draft;
  /** The views there are, and the one beside the conversation. */
  views: View[]; left: View | null;
  onSay: OnSay; onStop(): void; onView(view: View): void;
}) {
  // Follow the newest line, unless the reader has scrolled up to look.
  const scroller = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && follow.current) el.scrollTop = el.scrollHeight;
  }, [blocks, hidden]);
  const last = newest(blocks);
  const see = (view: View, label: string): Offer[] => (views.includes(view) && left !== view ? [{ label, act: () => onView(view) }] : []);
  const say = (label: string, text: string): Offer[] => [{ label, act: () => { follow.current = true; void onSay(text); } }];
  const offers: Record<string, () => Offer[]> = {
    graded: () => [...see('try', 'Try it'), ...see('propose', proposed ? 'Update the pull request' : 'Propose it')],
    opened: () => see('propose', 'See what is said of it'),
    rejected: () => [...say('Let it try again', 'Try again: find why the check fails, and fix that.'), ...see('checks', 'See what failed')],
    failed: () => say('Go on', 'Go on from where it broke off.'),
    stopped: () => say('Go on', 'Go on from where you stopped.'),
    needs_input: () => (last?.type === 'end' ? last.options || [] : []).flatMap((o) => say(o, o)),
  };
  const quiet = isMoving(state) && !(last?.type === 'work' && state === 'working') && last?.type !== 'checks';
  return (
    <section className="adm-talk" aria-label="Conversation about this change" hidden={hidden}>
      <div className="transcript" ref={scroller} onScroll={(e) => {
        const el = e.currentTarget;
        follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
      }}>
        {blocks.map((b) => {
          switch (b.type) {
            case 'you': return (
              <div key={b.key} className="row right">
                <div className="bubble user">{b.text}</div>
                {b.unread && <p className="adm-note">{READ[state] || 'It ended before it read this. It reads it when it goes on.'}</p>}
              </div>);
            case 'work': return <Work key={b.key} block={b} live={b === last && state === 'working'} />;
            case 'shown': return <Pictured key={b.key} pictures={b.pictures} />;
            case 'said': return <Markdown key={b.key} text={b.text} />;
            case 'checks': return <Verdict key={b.key} block={b} beside={left === 'checks'} offers={b === last ? offers[state]?.() : undefined} />;
            case 'note': return <p key={b.key} className="adm-note">{b.text}</p>;
            default: return <End key={b.key} block={b} now={b === last} offers={b === last ? offers[state]?.() : undefined} />;
          }
        })}
        {quiet && <p className="adm-now" role="status"><Spinner /><span>{standingOf(state, proposed).words}</span></p>}
      </div>
      <Say state={state} over={over} sees={sees} draft={draft} onSay={(text, files) => { follow.current = true; return onSay(text, files); }} onStop={onStop} />
    </section>
  );
}
