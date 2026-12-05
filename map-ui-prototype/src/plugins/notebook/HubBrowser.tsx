// The JupyterHub browser (architecture stage 193.4): the folders of the user's hub home, in the
// notebook pane and as the platform_jupyter plugin's widget under Tools. A folder lists quietly; a
// notebook opens in its own tab once copied into the conversation (under hub/); another file is
// copied in and offered as a download. Nothing on the hub is changed: the buttons it may press are
// the ones the platform_jupyter plugin's panel declares.
import { useEffect } from 'react';
import { fetchAgentFile } from '../../agentClient';
import { useShell } from '../../shell/ShellContext';
import { useStore } from '../../shell/store';
import { crumbs, sizeText, type HubEntry } from './hub';
import { Icon } from './icons';
import { listHub, nbStore, openFromHub, showHub } from './store';

async function download(shell: ReturnType<typeof useShell>, url: string, name: string) {
  const res = await fetchAgentFile(shell.resolveUrl(url), shell.agentConfig());
  if (!res.ok) return;
  const a = document.createElement('a');
  a.href = URL.createObjectURL(await res.blob());
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function HubBrowser({ closable = true, compact = false }: { closable?: boolean; compact?: boolean }) {
  const shell = useShell();
  const hub = useStore(nbStore, (s) => s.hub);
  const busy = !!hub.working || shell.busy;
  useEffect(() => { if (!hub.listing && !hub.working) void listHub(shell, ''); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const open = (e: HubEntry) => {
    if (e.type === 'directory') void listHub(shell, e.path);
    else void openFromHub(shell, e.path);
  };
  const here = hub.listing?.path ?? '';
  const f = hub.fetched;
  return (
    <section className={`nb-hub${compact ? ' compact' : ''}`} aria-label="Your JupyterHub home">
      <div className="nb-hub-head">
        <Icon name="cloud" size={16} />
        <nav className="nb-hub-crumbs" aria-label="Folder">
          {crumbs(here).map((c, i, all) => (
            <span key={c.path}>
              {i < all.length - 1
                ? <button type="button" className="nb-link" disabled={busy} onClick={() => void listHub(shell, c.path)}>{c.label}</button>
                : <strong>{c.label}</strong>}
              {i < all.length - 1 && <span className="nb-hub-sep">/</span>}
            </span>
          ))}
        </nav>
        <span className="viewpane-from">{hub.working || ''}</span>
        {hub.listing?.lab && (
          <a className="nb-ibtn" href={hub.listing.lab} target="_blank" rel="noopener noreferrer"
             title="Open this folder in JupyterLab, in a new tab" aria-label="Open this folder in JupyterLab">
            <Icon name="external" size={16} /></a>
        )}
        {closable && (
          <button type="button" className="nb-ibtn" title="Hide the hub" aria-label="Hide the hub"
                  onClick={() => showHub(false)}><Icon name="close" size={16} /></button>
        )}
      </div>
      {hub.error && <p className="nb-status bad" role="alert">{hub.error}</p>}
      {f?.ok && (
        <p className="nb-status" role="status">
          {f.already_here ? `${f.path} was copied before and may have changed here. ` : `Copied to ${f.path}. `}
          {f.already_here && f.hub_path && (
            <button type="button" className="nb-link" disabled={busy} onClick={() => void openFromHub(shell, f.hub_path!, true)}>Copy the hub's version again</button>
          )}
          {f.download_url && f.type !== 'notebook' && (
            <>{f.already_here ? ' · ' : ''}<button type="button" className="nb-link" onClick={() => void download(shell, f.download_url!, f.filename || 'file')}>Download</button></>
          )}
        </p>
      )}
      <ul className="nb-hub-list">
        {(hub.listing?.entries || []).map((e) => (
          <li key={e.path}>
            <button type="button" className="nb-hub-row" disabled={busy} onClick={() => open(e)}
                    title={e.type === 'directory' ? `Open the folder ${e.path}` : `Copy ${e.path} into this conversation`}>
              <Icon name={e.type === 'directory' ? 'folder' : e.type === 'notebook' ? 'notebook' : 'file'} size={15} />
              <span className="nb-hub-name">{e.name}</span>
              <span className="nb-hub-meta">{sizeText(e.size)}</span>
              {!compact && <span className="nb-hub-meta">{e.modified ? e.modified.replace('T', ' ').slice(0, 16) : ''}</span>}
            </button>
          </li>
        ))}
        {hub.listing && !hub.listing.entries.length && <li className="nb-hub-empty">This folder is empty.</li>}
        {!!hub.listing?.more && <li className="nb-hub-empty">and {hub.listing.more} more, not shown</li>}
      </ul>
    </section>
  );
}
