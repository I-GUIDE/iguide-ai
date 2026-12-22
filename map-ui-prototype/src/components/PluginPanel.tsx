import { useCallback, useEffect, useState } from 'react';
import { useStore } from '../shell/store';
import { PluginSettings, openSettings, settingsStore } from './PluginSettings';
import { builtinTexts, matches } from '../toolFilter';

import type { AgentConfig, PluginList, PluginRow } from '../agentClient';
import { PLACE_WORDS, drawable, panelPlace } from '../panels';
import { host } from '../shell/host';

import { rowControl, shows } from '../toolControls';
import { type ToolSwitches, fetchToolSwitches, setToolInstall, setToolSwitch } from '../toolSwitches';
import { DeclaredPanel } from './DeclaredPanel';
import type { SkillListing } from '../skills';
import { ComputeEnvSection } from './ComputeEnvSection';
import { ReviewSection } from './ReviewSection';
import { review } from './reviewQueue';
import { RulesSection } from './RulesSection';
import { SegmentedControl } from './SegmentedControl';
import { SkillsSection } from './SkillsSection';

// A widget is offered only when the frontend plugin that draws it is on this page.
const LOADED_WIDGETS = { has: (name: string) => !!host.keyed('panel.widgets', name) };

// The Tools tab (stage 125; "Plugins" before): what this agent can do, and what people have shared.
// Users think in tools, so the tab says tools; "plugin" stays the word for the installable package
// in the code and the API (a plugin binds zero or more tools, and may add a panel, a guard or a
// check).
//
// Installed has the user's own skills and tools (stage 115/121), their rules, their compute
// environment, and the built-in tools. Which built-ins are LOADED is the server's setting and takes
// a restart; what a signed-in user can do is switch one off for their own turns (stage 125), which
// removes its tools from their turns from the next one.
//
// An admin-made built-in (row.offer === 'install', stage 182) is the other way round: it is listed
// in the Market, off until the user installs it, and shown under Built-in tools only once
// installed.
//
// Since stage 185 every row a user has gets the same switch: built-ins with tools, create mode,
// the helpers that only shape the turn, an installed Market built-in (with Uninstall beside it),
// and each of the user's own skills, tools and subagents. The deployment's guards and checks are
// listed last, under "Always on", with the reason (`rowControl`, src/toolControls.ts).
//
// A moderator has a third list, Review: what waits for an answer before everyone sees it, workflows
// included, and what people reported (stage 367).

type SubTab = 'installed' | 'market' | 'review';
const TAB: Record<SubTab, { is: string; filter: string }> = {
  installed: { is: 'Installed tools', filter: 'Filter installed tools' },
  market: { is: 'Tool market', filter: 'Filter the Market' },
  review: { is: 'Waiting for a moderator', filter: '' },
};

// A plugin's panel opens from its row. Which plugins have one, and what it is, comes from each
// manifest (row.panel, stage 118): this file keeps no list of plugin ids.

const STATE_ORDER: PluginRow['state'][] = ['on', 'off'];

interface Props {
  /** The server's list, or null while it loads or when it could not be fetched. */
  list: PluginList | null;
  loading: boolean;
  /** The plugin whose panel is open, if any. */
  /** The plugins whose panel is open: the tab's own, and one in its own place (stage 227). */
  openPanelIds: string[];
  /** The slots a part of the page draws itself (`map`), for where an Open button says it goes. */
  places?: ReadonlySet<string>;
  onTogglePanel: (row: PluginRow) => void;
  /** A declared panel's button: put its question in the composer. */
  onPrompt: (text: string) => void;
  /** A declared panel's tool button (stage 187): run the plugin's tool for this conversation. */
  onRunTool?: (pluginId: string, tool: string, args: Record<string, unknown>, label: string) => Promise<{ status: string; content?: string } | null> | void;
  onRefresh: () => void;
  cfg: AgentConfig;
  /** Whether a live agent is connected (skills live on the agent). */
  live: boolean;
  /** A skill share token from the page's address. */
  skillToken?: string | null;
  onSkillTokenUsed?: () => void;
}

function Installed({ list, loading, openPanelIds, places, onTogglePanel, onPrompt, onRunTool, onRefresh, cfg, live, query = '' }:
  Pick<Props, 'list' | 'loading' | 'openPanelIds' | 'places' | 'onTogglePanel' | 'onPrompt' | 'onRunTool' | 'onRefresh' | 'cfg' | 'live'>
  & { query?: string }) {
  const [switches, setSwitches] = useState<ToolSwitches | null>(null);
  const [switchError, setSwitchError] = useState('');
  const refreshSwitches = useCallback(() => {
    if (live) void fetchToolSwitches(cfg).then(setSwitches); else setSwitches(null);
  }, [cfg, live]);
  useEffect(() => { refreshSwitches(); }, [refreshSwitches]);
  const flip = async (id: string, on: boolean) => {
    setSwitchError('');
    try { setSwitches(await setToolSwitch(cfg, id, on)); }
    catch (e: any) { setSwitchError(String(e?.message || e)); }
  };
  const uninstall = async (id: string) => {
    setSwitchError('');
    try { setSwitches(await setToolInstall(cfg, id, false)); }
    catch (e: any) { setSwitchError(String(e?.message || e)); }
  };
  if (!list) {
    return (
      <p className="pluginempty">
        {loading ? 'Loading the built-in tools…' : 'The built-in tools could not be read from the agent.'}
        {!loading && <button type="button" className="demoback" onClick={onRefresh}>Try again</button>}
      </p>
    );
  }
  // A Market built-in shows here only once this user installed it (stage 182).
  const mine = new Set(switches?.installed ?? []);
  const shown = [...list.plugins].filter((r) => (r.offer !== 'install' || mine.has(r.id)) && matches(query, builtinTexts(r))).sort((a, b) =>
    STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state) || a.id.localeCompare(b.id));
  // The deployment's guards and checks go last, under their own heading (stage 185). What it leaves out is one
  // line at the end, for whoever looks for it (stage 365).
  const left = shown.filter((r) => r.state === 'disabled');
  const rows = shown.filter((r) => r.state !== 'disabled' && rowControl(r, switches).kind !== 'always');
  const policy = shown.filter((r) => rowControl(r, switches).kind === 'always');
  // Counted from the rows shown, not the list's own counts: those describe the deployment, and
  // leave out a Market built-in this user installed or count one they did not (stage 182.1). A row
  // the user switched off counts as off (stage 185).
  const c: Record<string, number> = {};
  for (const r of rows) {
    const ctl = rowControl(r, switches);
    const state = (ctl.kind === 'switch' && !ctl.on) || (ctl.kind === 'none' && ctl.offForMe && r.state === 'on') ? 'off' : r.state;
    c[state] = (c[state] ?? 0) + 1;
  }
  const tally = [`${c.on ?? 0} on`, c.off ? `${c.off} off` : '', policy.length ? `${policy.length} always on` : '']
    .filter(Boolean).join(' · ');
  const renderRow = (row: PluginRow) => {
    const fromMarket = row.offer === 'install';
    const ctl = rowControl(row, switches);
    const canSwitch = ctl.kind === 'switch';
    const offForMe = ctl.kind === 'switch' ? !ctl.on : ctl.kind === 'none' && ctl.offForMe;
    return (
      <li key={row.id} className={`plugin-row is-${offForMe && row.state === 'on' ? 'off' : row.state}`}>
        <div className="plugin-head">
          <code className="plugin-id">{row.id}</code>
          {/* A row with a switch says its state with the switch (stage 145); the chips are for
              the rows a user cannot switch. */}
          {ctl.kind === 'always' && <span className="plugin-state is-on" title={ctl.reason}>always on</span>}
          {ctl.kind === 'none' && <span className={`plugin-state is-${row.state}`}>{row.state}</span>}
          {ctl.kind === 'none' && offForMe && row.state === 'on' && <span className="plugin-state is-off">off for you</span>}
          {row.kind !== 'tools' && <span className="plugin-kind">{row.kind}</span>}
          {fromMarket && <span className="plugin-kind" title="Installed from the Market">from Market</span>}
          {row.tools.length > 0 && (
            <span className="plugin-count" title={row.tools.join(', ')}>
              {row.tools.length} {row.tools.length === 1 ? 'tool' : 'tools'}
            </span>
          )}
        </div>
        {row.about && <div className="plugin-about">{row.about}</div>}
        {ctl.kind === 'always' && <div className="plugin-when">{ctl.reason}</div>}
        {ctl.kind === 'none' && ctl.why ? <div className="plugin-when">{ctl.why}</div>
          : ctl.kind !== 'always' && (row.when || row.note) && (
          <div className="plugin-when">
            {row.state === 'on' ? [row.when, row.note].filter(Boolean).join(' · ') : row.note}
          </div>
        )}
        {row.state === 'on' && row.panel?.slot === 'answer' && (
          <div className="plugin-when">{row.panel.title}: {PLACE_WORDS.answer}</div>
        )}
        {row.state === 'on' && drawable(row.panel, LOADED_WIDGETS) && row.panel?.slot !== 'answer' && (
          <button type="button" className="demoback plugin-open" aria-pressed={openPanelIds.includes(row.id)}
                  onClick={() => onTogglePanel(row)}
                  title={`${row.panel!.title}: ${PLACE_WORDS[panelPlace(row.panel!, places ?? new Set())]}`}>
            {openPanelIds.includes(row.id) ? 'Hide its panel' : 'Open its panel'}
          </button>
        )}
        {openPanelIds.includes(row.id) && row.panel?.slot === 'sidebar' && row.panel.elements && (
          <DeclaredPanel panel={row.panel} onPrompt={onPrompt}
                         onRunTool={onRunTool && ((tool, args, label) => onRunTool(row.id, tool, args, label))} />
        )}
        {canSwitch && (
          <label className="tool-switch" title={offForMe ? 'Left out of your turns' : 'Part of your turns'}>
            <input type="checkbox" role="switch" checked={!offForMe} aria-label={`${row.id} on for me`}
                   onChange={(e) => flip(row.id, e.target.checked)} />
            <span>{offForMe ? 'Off for me' : 'On for me'}</span>
          </label>
        )}
        <button type="button" className="demoback" aria-label={`Settings for ${row.id}`}
                onClick={() => openSettings({ kind: 'builtin', id: row.id })}>Settings</button>
        {fromMarket && switches?.canEdit && (
          <button type="button" className="demoback" onClick={() => uninstall(row.id)}
                  aria-label={`Uninstall ${row.id}`}>Uninstall</button>
        )}
      </li>
    );
  };
  return (
    <>
      <p className="plugintally">{query.trim()
        ? `${rows.length + policy.length === 1 ? '1 tool matches' : `${rows.length + policy.length} tools match`}: ${tally}`
        : tally}</p>
      {switches && (
        <p className="plugin-when">
          {switches.canEdit
            ? 'Switch one off to leave it out of your own turns, from your next message. It changes nothing for anyone else.'
            : 'Sign in to switch built-in tools off for yourself.'}
        </p>
      )}
      {switchError && <p className="skill-error" role="alert">{switchError}</p>}
      {query.trim() && !rows.length && !policy.length && <p className="pluginempty">No built-in tools match “{query.trim()}”.</p>}
      <ul className="plugin-rows">{rows.map(renderRow)}</ul>
      {policy.length > 0 && (
        <>
          <h4 className="plugin-subsection">Always on</h4>
          <p className="plugin-when">This deployment's guards and checks. They run in every turn, yours included.</p>
          <ul className="plugin-rows">{policy.map(renderRow)}</ul>
        </>
      )}
      {left.length > 0 && (
        <p className="plugin-foot">Not part of this deployment:{' '}
          {left.map((r, i) => <span key={r.id} title={[r.about, r.note].filter(Boolean).join('. ')}>{i ? ', ' : ''}<code>{r.id}</code></span>)}.
        </p>
      )}
    </>
  );
}

// The Market's admin-made built-ins (stage 182): offered by this deployment, run in the agent like
// every built-in, and off until a user installs them. Their code is the deployment's, so there is
// nothing to fork or export here, and no version to pin: the version is what the server runs.
function MarketBuiltins({ list, cfg, live, query = '' }: Pick<Props, 'list' | 'cfg' | 'live'> & { query?: string }) {
  const [switches, setSwitches] = useState<ToolSwitches | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    if (live) void fetchToolSwitches(cfg).then(setSwitches); else setSwitches(null);
  }, [cfg, live]);
  const all = (list?.plugins ?? []).filter((r) => r.offer === 'install' && r.state !== 'disabled');
  const offered = all.filter((r) => matches(query, builtinTexts(r))).sort((a, b) => a.id.localeCompare(b.id));
  if (!all.length) return <p className="pluginempty">This deployment offers no admin tools.</p>;
  if (!offered.length) return <p className="pluginempty">No admin tools match “{query.trim()}”.</p>;
  const mine = new Set(switches?.installed ?? []);
  const set = async (id: string, on: boolean) => {
    setError('');
    try { setSwitches(await setToolInstall(cfg, id, on)); }
    catch (e: any) { setError(String(e?.message || e)); }
  };
  return (
    <>
      <p className="plugin-when">
        Made by this deployment's admins and reviewed before they were deployed. Install one to add
        its tools to your own turns, from your next message.
      </p>
      {error && <p className="skill-error" role="alert">{error}</p>}
      <ul className="plugin-rows">
        {offered.map((row) => {
          const installed = mine.has(row.id);
          const usable = row.state === 'on';
          return (
            <li key={row.id} className={`plugin-row is-${usable ? (installed ? 'on' : 'off') : row.state}`}>
              <div className="plugin-head">
                <code className="plugin-id">{row.id}</code>
                <span className="plugin-kind" title="A built-in plugin made by an admin">admin · built-in</span>
                {installed && <span className="plugin-state is-on">installed</span>}
                {row.tools.length > 0 && (
                  <span className="plugin-count" title={row.tools.join(', ')}>
                    {row.tools.length} {row.tools.length === 1 ? 'tool' : 'tools'}
                  </span>
                )}
              </div>
              {row.about && <div className="plugin-about">{row.about}</div>}
              {/* Its own gate still decides where it can work; say so rather than offer a button
                  that would install a tool that never binds. */}
              {!usable && <div className="plugin-when">Not available here: {row.note || row.enabled_by}</div>}
              {usable && row.enabled_by && <div className="plugin-when">Works where: {row.enabled_by}</div>}
              {usable && switches?.canEdit && (
                <button type="button" className="demoback" onClick={() => set(row.id, !installed)}
                        aria-label={`${installed ? 'Uninstall' : 'Install'} ${row.id}`}>
                  {installed ? 'Uninstall' : 'Install'}
                </button>
              )}
              {usable && switches && !switches.canEdit && (
                <div className="plugin-when">Sign in to install tools for yourself.</div>
              )}
            </li>
          );
        })}
      </ul>
    </>
  );
}

export function PluginPanel(p: Props) {
  const [chosen, setSub] = useState<SubTab>('installed');
  const waiting = useStore(review, (s) => s.waiting);
  const heard = useCallback((l: SkillListing) => review.set((s) => ({ ...s, waiting: l.canModerate ? l.toReview ?? 0 : null })), []);
  const tabs: { id: SubTab; label: string }[] = [{ id: 'installed', label: 'Installed' }];
  // Where nobody shares and nothing is offered to install, there is no Market to go to (stage 365).
  if (p.list?.market !== false) tabs.push({ id: 'market', label: 'Market' });
  if (waiting !== null && p.live) tabs.push({ id: 'review', label: waiting ? `Review (${waiting})` : 'Review' });
  const sub = tabs.some((t) => t.id === chosen) ? chosen : 'installed';
  // One filter over whichever list is shown (stage 193.13); it stays when switching lists.
  const [query, setQuery] = useState('');
  const filtering = query.trim() !== '';
  // Whether the Tools tab is working on the shared dev profile (stage 126): everyone holding this
  // deployment's key shares its skills, tools, rules and switches, and the tab says so.
  const [standIn, setStandIn] = useState<string | null>(null);
  useEffect(() => {
    if (p.live) void fetchToolSwitches(p.cfg).then((s) => setStandIn(s?.standIn ?? null));
    else setStandIn(null);
  }, [p.cfg, p.live]);
  // One plugin's settings page (stage 193.12), in place of the lists until its Back is pressed.
  const settingsOpen = useStore(settingsStore, (s) => s.target !== null);
  if (settingsOpen) {
    return <div className="demopanel pluginpanel" aria-label="Tools"><PluginSettings cfg={p.cfg} /></div>;
  }
  return (
    <div className="demopanel pluginpanel" aria-label="Tools">
      {/* Stays in view while the list scrolls: the list is long, and the way to the Market
          should not scroll away with it. The section's name is on the panel's control above, and
          the panel is hidden from the top bar (stage 146), so this holds the control alone. */}
      <div className="pluginhead">
        {tabs.length > 1 && <SegmentedControl className="sub" label="Tools" value={sub} onChange={setSub} items={tabs} />}
        {sub !== 'review' && (
          <input type="search" className="tool-filter" value={query} onChange={(e) => setQuery(e.target.value)}
                 placeholder={TAB[sub].filter} aria-label={TAB[sub].filter}
                 onKeyDown={(e) => { if (e.key === 'Escape') setQuery(''); }} />
        )}
      </div>
      {standIn && (
        <p className="plugin-when skill-note standin-note" role="status">
          Not signed in: you are using this deployment's shared dev profile, <b>{standIn}</b>. Everyone with
          its key shares these skills, tools, rules and switches.
        </p>
      )}
      <div role="tabpanel" aria-label={TAB[sub].is}>
        {sub === 'review' ? <ReviewSection cfg={p.cfg} /> : sub === 'installed' ? (
          <>
            <h3 className="plugin-section">Your skills and tools</h3>
            <SkillsSection cfg={p.cfg} live={p.live} where="installed" query={query} onListing={heard}
                           sharedToken={p.skillToken} onSharedTokenUsed={p.onSkillTokenUsed} />
            {/* Rules and the compute environment are not plugins: out of the way while filtering, and not
                there where the deployment leaves out what applies them. */}
            {!filtering && shows('rules', p.list, p.loading) && (
              <>
                <h3 className="plugin-section">Rules</h3>
                <RulesSection cfg={p.cfg} live={p.live} />
              </>
            )}
            {!filtering && shows('compute_env', p.list, p.loading) && (
              <>
                <h3 className="plugin-section">Compute environment</h3>
                <ComputeEnvSection cfg={p.cfg} live={p.live} />
              </>
            )}
            <h3 className="plugin-section">Built-in tools</h3>
            <Installed list={p.list} loading={p.loading} openPanelIds={p.openPanelIds} places={p.places} cfg={p.cfg} live={p.live}
                       onTogglePanel={p.onTogglePanel} onPrompt={p.onPrompt} onRunTool={p.onRunTool} onRefresh={p.onRefresh}
                       query={query} />
          </>
        ) : (
          <>
            <h3 className="plugin-section">Admin tools</h3>
            <MarketBuiltins list={p.list} cfg={p.cfg} live={p.live} query={query} />
            <h3 className="plugin-section">Skills and tools</h3>
            <SkillsSection cfg={p.cfg} live={p.live} where="market" query={query} onListing={heard} />
          </>
        )}
      </div>
    </div>
  );
}
