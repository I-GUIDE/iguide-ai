import { useState } from 'react';

import type { PluginList, PluginRow } from '../agentClient';

// The Plugins tab: what this agent has installed, and (later) what people have shared.
//
// Installed is the server's own list (GET /agent/plugins), read-only on purpose: what is loaded
// is the server's setting and takes a restart, so a switch here would be a control that does
// nothing. Market is empty until plugins can be created and shared; it says so rather than
// showing placeholder cards that go nowhere.

type SubTab = 'installed' | 'market';

/** Plugins that bring a panel of their own to the chat. The satellite-embedding operations were
 *  a top-level tab once; rs-embed is a plugin, so its panel opens from its row. */
const PANEL_OF: Record<string, string> = { rs_embed: 'rs-embed', rs_embed_zonal: 'rs-embed' };

const STATE_ORDER: PluginRow['state'][] = ['on', 'off', 'disabled'];

interface Props {
  /** The server's list, or null while it loads or when it could not be fetched. */
  list: PluginList | null;
  loading: boolean;
  /** Whether the rs-embed operations panel is showing above the composer. */
  rsToolsOpen: boolean;
  onToggleRsTools: () => void;
  onRefresh: () => void;
  /** Fold the sidebar to its rail. */
  onHide: () => void;
}

function Installed({ list, loading, rsToolsOpen, onToggleRsTools, onRefresh }: Omit<Props, 'onHide'>) {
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
            {row.state === 'on' && PANEL_OF[row.id] && row.id === 'rs_embed' && (
              <button type="button" className="demoback plugin-open" aria-pressed={rsToolsOpen}
                      onClick={onToggleRsTools}
                      title="Draw a region on the map and run satellite-embedding operations on it">
                {rsToolsOpen ? 'Hide its tools panel' : 'Open its tools panel'}
              </button>
            )}
          </li>
        ))}
      </ul>
      {list.note && <p className="plugin-foot">{list.note}</p>}
    </>
  );
}

function Market() {
  return (
    <div className="pluginempty">
      <p><strong>No shared plugins yet.</strong></p>
      <p>
        This is where plugins that people share will be listed, to read and install. It opens
        once plugins can be created and shared; that part is not built yet.
      </p>
    </div>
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
        {sub === 'installed'
          ? <Installed list={p.list} loading={p.loading} rsToolsOpen={p.rsToolsOpen}
                       onToggleRsTools={p.onToggleRsTools} onRefresh={p.onRefresh} />
          : <Market />}
      </div>
    </div>
  );
}
