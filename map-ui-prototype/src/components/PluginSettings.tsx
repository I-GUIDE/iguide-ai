// One page per plugin, for its settings and what it may do (architecture stage 193.12). The
// Tools tab's rows keep their quick switch; everything about one plugin is here, in one place:
//
// - a built-in: on or off for you (or why it stays on), the tools it adds, the attach points it
//   uses in a turn, the stream events it sends and the request fields it reads, and what turns it
//   on in this deployment;
// - a skill or user plugin: on or off for you, the version you installed and an update, where its
//   calls run (the sandbox, or your JupyterHub for your own), the network hosts it declared with a
//   switch per host to allow it for this plugin only, and what it can do (its tool, guards, check,
//   view and panel).
//
// It changes nothing the server does not already let the row change, plus the per-plugin network
// grant (PUT /agent/skills/<id>/hosts), which never goes past the user's level or the deployment's.
import { useCallback, useEffect, useState } from 'react';
import type { AgentConfig, PluginRow } from '../agentClient';
import { fetchPlugins } from '../agentClient';
import { createStore, useStore } from '../shell/store';
import {
  type SkillView, getSkill, installSkill, setSkillHosts, setSkillOn, setSkillRunsOn, uninstallSkill,
} from '../skills';
import { rowControl } from '../toolControls';
import { type ToolSwitches, fetchToolSwitches, setToolSwitch } from '../toolSwitches';

/** Which plugin's page is open in the Tools tab, or null for the lists. */
export type SettingsTarget = { kind: 'builtin'; id: string } | { kind: 'skill'; id: string };
export const settingsStore = createStore<{ target: SettingsTarget | null }>({ target: null });
export const openSettings = (target: SettingsTarget) => settingsStore.set(() => ({ target }));
export const closeSettings = () => settingsStore.set(() => ({ target: null }));

/** What each attach point lets a plugin do in a turn, in words a user reads (manifest HOOKS). */
export const HOOK_WORDS: Record<string, string> = {
  before_tool: 'Can ask you before a tool call runs, or refuse it',
  turn_end_check: 'Reads each finished answer and can send it back once for a fix',
  prompt_sections: 'Adds text to the instructions the agent reads',
  prompt_slot: 'Fills part of the agent\'s instructions',
  step_context: 'Adds a note the agent reads before each step',
  after_tool: 'Sees tool results, without changing them',
  result_note: 'Adds a note after a tool\'s result',
  restrict: 'Can leave some tools out of a turn',
  on_request_error: 'Decides what happens when a model request fails',
};

/** How a place a plugin may run is named to its user (stage 193.11). */
export const RUNNER_LABEL: Record<string, string> = { hub: 'my JupyterHub' };

const short = (v?: string | null) => (v ? v.slice(0, 7) : '');

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="psettings-section">
      <h4>{title}</h4>
      {children}
    </section>
  );
}

function BuiltinSettings({ cfg, id }: { cfg: AgentConfig; id: string }) {
  const [row, setRow] = useState<PluginRow | null | undefined>(undefined);
  const [switches, setSwitches] = useState<ToolSwitches | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    void fetchPlugins(cfg).then((l) => setRow(l?.plugins.find((p) => p.id === id) ?? null));
    void fetchToolSwitches(cfg).then(setSwitches);
  }, [cfg, id]);
  if (row === undefined) return <p className="pluginempty">Loading…</p>;
  if (row === null) return <p className="pluginempty">The agent does not list {id}.</p>;
  const ctl = rowControl(row, switches);
  const flip = async (on: boolean) => {
    setError('');
    try { setSwitches(await setToolSwitch(cfg, id, on)); } catch (e: any) { setError(String(e?.message || e)); }
  };
  return (
    <>
      <div className="psettings-head">
        <code className="plugin-id">{row.id}</code>
        <span className={`plugin-state is-${row.state}`}>{row.state}</span>
        <span className="plugin-kind">built-in{row.offer === 'install' ? ', from the Market' : ''}</span>
      </div>
      {row.about && <p className="plugin-about">{row.about}</p>}
      <Section title="For you">
        {ctl.kind === 'switch' && (
          <label className="tool-switch">
            <input type="checkbox" role="switch" checked={ctl.on} aria-label={`${row.id} on for me`}
                   onChange={(e) => void flip(e.target.checked)} />
            <span>{ctl.on ? 'On for me' : 'Off for me'}</span>
          </label>
        )}
        {ctl.kind === 'always' && <p className="plugin-when">Always on: {ctl.reason}</p>}
        {ctl.kind === 'none' && (
          <p className="plugin-when">{ctl.why || (row.state === 'on'
            ? (switches?.canEdit ? 'On for every turn where it applies; it cannot be switched off for one person.'
                                 : 'Sign in to switch built-in tools off for yourself.')
            : row.note || 'Not on in this deployment.')}</p>
        )}
        {error && <p className="skill-error" role="alert">{error}</p>}
      </Section>
      <Section title="What it can do">
        <ul className="psettings-list">
          {row.tools.length > 0 && <li>Adds {row.tools.length === 1 ? 'the tool' : 'the tools'} {row.tools.map((t) => <code key={t}>{t}</code>)
            .reduce((a: any, b: any) => [a, ', ', b] as any)}</li>}
          {(row.hooks || []).map((h) => <li key={h}>{HOOK_WORDS[h] || h}</li>)}
          {(row.events || []).length > 0 && <li>Sends this page {(row.events || []).map((e) => <code key={e}>{e}</code>)
            .reduce((a: any, b: any) => [a, ', ', b] as any)}</li>}
          {(row.request_fields || []).length > 0 && <li>Reads from your messages {(row.request_fields || [])
            .filter((f) => !f.includes('_')).map((f) => <code key={f}>{f}</code>).reduce((a: any, b: any) => [a, ', ', b] as any)}</li>}
          {row.panel && <li>Draws a panel: {row.panel.title}</li>}
          {!row.tools.length && !(row.hooks || []).length && !row.panel && <li>Nothing in your turns.</li>}
        </ul>
      </Section>
      {(row.when || row.enabled_by) && (
        <Section title="In this deployment">
          {row.when && <p className="plugin-when">When: {row.when}.</p>}
          {row.enabled_by && row.enabled_by !== row.when && <p className="plugin-when">Turned on by: {row.enabled_by}</p>}
        </Section>
      )}
    </>
  );
}

function SkillSettings({ cfg, id }: { cfg: AgentConfig; id: string }) {
  const [skill, setSkill] = useState<SkillView | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const load = useCallback(() => { void getSkill(cfg, id).then(setSkill).catch(() => setSkill(null)); }, [cfg, id]);
  useEffect(load, [load]);
  if (skill === undefined) return <p className="pluginempty">Loading…</p>;
  if (skill === null) return <p className="pluginempty">This plugin could not be read from the agent.</p>;
  const act = async (run: () => Promise<SkillView | void>, done: string) => {
    setBusy(true); setNote('');
    try { const got = await run(); if (got) setSkill(got); else load(); setNote(done); }
    catch (e: any) { setNote(String(e?.message || e)); }
    finally { setBusy(false); }
  };
  const net = skill.network;
  const hosts = net?.installed ?? net?.hosts ?? [];
  const allowed = new Set(net?.allowed || []);
  const status = net?.status;
  const hostState = (h: string): string => {
    if (!status) return '';
    if ((status.granted_for_this_plugin || []).includes(h)) return 'reachable: allowed for this plugin';
    if ((status.reachable || []).includes(h)) return 'reachable through your network settings';
    return status.why ? `not reachable: ${status.why}` : 'not reachable';
  };
  const runners = (skill.runsOnChoices || []).filter((r) => r !== 'sandbox');
  return (
    <>
      <div className="psettings-head">
        <code className="plugin-id">{skill.name}</code>
        <span className="plugin-kind">{skill.kind === 'plugin' ? 'tool plugin' : skill.kind}{skill.mine ? ', yours' : `, by ${skill.author}`}</span>
        {skill.verification?.grade && <span className="plugin-state skill-tool">grade {skill.verification.grade}</span>}
      </div>
      <p className="plugin-about">{skill.description}</p>
      <Section title="For you">
        {skill.installed ? (
          <label className="tool-switch">
            <input type="checkbox" role="switch" checked={skill.on !== false} disabled={busy} aria-label={`${skill.name} on for me`}
                   onChange={(e) => { const on = e.target.checked; void act(() => setSkillOn(cfg, skill.id, on), on ? 'On for your turns.' : 'Off for your turns.'); }} />
            <span>{skill.on === false ? 'Off for me' : 'On for me'}</span>
          </label>
        ) : (
          <button type="button" className="demoback" disabled={busy}
                  onClick={() => void act(() => installSkill(cfg, skill.id), 'Installed.')}>Install</button>
        )}
        {skill.installed && (
          <p className="plugin-when">Version {short(skill.installedVersion)}{skill.updateAvailable ? `; ${short(skill.version)} is available.` : ', the latest.'}
            {skill.updateAvailable && <> <button type="button" className="nb-link" disabled={busy}
              onClick={() => void act(() => installSkill(cfg, skill.id), 'Updated.')}>Update</button></>}
          </p>
        )}
      </Section>
      {skill.tool && skill.installed && (
        <Section title="Where it runs">
          {runners.map((r) => (
            <label key={r} className="tool-switch">
              <input type="checkbox" role="switch" checked={skill.runsOn === r} disabled={busy}
                     aria-label={`Run ${skill.name} on ${RUNNER_LABEL[r] || r}`}
                     onChange={(e) => { const to = e.target.checked ? r : 'sandbox';
                       void act(() => setSkillRunsOn(cfg, skill.id, to), to === 'sandbox' ? 'Runs in the sandbox.' : `Runs on ${RUNNER_LABEL[r] || r}.`); }} />
              <span>{`Runs on ${RUNNER_LABEL[r] || r}`}</span>
            </label>
          ))}
          <p className="plugin-when">{skill.runsOn && skill.runsOn !== 'sandbox'
            ? `Its calls run on ${RUNNER_LABEL[skill.runsOn] || skill.runsOn}, as you, with that server's packages, files and network. Its tests, guards and checks still run in the sandbox.`
            : skill.mine
              ? (runners.length ? 'In the sandbox: no network but the hosts below, a read-only system, one container per call.'
                                : 'In the sandbox. Your JupyterHub is not reachable from this agent right now, so it is the only place offered.')
              : 'In the sandbox, because it is someone else\'s plugin: there the network it declared is all it reaches.'}</p>
        </Section>
      )}
      {hosts.length > 0 && (
        <Section title="Network">
          <p className="plugin-when">It declared these hosts. Allowing one here lets this plugin reach it, and nothing else does;
            it never goes past your own network level or the deployment's.</p>
          <ul className="psettings-list">
            {hosts.map((h) => (
              <li key={h} className="psettings-host">
                <code>{h}</code>
                {skill.installed && (
                  <label className="tool-switch">
                    <input type="checkbox" role="switch" checked={allowed.has(h)} disabled={busy}
                           aria-label={`Allow ${h} for ${skill.name}`}
                           onChange={(e) => { const next = new Set(allowed); if (e.target.checked) next.add(h); else next.delete(h);
                             void act(() => setSkillHosts(cfg, skill.id, [...next]), e.target.checked ? `${h} allowed for this plugin.` : `${h} no longer allowed for this plugin.`); }} />
                    <span>Allow for this plugin</span>
                  </label>
                )}
                {hostState(h) && <span className="plugin-when">{hostState(h)}</span>}
              </li>
            ))}
          </ul>
        </Section>
      )}
      <Section title="What it can do">
        <ul className="psettings-list">
          {skill.tool && <li>Adds the tool <code>{skill.tool}</code>, whose code runs {skill.runsOn && skill.runsOn !== 'sandbox' ? `on ${RUNNER_LABEL[skill.runsOn] || skill.runsOn}` : 'in the sandbox'}</li>}
          {skill.hooks?.before_tool && <li>Asked before every call to {(skill.hooks.before_tool.tools || []).map((t) => <code key={t}>{t}</code>)
            .reduce((a: any, b: any) => [a, ', ', b] as any)}; it can allow, ask you, or refuse (in the sandbox)</li>}
          {skill.hooks?.answer_check && <li>Reads each finished answer and can send it back once for a fix (in the sandbox)</li>}
          {skill.view && <li>Shows a page in a closed frame that may: {skill.view.capabilities.map((c) => c.allows).join('; ') || 'only show what is written in it'}</li>}
          {skill.panel && <li>Draws a panel: {skill.panel.title}</li>}
          {skill.agents?.length ? <li>Carries {skill.agents.length} subagent definition{skill.agents.length > 1 ? 's' : ''}</li> : null}
          {skill.skills?.length ? <li>Carries {skill.skills.length} skill{skill.skills.length > 1 ? 's' : ''}</li> : null}
          {!skill.tool && !skill.hooks && !skill.view && skill.kind === 'skill' && <li>Instructions the agent can load; no code of its own</li>}
        </ul>
      </Section>
      {skill.installed && (
        <Section title="Remove">
          <button type="button" className="demoback" disabled={busy}
                  onClick={() => void act(() => uninstallSkill(cfg, skill.id), 'Uninstalled.')}>Uninstall</button>
        </Section>
      )}
      {note && <p className="plugin-when skill-note" role="status">{note}</p>}
    </>
  );
}

export function PluginSettings({ cfg }: { cfg: AgentConfig }) {
  const target = useStore(settingsStore, (s) => s.target);
  if (!target) return null;
  return (
    <div className="psettings" aria-label="Plugin settings">
      <button type="button" className="nb-link psettings-back" onClick={closeSettings}>← All tools</button>
      {target.kind === 'builtin' ? <BuiltinSettings cfg={cfg} id={target.id} /> : <SkillSettings cfg={cfg} id={target.id} />}
    </div>
  );
}
