// The JupyterHub browser (architecture stages 193.4 to 193.6): the folders of the user's hub home,
// in the left panel's Hub section, in the notebook pane and under Tools.
//
// Reading: a folder lists quietly; a file is copied into the conversation (under hub/), a notebook
// then opening in its own tab. Writing (193.6): a new folder or notebook, a file from this
// conversation sent to the hub, and on each row rename or move, duplicate, delete, and a restore
// point to save or revert to. Every button is one the platform_jupyter plugin's panel declares;
// an overwrite, a delete or a revert asks first (the plugin's guard).
import { useEffect, useState } from 'react';
import { fetchAgentFile } from '../../agentClient';
import { useShell } from '../../shell/ShellContext';
import { useStore } from '../../shell/store';
import { actionControl, badName, baseName, crumbs, folderOf, joinPath, rowActions, sizeText,
         type HubEntry, type RowAction } from './hub';
import { Icon } from './icons';
import { copyText, menuHandlers, type MenuEntry } from '../../contextMenu';
import { hubWrite, listHub, nbStore, openFromHub, sendableFiles, showHub } from './store';

async function download(shell: ReturnType<typeof useShell>, url: string, name: string) {
  const res = await fetchAgentFile(shell.resolveUrl(url), shell.agentConfig());
  if (!res.ok) return;
  const a = document.createElement('a');
  a.href = URL.createObjectURL(await res.blob());
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/** A name typed in place: Enter commits, Escape cancels, a bad name says why. */
function NameInput({ initial, label, onDone }: { initial: string; label: string; onDone(name: string | null): void }) {
  const [v, setV] = useState(initial);
  const why = v === initial && initial ? null : badName(v);
  return (
    <span className="nb-hub-input">
      <input autoFocus value={v} aria-label={label} onChange={(e) => setV(e.target.value)}
             onFocus={(e) => { const dot = initial.lastIndexOf('.'); e.target.setSelectionRange(0, dot > 0 ? dot : initial.length); }}
             onKeyDown={(e) => {
               if (e.key === 'Enter') { e.preventDefault(); if (!badName(v)) onDone(v.trim()); }
               else if (e.key === 'Escape') { e.stopPropagation(); onDone(null); }
             }} />
      {why && v !== '' && <span className="nb-hub-why">{why}</span>}
    </span>
  );
}

export function HubBrowser({ closable = true, compact = false }: { closable?: boolean; compact?: boolean }) {
  const shell = useShell();
  const hub = useStore(nbStore, (s) => s.hub);
  const busy = !!hub.working || shell.busy;
  const nowhere = busy || !hub.listing;                          // no folder is open to put something in
  const [menu, setMenu] = useState<string | null>(null);        // the row whose menu is open
  const [renaming, setRenaming] = useState<string | null>(null);
  const [making, setMaking] = useState(false);                   // a new folder's name is being typed
  const [picking, setPicking] = useState(false);                 // choosing a conversation file to send
  useEffect(() => { if (!hub.listing && !hub.working) void listHub(shell, ''); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const here = hub.listing?.path ?? '';
  const f = hub.fetched;
  // The working directory's files, asked when the picker opens: the page's own list of
  // conversation files holds only what answers reported (it missed a run's CSV).
  const [files, setFiles] = useState<{ path: string; size: number }[] | null>(null);
  useEffect(() => { if (picking) { setFiles(null); void sendableFiles(shell).then(setFiles); } }, [picking]); // eslint-disable-line react-hooks/exhaustive-deps

  const act = async (a: RowAction, e: HubEntry) => {
    setMenu(null);
    if (a === 'open') { if (e.type === 'directory') void listHub(shell, e.path); else void openFromHub(shell, e.path); return; }
    if (a === 'rename') { setRenaming(e.path); return; }
    const { label, values } = actionControl(a, e);
    const line = { duplicate: `Duplicate ${e.path} on JupyterHub`, delete: `Delete ${e.path} from JupyterHub`,
                   checkpoint: `Save a restore point of ${e.path} on JupyterHub`,
                   restore: `Revert ${e.path} on JupyterHub to its restore point` }[a];
    await hubWrite(shell, label, values, line);
  };
  const rename = async (e: HubEntry, name: string | null) => {
    setRenaming(null);
    if (!name || name === e.name) return;
    // A name with a folder in it is not allowed (badName); moving is renaming into another
    // folder, which the agent can do, or Rename's `to` with a path.
    const to = joinPath(folderOf(e.path), name);
    await hubWrite(shell, 'Rename', { path: e.path, to }, `Rename ${e.path} to ${to} on JupyterHub`);
  };
  const mkdir = async (name: string | null) => {
    setMaking(false);
    if (!name) return;
    await hubWrite(shell, 'New folder', { path: joinPath(here, name) }, `Make the folder ${joinPath(here, name)} on JupyterHub`);
  };
  const send = async (source: string) => {
    setPicking(false);
    const to = joinPath(here, baseName(source));
    await hubWrite(shell, 'Save to hub', { source, to }, `Send ${source} to ${to} on JupyterHub`);
  };

  // Right-click (stage 327): a row gets its ⋯ menu's items; the folder itself, what the toolbar does.
  const busyWhy = busy ? 'Wait for the hub to finish' : undefined;
  const rowMenu = (e: HubEntry) => (): MenuEntry[] => [
    ...rowActions(e).map((a) => ({ label: a.label, danger: a.key === 'delete', disabled: busyWhy,
                                   run: () => void act(a.key, e) })),
    'sep',
    { label: 'Copy the path', run: () => void copyText(e.path) },
  ];
  const folderMenu = (): MenuEntry[] => [
    { label: 'New folder', disabled: busyWhy, run: () => setMaking(true) },
    { label: 'New notebook', disabled: busyWhy,
      run: () => void hubWrite(shell, 'New notebook', { path: here }, `New notebook in ${here || 'the hub home'}`) },
    { label: 'Send a file of this conversation here', disabled: busyWhy, run: () => setPicking(true) },
    'sep',
    { label: 'Refresh', disabled: busyWhy, run: () => void listHub(shell, here) },
    ...(here ? [{ label: 'Up one folder', disabled: busyWhy, run: () => void listHub(shell, folderOf(here)) }] : []),
    ...(hub.listing?.lab ? [{ label: 'Open in JupyterLab', run: () => { window.open(hub.listing!.lab!, '_blank', 'noopener,noreferrer'); } }] : []),
    { label: 'Copy the folder\'s path', run: () => void copyText(here || '/') },
  ];

  return (
    <section className={`nb-hub${compact ? ' compact' : ''}`} aria-label="Your JupyterHub home"
             {...menuHandlers(`Folder ${here || 'home'} on JupyterHub`, folderMenu)}>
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
        <span className="viewpane-from">{compact ? '' : hub.working || ''}</span>
        {hub.listing?.lab && (
          <a className="nb-ibtn" href={hub.listing.lab} target="_blank" rel="noopener noreferrer"
             title="Open this folder in JupyterLab, in a new tab (a terminal is there: File, New, Terminal)" aria-label="Open this folder in JupyterLab">
            <Icon name="external" size={16} /></a>
        )}
        {closable && (
          <button type="button" className="nb-ibtn" title="Hide the hub" aria-label="Hide the hub"
                  onClick={() => showHub(false)}><Icon name="close" size={16} /></button>
        )}
      </div>
      <div className="nb-hub-tools" role="toolbar" aria-label="In this folder">
        <button type="button" className="nb-ibtn" disabled={nowhere} title="New folder here" aria-label="New folder"
                onClick={() => setMaking(true)}><Icon name="folderPlus" size={16} /></button>
        <button type="button" className="nb-ibtn" disabled={nowhere} title="New notebook here" aria-label="New notebook"
                onClick={() => void hubWrite(shell, 'New notebook', { path: here }, `New notebook in ${here || 'the hub home'}`)}>
          <Icon name="filePlus" size={16} /></button>
        <button type="button" className={`nb-ibtn${picking ? ' on' : ''}`} disabled={nowhere} aria-pressed={picking}
                title="Send a file of this conversation here" aria-label="Send a file of this conversation here"
                onClick={() => setPicking(!picking)}><Icon name="upload" size={16} /></button>
        {compact && hub.working && <span className="nb-hub-why">{hub.working}</span>}
      </div>
      {picking && (
        <ul className="nb-hub-pick" aria-label="This conversation's files">
          {files === null ? <li className="nb-hub-empty">Looking…</li>
            : files.length ? files.map((x) => (
              <li key={x.path}><button type="button" className="nb-hub-row" disabled={busy} onClick={() => void send(x.path)}
                                       title={`Send ${x.path} to ${joinPath(here, baseName(x.path))}`}>
                <Icon name={x.path.endsWith('.ipynb') ? 'notebook' : 'file'} size={15} />
                <span className="nb-hub-name">{x.path}</span>
                <span className="nb-hub-meta">{sizeText(x.size)}</span></button></li>
            )) : <li className="nb-hub-empty">This conversation's working directory has no files yet.</li>}
        </ul>
      )}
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
        {making && (
          <li className="nb-hub-row editing"><Icon name="folder" size={15} />
            <NameInput initial="" label="New folder's name" onDone={(n) => void mkdir(n)} /></li>
        )}
        {(hub.listing?.entries || []).map((e) => (
          <li key={e.path} className="nb-hub-item" {...menuHandlers(e.name, rowMenu(e))}>
            {renaming === e.path ? (
              <span className="nb-hub-row editing">
                <Icon name={e.type === 'directory' ? 'folder' : e.type === 'notebook' ? 'notebook' : 'file'} size={15} />
                <NameInput initial={e.name} label={`New name for ${e.name}`} onDone={(n) => void rename(e, n)} />
              </span>
            ) : (
              <button type="button" className="nb-hub-row" disabled={busy} onClick={() => void act('open', e)}
                      title={e.type === 'directory' ? `Open the folder ${e.path}` : `Copy ${e.path} into this conversation`}>
                <Icon name={e.type === 'directory' ? 'folder' : e.type === 'notebook' ? 'notebook' : 'file'} size={15} />
                <span className="nb-hub-name">{e.name}</span>
                <span className="nb-hub-meta">{sizeText(e.size)}</span>
                {!compact && <span className="nb-hub-meta">{e.modified ? e.modified.replace('T', ' ').slice(0, 16) : ''}</span>}
              </button>
            )}
            <button type="button" className="nb-ibtn nb-hub-more" disabled={busy} aria-haspopup="menu" aria-expanded={menu === e.path}
                    aria-label={`More for ${e.name}`} title={`More for ${e.name}`}
                    onClick={() => setMenu(menu === e.path ? null : e.path)}><Icon name="dots" size={15} /></button>
            {menu === e.path && (
              <ul className="nb-hub-menu" role="menu" aria-label={`For ${e.name}`}
                  onKeyDown={(k) => { if (k.key === 'Escape') setMenu(null); }}>
                {rowActions(e).map((a) => (
                  <li key={a.key} role="none"><button type="button" role="menuitem" className={a.key === 'delete' ? 'danger' : ''}
                                                      onClick={() => void act(a.key, e)}>{a.label}</button></li>
                ))}
              </ul>
            )}
          </li>
        ))}
        {hub.listing && !hub.listing.entries.length && !making && <li className="nb-hub-empty">This folder is empty.</li>}
        {!!hub.listing?.more && <li className="nb-hub-empty">and {hub.listing.more} more, not shown</li>}
      </ul>
    </section>
  );
}

