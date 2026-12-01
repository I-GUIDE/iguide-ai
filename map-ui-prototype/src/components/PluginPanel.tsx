import { useState } from 'react';

import type { AgentConfig, PluginList, PluginRow } from '../agentClient';
import { drawable } from '../panels';
import { DeclaredPanel } from './DeclaredPanel';
import { ComputeEnvSection } from './ComputeEnvSection';
import { RulesSection } from './RulesSection';
import { SkillsSection } from './SkillsSection';

// The Plugins tab: what this agent has installed, and what people have shared.
//
// Installed has two parts. Skills are the user's own: theirs and the ones they installed, each
// pinned to a version (stage 115). Built-in plugins are the server's own list (GET /agent/plugins),
// read-only on purpose: what is loaded is the server's setting and takes a restart, so a switch
// here would be a control that does nothing. Market lists the skills others made public; plugins
// that add tools are shared later.

type SubTab = 'installed' | 'market';

// A plugin's panel opens from its row. Which plugins have one, and what it is, comes from each
// manifest (row.panel, stage 118): this file keeps no list of plugin ids.

const STATE_ORDER: PluginRow['state'][] = ['on', 'off', 'disabled'];

interface Props {
  /** The server's list, or null while it loads or when it could not be fetched. */
  list: PluginList | null;
  loading: boolean;
  /** The plugin whose panel is open, if any. */
  openPanelId: string | null;
  onTogglePanel: (row: PluginRow) => void;
  /** A declared panel's button: put its question in the composer. */
  onPrompt: (text: string) => void;
  onRefresh: () => void;
  /** Fold the sidebar to its rail. */
  onHide: () => void;
  cfg: AgentConfig;
  /** Whether a live agent is connected (skills live on the agent). */
  live: boolean;
  /** A skill share token from the page's address. */
  skillToken?: string | null;
  onSkillTokenUsed?: () => void;
}

function Installed({ list, loading, openPanelId, onTogglePanel, onPrompt, onRefresh }:
  Pick<Props, 'list' | 'loading' | 'openPanelId' | 'onTogglePanel' | 'onPrompt' | 'onRefresh'>) {
  if (!list) {
    return (
      <p className="pluginempty">
        {loading ? 'Loading the plugin list…' : 'The plugin list could not be read from the agent.'}
        {!loading && <button type="button" className="demoback" onClick={onRefresh}>Try again</button>}
      </p>
    );
  }
  const rows = [...list.plugins].sort((a, b) =>
    STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state) || a.id.localeCompare(b.id));
  const c = list.counts || {};
  const tally = [`${c.on ?? 0} on`, c.off ? `${c.off} off` : '', c.disabled ? `${c.disabled} disabled` : '']
    .filter(Boolean).join(' · ');
  return (
    <>
      <p className="plugintally">{tally}</p>
      <ul className="plugin-rows">
        {rows.map((row) => (
          <li key={row.id} className={`plugin-row is-${row.state}`}>
            <div className="plugin-head">
              <code className="plugin-id">{row.id}</code>
              <span className={`plugin-state is-${row.state}`}>{row.state}</span>
              {row.kind !== 'tools' && <span className="plugin-kind">{row.kind}</span>}
              {row.tools.length > 0 && (
                <span className="plugin-count" title={row.tools.join(', ')}>
                  {row.tools.length} {row.tools.length === 1 ? 'tool' : 'tools'}
                </span>
              )}
            </div>
            {row.about && <div className="plugin-about">{row.about}</div>}
            {(row.when || row.note) && (
              <div className="plugin-when">
                {row.state === 'on' ? [row.when, row.note].filter(Boolean).join(' · ') : row.note}
              </div>
            )}
            {row.state === 'on' && drawable(row.panel) && (
              <button type="button" className="demoback plugin-open" aria-pressed={openPanelId === row.id}
                      onClick={() => onTogglePanel(row)}
                      title={`${row.panel!.title}: ${row.panel!.slot === 'composer' ? 'shown above the message box' : 'shown here'}`}>
                {openPanelId === row.id ? 'Hide its panel' : 'Open its panel'}
              </button>
            )}
            {openPanelId === row.id && row.panel?.slot === 'sidebar' && row.panel.elements && (
              <DeclaredPanel panel={row.panel} onPrompt={onPrompt} />
            )}
          </li>
        ))}
      </ul>
      {list.note && <p className="plugin-foot">{list.note}</p>}
    </>
  );
}

export function PluginPanel(p: Props) {
  const [sub, setSub] = useState<SubTab>('installed');
  return (
    <div className="demopanel pluginpanel" aria-label="Plugins">
      {/* Stays in view while the list scrolls: the list is long, and the way to the Market
          should not scroll away with it. */}
      <div className="pluginhead">
        <div className="demohead">
          <strong className="demotitle">Plugins</strong>
          <button type="button" className="demoback fold" onClick={p.onHide}
                  title="Hide the plugins panel" aria-label="Hide the plugins panel">Hide</button>
        </div>
        <div className="subtabs" role="tablist" aria-label="Plugins">
          {(['installed', 'market'] as SubTab[]).map((id) => (
            <button key={id} type="button" role="tab" aria-selected={sub === id}
                    className={`subtab${sub === id ? ' on' : ''}`} onClick={() => setSub(id)}>
              {id === 'installed' ? 'Installed' : 'Market'}
            </button>
          ))}
        </div>
      </div>
      <div role="tabpanel" aria-label={sub === 'installed' ? 'Installed plugins' : 'Plugin market'}>
        {sub === 'installed' ? (
          <>
            <h3 className="plugin-section">Skills and tools</h3>
            <SkillsSection cfg={p.cfg} live={p.live} where="installed"
                           sharedToken={p.skillToken} onSharedTokenUsed={p.onSkillTokenUsed} />
            <h3 className="plugin-section">Rules</h3>
            <RulesSection cfg={p.cfg} live={p.live} />
            <h3 className="plugin-section">Compute environment</h3>
            <ComputeEnvSection cfg={p.cfg} live={p.live} />
            <h3 className="plugin-section">Built-in plugins</h3>
            <Installed list={p.list} loading={p.loading} openPanelId={p.openPanelId}
                       onTogglePanel={p.onTogglePanel} onPrompt={p.onPrompt} onRefresh={p.onRefresh} />
          </>
        ) : (
          <>
            <h3 className="plugin-section">Skills and tools</h3>
            <SkillsSection cfg={p.cfg} live={p.live} where="market" />
          </>
        )}
      </div>
    </div>
  );
}
