// The caller's changes: the list the section shows, and the one the pane follows (architecture
// stage 347). Both read one store, so what is done to a change in the pane shows in the list.
import { useEffect, useRef, useState } from 'react';
import type { AgentConfig } from '../../agentClient';
import { useShell } from '../../shell/ShellContext';
import { createStore } from '../../shell/store';
import { type About, type AdminJob, type Pull, getEvents, getJob, getPull, listJobs } from './api';
import type { AdminEvent } from './timeline';

export const KEY = 'admin-run';
/** The change the pane shows, and its name on the tab. Outside the pane, so the section can open one. */
export const shownRun = createStore<{ id: string | null; title: string }>({ id: null, title: '' });

export const runs = createStore<{ jobs: AdminJob[] | null; about?: About; problem: string }>({ jobs: null, problem: '' });

const text = (e: unknown) => String((e as Error)?.message || e);

export async function refreshRuns(cfg: AgentConfig): Promise<void> {
  try {
    const { jobs, about } = await listJobs(cfg);
    runs.set({ jobs: jobs || [], about, problem: '' });
  } catch (e) { runs.set((s) => ({ ...s, problem: text(e) })); }
}

/** What GitHub says of the proposed changes (stage 357), and why it could not be asked now. */
export const pulls = createStore<Record<string, { pull?: Pull; problem?: string }>>({});

export async function refreshPull(cfg: AgentConfig, id: string): Promise<void> {
  try {
    const pull = await getPull(cfg, id);
    pulls.set((s) => ({ ...s, [id]: { pull } }));
  } catch (e) { pulls.set((s) => ({ ...s, [id]: { ...s[id], problem: text(e) } })); }
}
export const isOver = (pull?: Pull): boolean => pull?.state === 'merged' || pull?.state === 'closed';

const POLL_MS = 1500;

/** One change, followed from the server until it ends, and again once it is made to move. */
export function useRun(id: string) {
  const shell = useShell();
  const shellRef = useRef(shell); shellRef.current = shell;
  const [events, setEvents] = useState<AdminEvent[]>([]);
  const [job, setJob] = useState<AdminJob | undefined>();
  const [problem, setProblem] = useState('');
  const [again, setAgain] = useState(0);
  const after = useRef(0);

  useEffect(() => {
    let alive = true;
    let known = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      const cfg = shellRef.current.agentConfig();
      try {
        const r = await getEvents(cfg, id, after.current);
        if (!alive) return;
        if (r.events.length) {
          after.current = r.events[r.events.length - 1].n;
          setEvents((prev) => [...prev, ...r.events]);
        }
        // The change is kept before it is graded, so it can be read and tried while that runs.
        if (!known || r.done || r.events.some((e) => e.kind === 'state')) {
          const now = await getJob(cfg, id);
          if (!alive) return;
          known = true;
          setJob(now);
          void refreshRuns(cfg);
        }
        setProblem('');
        if (r.done) return;
      } catch (e: any) {
        if (!alive) return;
        setProblem(text(e));
        if (e?.status === 404 || e?.status === 403) return;
      }
      timer = setTimeout(() => { void tick(); }, POLL_MS);
    };
    void tick();
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, [id, again]);

  /** Ask something of the change and follow what comes of it. Whether it was accepted. */
  const act = async (ask: (cfg: AgentConfig, id: string) => Promise<unknown>): Promise<boolean> => {
    setProblem('');
    try {
      await ask(shellRef.current.agentConfig(), id);
      setAgain((n) => n + 1);
      return true;
    } catch (e) { setProblem(text(e)); return false; }
  };

  const state = [...events].reverse().find((e) => e.kind === 'state')?.state || job?.state || 'queued';
  return { events, job, state, problem, act };
}
