// One change, from what was asked to its pull request (architecture stages 174 and 347). The
// conversation is on the right, as the chat's is; what the change came to is on the left: its files,
// its checks, a live try and its proposal. While this pane is in front it takes the chat's place too.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { SegmentedControl } from '../../components/SegmentedControl';
import { useShell } from '../../shell/ShellContext';
import { useStore } from '../../shell/store';
import { getPicture, getPrinted, openGraded, sendMessage, stopRun } from './api';
import { Conversation } from './Conversation';
import { isOver, pulls, refreshPull, runs, shownRun, useRun } from './runs';
import { type View, ago, checkTitle, conversation, duration, handOverCheck, isMoving, layout, newest, standingOf, titleOf, viewsOf, waitsFor } from './standing';
import { Pictures } from './steps';
import { buildRows, parseDiff } from './timeline';
import { TryView } from './TryView';
import { Checks, Files, PullRequest } from './views';

export function RunPane() {
  const id = useStore(shownRun, (s) => s.id);
  // Each change is followed from its beginning, so nothing of the last one shows while it loads.
  return id ? <Change key={id} id={id} />
    : <div className="adm"><p className="adm-ask">No change is open. Open one from Admin.</p></div>;
}

/** The width this element has, for a layout that depends on the pane's and not the window's. */
function useWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width] as const;
}

function Change({ id }: { id: string }) {
  const { events, job, state, problem, act } = useRun(id);
  const shell = useShell();
  const cfg = useMemo(() => shell.agentConfig(), [shell.cfg]);
  const picture = useCallback((name: string) => getPicture(cfg, id, name), [cfg, id]);
  const about = useStore(runs, (s) => s.about);
  const [ref, width] = useWidth();
  // The page follows the change to what is next, until the admin picks a view themselves.
  const [picked, setPicked] = useState<View | null>(null);
  const [tried, setTried] = useState(false);
  const [draft, setDraft] = useState<{ text: string } | null>(null);
  const [now, setNow] = useState(() => Date.now() / 1000);
  const moving = isMoving(state);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now() / 1000), moving ? 1000 : 30_000);
    return () => clearInterval(timer);
  }, [moving]);

  const title = titleOf(job);
  useEffect(() => { if (job) shownRun.set((s) => (s.title === title ? s : { ...s, title })); }, [job, title]);
  const blocks = useMemo(() => conversation(job?.task || '', buildRows(events)), [job?.task, events]);
  const files = useMemo(() => parseDiff(job?.diff || ''), [job?.diff]);
  const views = viewsOf(job, state, files.length);
  const last = useRef<View | null>(null);
  const { left, talk } = layout(state, views, width, picked, last.current);
  useEffect(() => { last.current = left ?? last.current; if (left === 'try') setTried(true); }, [left]);

  // What reviewers say and how GitHub's checks go, while the change is with them (stage 357).
  const pull = useStore(pulls, (s) => s[id]?.pull);
  const over = isOver(pull);
  useEffect(() => {
    if (!job?.pr_url || over) return undefined;
    const ask = () => { if (!document.hidden) void refreshPull(cfg, id); };
    ask();
    const timer = setInterval(ask, 60_000);
    return () => clearInterval(timer);
  }, [cfg, id, job?.pr_url, job?.pull?.head, over]);

  const latest = newest(blocks);
  const running = state === 'grading' && latest?.type === 'checks' ? latest.parts : undefined;
  const current = running?.find((p) => p.ok === undefined);
  const stale = moving && state !== 'grading' && state !== 'opening';
  const round = [...events].reverse().find((e) => e.kind === 'user' && !e.index) || events[0];
  const end = events[events.length - 1]?.t;
  const { words, tone, next } = standingOf(state, !!job?.pr_url, pull);

  const mark = running || !job?.report?.verdict || stale ? '' : job.report.verdict === 'pass' ? ' ✓' : ' ✕';
  const labels: Record<View, string> = {
    talk: 'Conversation', files: `Files ${files.length}`, checks: `Checks${mark}`, try: 'Try it',
    propose: `Pull request${waitsFor(pull).length ? ' •' : ''}`,
  };
  const shown = views.length ? [...(talk && left ? [] : ['talk' as const]), ...views] : [];
  const fix = useCallback((text: string) => { setDraft({ text }); if (!talk) setPicked('talk'); }, [talk]);
  // What is said while it works leaves the admin's view as it is; a new round leads on by itself.
  const say = (text: string, files?: File[]) => { if (!moving) setPicked(null); return act((cfg, run) => sendMessage(cfg, run, text, files)); };

  return (
    <div className="adm" ref={ref}>
      <header className="adm-head">
        {/* What was asked is on the tab and in the conversation. This leads with where it stands. */}
        <h2 className={tone} title={title}><span role="status">{words}{current ? `: ${checkTitle(current.name)}` : ''}</span>
          <small>{moving ? round && duration(now - round.t) : end && ago(end, now)}</small></h2>
        <p>{next}</p>
        {shown.length > 1 && <SegmentedControl label="What to see of this change" value={left || 'talk'} onChange={setPicked}
                                               items={shown.map((v) => ({ id: v, label: labels[v] }))} />}
      </header>
      {problem && <p className="adm-problem" role="status">{problem}</p>}
      <div className="adm-body">
        {tried && job && <TryView job={job} shown={left === 'try'} onFix={fix} />}
        {left && left !== 'try' && (
          <div className="adm-view" key={left}>
            {left === 'files' && <Files files={files} stale={stale} />}
            {left === 'checks' && <Checks job={job} running={running} stale={stale} usual={about?.checks_s} />}
            {left === 'propose' && job && <PullRequest job={job} state={state} into={about && `${about.repo} (branch ${job.into || about.base})`}
                                                       onOpen={() => void act(openGraded)} onAsk={fix} onSay={moving || over ? undefined : (text) => void say(text)}
                                                       onCheck={async (c) => fix(handOverCheck(c.name, await getPrinted(cfg, id, c.id).then((r) => r.text, () => '')))} />}
          </div>
        )}
        <Pictures.Provider value={picture}>
          <Conversation blocks={blocks} state={state} proposed={!!job?.pr_url} over={over ? pull?.state : ''} sees={about?.sees} views={views} left={left} hidden={!talk}
                        draft={draft} onView={setPicked}
                        onSay={say} onStop={() => void act(stopRun)} />
        </Pictures.Provider>
      </div>
    </div>
  );
}
