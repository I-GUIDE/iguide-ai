import { useCallback, useEffect, useState } from 'react';

import type { AgentConfig } from '../agentClient';
import { type Issue, type Notice, StoreRefused, ownersLine } from '../catalogue';
import { NotOpen } from './AskAccess';
import { OwnerButtons, ReportButton, TakeDownButton } from './CatalogueButtons';
import { ItemActions } from './ItemActions';
import { Issues, ItemDetail } from './ItemDetail';
import { RUNNER_LABEL, openSettings } from './PluginSettings';
import { matches, skillTexts } from '../toolFilter';
import { SegmentedControl } from './SegmentedControl';
import {
  type GithubPreview, type SkillListing, type SkillView, checkGithub, createSkill, deleteSkill, getSkill, importGithub,
  installSkill, listSkills, markNoticesRead, openSharedSkill, previewGithub, shareSkill, skillExportUrl, skillShareUrl,
  uninstallSkill, setSkillOn, setSkillRunsOn, unshareSkill, updateFromGithub,
} from '../skills';

// Skills in the Tools tab (architecture stage 115). Installed shows the user's own skills and
// the ones they installed; Market shows the versions of others' that a moderator approved (stage
// 367). Listed is not installed: a skill reaches the user's agent only from Installed, pinned to
// the version they installed. The rules are the server's (agent_runtime/user_skills.py); this
// draws what it says and asks it to act.

type Where = 'installed' | 'market';

interface Props {
  cfg: AgentConfig;
  live: boolean;
  where: Where;
  /** The Tools tab's filter (stage 193.13); empty shows everything. */
  query?: string;
  /** A share token from the page's address, opened once. */
  sharedToken?: string | null;
  onSharedTokenUsed?: () => void;
  /** Told what the server listed, each time. */
  onListing?: (l: SkillListing) => void;
}

const short = (v?: string | null) => (v ? v.slice(0, 7) : '');

function GradeBadge({ v }: { v?: { grade?: number | null; view_only?: boolean } }) {
  const g = v?.grade;
  // Only a view: a page the host cannot run, so there was no test to pass.
  if (v?.view_only) return <span className="plugin-kind grade-3" title="A view is a page the host does not run, so it has no tests. Open it to see whether it works.">not tested: a view</span>;
  const text = g === 1 ? 'reproduces its source' : g === 2 ? 'passes its tests' : g === 3 ? 'runs; checks no value' : 'not verified';
  return <span className={`plugin-kind grade-${g ?? 'none'}`} title="What the host found when it ran the plugin's own tests in the sandbox">{text}</span>;
}

function SkillRow({ skill, cfg, onChanged, open, onToggle, where, subagentsOff, canModerate, canShare }: {
  skill: SkillView; cfg: AgentConfig; onChanged: (note?: string) => void;
  open: boolean; onToggle: () => void; where: Where; subagentsOff?: boolean; canModerate?: boolean; canShare: boolean;
}) {
  const [detail, setDetail] = useState<SkillView | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  useEffect(() => {
    if (!open || detail) return;
    getSkill(cfg, skill.id).then(setDetail).catch((e) => setNote(String(e?.message || e)));
  }, [open, detail, cfg, skill.id]);

  const attempt = async (run: () => Promise<void>) => {
    setBusy(true); setNote('');
    try { await run(); } catch (e: any) { setNote(String(e?.message || e)); }
    finally { setBusy(false); }
  };
  const act = (run: () => Promise<unknown>, done?: string) => attempt(async () => { await run(); onChanged(done); });

  const copyLink = () => attempt(async () => {
    const url = skillShareUrl(await shareSkill(cfg, skill.id));
    try { await navigator.clipboard.writeText(url); setNote(`Link copied: ${url}`); }
    catch { setNote(`Share this link: ${url}`); }
    onChanged();
  });
  const line = skill.mine ? ownersLine(skill, { share: canShare, moderate: !!canModerate }) : null;

  return (
    <li className={`plugin-row skill-row${skill.takenDown || (skill.installed && skill.on === false) ? ' is-off' : ''}`}>
      <div className="plugin-head">
        <code className="plugin-id">{skill.name}</code>
        {skill.kind === 'agent' && <span className="plugin-state skill-tool" title={`A subagent definition: a helper the agent can hand reading or searching to. It may use ${skill.agent?.tools ? skill.agent.tools.join(', ') || 'no tools' : 'every tool the turn has'}, within the turn's own tools.`}>subagent</span>}
        {skill.kind === 'agent' && subagentsOff && <span className="plugin-state is-off" title="This deployment has subagents switched off (AGENT_SUBAGENTS), so the definition is kept but not used">not in use here</span>}
        {skill.kind === 'plugin' && skill.tool && <span className="plugin-state skill-tool" title={skill.runsOn && skill.runsOn !== 'sandbox'
          ? `Tool ${skill.tool}; you chose to run it on ${RUNNER_LABEL[skill.runsOn] || skill.runsOn}, as you, with that server's files and network`
          : `Tool ${skill.tool}; its code runs only in the sandbox`}>tool</span>}
        {skill.hooks?.before_tool && <span className="plugin-state skill-tool" title={`Asked before every call to ${skill.hooks.before_tool.tools?.join(', ')}; it can allow, ask you, or refuse. It runs only in the sandbox`}>guard</span>}
        {skill.hooks?.answer_check && <span className="plugin-state skill-tool" title="Reads each finished answer and can send it back once for a fix. It runs only in the sandbox">check</span>}
        {skill.agents?.length ? <span className="plugin-state skill-tool" title={`Carries ${skill.agents.length} subagent definition${skill.agents.length > 1 ? 's' : ''}, used in your turns while it is installed and on`}>subagents</span> : null}
        {skill.skills?.length ? <span className="plugin-state skill-tool" title={`Carries ${skill.skills.length} skill${skill.skills.length > 1 ? 's' : ''}, offered in your turns while it is installed and on`}>skills</span> : null}
        {skill.view && <span className="plugin-state skill-tool" title={`A page of its author's, shown in a frame that has no network and no access to this app. It may: ${skill.view.capabilities.map((c) => c.allows).join('; ') || 'only show what is written in it'}.`}>view</span>}
        {skill.draft && <span className="plugin-state skill-update" title="Submitted by create mode; read it, then install it">draft</span>}
        {skill.kind === 'plugin' && <GradeBadge v={skill.verification} />}
        {line ? <span className={`plugin-kind skill-vis is-${line.chip.replace(/ /g, '-')}`}>{line.chip}</span>
          : <span className="plugin-kind">by {skill.author}</span>}
        {skill.reviewed === false && <span className="plugin-state skill-update" title={skill.visibility === 'public' ? 'It was listed before moderators read every version, and none has read this one yet' : 'No moderator has read this version. Whoever sent you the link made it theirs to share'}>not reviewed</span>}
        {/* Installed rows say on or off with their switch (stage 185); the chip is for the Market. */}
        {skill.installed && where !== 'installed' && <span className="plugin-state is-on">installed</span>}
        {skill.updateAvailable && <span className="plugin-state skill-update">update</span>}
        <span className="plugin-count" title={`version ${skill.version}`}>v{short(skill.installedVersion || skill.version)}</span>
      </div>
      <div className="plugin-about">{skill.description}</div>
      {skill.hooks?.before_tool?.tools?.length ? (
        <div className="plugin-when">guards {skill.hooks.before_tool.tools.map((t) => <code key={t}>{t}</code>).reduce((a: any, b: any) => [a, ', ', b] as any)}</div>
      ) : null}
      {skill.agents?.length || skill.skills?.length ? (
        <div className="plugin-when">
          carries {[...(skill.agents || []).map((a) => ({ ...a, kind: 'subagent' })), ...(skill.skills || []).map((x) => ({ ...x, kind: 'skill' }))]
            .map((d) => <span key={`${d.kind}:${d.name}`} title={d.description}>{d.kind} <code>{d.name}</code></span>)
            .reduce((a: any, b: any) => [a, ', ', b] as any)}
        </div>
      ) : null}
      {skill.source?.kind === 'github' && skill.source.url && (
        <div className="plugin-when">
          from <a href={skill.source.url} target="_blank" rel="noreferrer">
            {skill.source.repo}{skill.source.path ? `/${skill.source.path}` : ''} @ {short(skill.source.commit)}
          </a>{skill.source.license ? ` · ${skill.source.license}` : ' · no licence'}
        </div>
      )}
      {line?.says && <div className="plugin-when">{line.says}</div>}
      {skill.problem && <div className="plugin-when">Not in your turns: {skill.problem}.</div>}
      {skill.stopped && (
        <div className="plugin-when">A moderator took down the version you installed, so it is not in your turns.{skill.updateAvailable && ' Update it to have the one they approved since.'}</div>
      )}
      {skill.installedAs && <div className="plugin-when">The version you installed is called <code>{skill.installedAs}</code>.</div>}
      {skill.view && skill.shareToken && !(skill.listing?.listed && skill.listing.current) && (
        <div className="plugin-when">Whoever has your link can use its tool. Its view opens for them once a moderator approves this version.</div>
      )}
      {skill.view?.held && (
        <div className="plugin-when">Its view opens once a moderator approves the version you installed. Its tool works meanwhile.</div>
      )}
      <div className="skill-actions">
        <button type="button" className="demoback" aria-expanded={open} onClick={onToggle}>
          {open ? 'Close' : 'Read it'}
        </button>
        {(skill.installed || skill.mine) && (
          <button type="button" className="demoback" aria-label={`Settings for ${skill.name}`}
                  onClick={() => openSettings({ kind: 'skill', id: skill.id })}>Settings</button>
        )}
        {!skill.installed && (
          <button type="button" className="demoback" disabled={busy}
                  onClick={() => act(() => installSkill(cfg, skill.id), `Installed ${skill.name}.`)}>Install</button>
        )}
        {skill.updateAvailable && (
          <button type="button" className="demoback" disabled={busy}
                  title={`Move from version ${short(skill.installedVersion)} to ${short(skill.version)}`}
                  onClick={() => act(() => installSkill(cfg, skill.id), `${skill.name} updated.`)}>Update</button>
        )}
        {skill.installed && where === 'installed' && (
          <label className="tool-switch" title={skill.on === false ? 'Left out of your turns' : 'Part of your turns'}>
            <input type="checkbox" role="switch" checked={skill.on !== false} disabled={busy}
                   aria-label={`${skill.name} on for me`}
                   onChange={(e) => { const on = e.target.checked;
                     void act(() => setSkillOn(cfg, skill.id, on), `${skill.name} is ${on ? 'on' : 'off'} for your turns.`); }} />
            <span>{skill.on === false ? 'Off for me' : 'On for me'}</span>
          </label>
        )}
        {/* Where the user's own tool plugin runs (stage 193.11): the sandbox, or a place the agent
            offers for them now, such as their JupyterHub server. Someone else's stays in the sandbox. */}
        {skill.installed && where === 'installed' && skill.tool && (skill.runsOnChoices || [])
          .filter((r) => r !== 'sandbox').map((r) => (
          <label key={r} className="tool-switch"
                 title={`On: its calls run on ${RUNNER_LABEL[r] || r}, as you, with that server's packages, files and network. Off: in the sandbox, which reaches at most the hosts it declared.`}>
            <input type="checkbox" role="switch" checked={skill.runsOn === r} disabled={busy}
                   aria-label={`Run ${skill.name} on ${RUNNER_LABEL[r] || r}`}
                   onChange={(e) => { const to = e.target.checked ? r : 'sandbox';
                     void act(() => setSkillRunsOn(cfg, skill.id, to),
                              `${skill.name} runs ${to === 'sandbox' ? 'in the sandbox' : `on ${RUNNER_LABEL[r] || r}`}.`); }} />
            <span>{`Runs on ${RUNNER_LABEL[r] || r}`}</span>
          </label>
        ))}
        {skill.installed && where === 'installed' && (
          <button type="button" className="demoback" disabled={busy}
                  onClick={() => act(() => uninstallSkill(cfg, skill.id), `Uninstalled ${skill.name}.`)}>Uninstall</button>
        )}
        {/* Its view: once it is installed, or, for its author, before (a preview, stage 167). */}
        <ItemActions item={skill} busy={busy} attempt={attempt} />
        {!skill.mine && (
          <ReportButton cfg={cfg} id={skill.id} name={skill.name} reported={skill.reportedByMe} busy={busy} onDone={onChanged} />
        )}
        {skill.mine && skill.source?.kind === 'github' && (
          <button type="button" className="demoback" disabled={busy} onClick={() => attempt(async () => {
            const c = await checkGithub(cfg, skill.id);
            if (!c.changed) setNote(c.note || `Up to date with ${skill.source?.repo} @ ${short(c.latest)}.`);
            else if (window.confirm(`${skill.source?.repo} has a newer version at ${short(c.latest)}. `
              + 'Take it as a new version? People who installed this skill keep theirs until they update.')) {
              await updateFromGithub(cfg, skill.id);
              onChanged(`${skill.name} now matches ${short(c.latest)}.`);
            } else setNote(`A newer version is at ${short(c.latest)}; nothing was changed.`);
          })}>Check for updates</button>
        )}
        {skill.mine && (
          <>
            {canShare && !skill.takenDown && <button type="button" className="demoback" disabled={busy} onClick={copyLink}>Copy link</button>}
            {skill.shareToken && (
              <button type="button" className="demoback" disabled={busy}
                      onClick={() => act(() => unshareSkill(cfg, skill.id), 'Link revoked.')}>Revoke link</button>
            )}
            <OwnerButtons cfg={cfg} id={skill.id} name={skill.name} line={line!} busy={busy}
                          act={(run) => void attempt(async () => onChanged(await run()))} />
            <a className="demoback" href={skillExportUrl(cfg, skill.id)} download>Download</a>
            <button type="button" className="demoback danger" disabled={busy}
                    onClick={() => {
                      if (window.confirm(`Delete ${skill.name}? Everyone who installed it loses it.`)) {
                        act(() => deleteSkill(cfg, skill.id), `Deleted ${skill.name}.`);
                      }
                    }}>Delete</button>
          </>
        )}
      </div>
      {note && <div className="plugin-when skill-note" role="status">{note}</div>}
      {open && (
        <div className="skill-detail">
          {!detail ? <p className="plugin-when">Loading…</p> : <ItemDetail detail={detail} cfg={cfg} />}
          {detail && canModerate && !skill.mine && skill.visibility === 'public' && (
            <div className="skill-actions">
              <TakeDownButton cfg={cfg} id={skill.id} name={skill.name} busy={busy} onDone={onChanged} />
            </div>
          )}
        </div>
      )}
    </li>
  );
}

/** An owner's notices (stage 291): what a moderator decided about their items, workflows too. Read with
 *  the listing. */
function Notices({ cfg, notices, onChanged }: { cfg: AgentConfig; notices: Notice[]; onChanged: (note?: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (!notices.length) return null;
  const read = async (ids?: string[]) => {
    setBusy(true); setError('');
    try { await markNoticesRead(cfg, ids); onChanged(); } catch (e: any) { setError(String(e?.message || e)); }
    finally { setBusy(false); }
  };
  return (
    <div className="skill-notices" role="status" aria-label="Notices">
      <p className="plugintally">
        {notices.length} notice{notices.length === 1 ? '' : 's'}
        {notices.length > 1 && <button type="button" className="demoback" disabled={busy} onClick={() => read()}>Mark all read</button>}
      </p>
      <ul className="skill-issues">
        {notices.map((n) => (
          <li key={n.id} className={['taken_down', 'sent_back'].includes(n.kind) ? 'is-warning' : ''}>
            {n.text}{n.reason && ` They wrote: “${n.reason}”`} ({n.at.slice(0, 10)}){' '}
            <button type="button" className="demoback" disabled={busy} onClick={() => read([n.id])}>Got it</button>
          </li>
        ))}
      </ul>
      {error && <p className="skill-error" role="alert">{error}</p>}
    </div>
  );
}

function FromGithub({ cfg, onAdded }: { cfg: AgentConfig; onAdded: (note: string) => void }) {
  const [url, setUrl] = useState('');
  const [ref, setRef] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [found, setFound] = useState<GithubPreview | null>(null);

  const look = async () => {
    setBusy(true); setError(''); setFound(null);
    try { setFound(await previewGithub(cfg, url.trim(), ref.trim())); }
    catch (e: any) { setError(String(e?.message || e)); }
    finally { setBusy(false); }
  };
  const take = async (path: string) => {
    setBusy(true); setError('');
    try {
      const made = await importGithub(cfg, url.trim(), path, ref.trim());
      onAdded(`Added ${made.name} from ${made.source?.repo} @ ${short(made.source?.commit)}. `
        + 'It stays at that commit until you check for updates.');
    } catch (e: any) { setError(String(e?.message || e)); }
    finally { setBusy(false); }
  };
  return (
    <div className="skill-github">
      <input type="text" placeholder="github.com/owner/repo, or a link to the skill's folder"
             value={url} onChange={(e) => { setUrl(e.target.value); setFound(null); }} />
      <input type="text" placeholder="Branch, tag or commit (optional)" value={ref}
             onChange={(e) => { setRef(e.target.value); setFound(null); }} />
      <div className="skill-actions">
        <button type="button" className="demoback" disabled={busy || !url.trim()} onClick={look}>
          {busy && !found ? 'Looking…' : 'Find skills'}
        </button>
      </div>
      {error && <p className="skill-error" role="alert">{error}</p>}
      {found && (
        <>
          <p className="plugin-when">
            {found.repo} @ {short(found.commit)} · {found.license || 'no licence for the whole repository'}
            {' · '}{found.skills.length} skill{found.skills.length === 1 ? '' : 's'} found
          </p>
          <ul className="plugin-rows">
            {found.skills.map((s) => (
              <li key={s.path} className={`plugin-row${s.ok ? '' : ' is-off'}`}>
                <div className="plugin-head"><code className="plugin-id">{s.name || s.path}</code>
                  <span className="plugin-kind">{s.path}</span></div>
                {s.description && <div className="plugin-about">{s.description}</div>}
                <div className="plugin-when">
                  {s.shareable
                    ? `Licence: ${s.license}`
                    : `${s.license ? `Licence: ${s.license}${s.license_file ? ` (${s.license_file})` : ''}. ` : 'No licence. '}Not one the host recognises as open: usable privately, not shareable.`}
                </div>
                <Issues issues={s.issues} />
                {s.ok && (
                  <div className="skill-actions">
                    <button type="button" className="demoback" disabled={busy} onClick={() => take(s.path)}>Add this skill</button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function AddSkill({ cfg, canShare, onAdded }: { cfg: AgentConfig; canShare: boolean; onAdded: (note: string) => void }) {
  const [open, setOpen] = useState(false);
  const [from, setFrom] = useState<'file' | 'github'>('file');
  const [text, setText] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [issues, setIssues] = useState<Issue[]>([]);
  // The pasted text is a subagent definition (AGENT.md, stage 130), not a SKILL.md.
  const [asAgent, setAsAgent] = useState(false);

  if (!open) {
    return <button type="button" className="demoback skill-add" onClick={() => setOpen(true)}>Add a skill</button>;
  }
  const submit = async () => {
    setBusy(true); setError(''); setIssues([]);
    try {
      const made = await createSkill(cfg, file || text, asAgent && !file);
      setOpen(false); setText(''); setFile(null);
      onAdded(`Added ${made.name}. It is installed for you, and ${canShare ? 'private until you share it' : 'only you see it'}.`);
    } catch (e: any) {
      setError(String(e?.message || e));
      if (e instanceof StoreRefused) setIssues(e.issues);
    } finally { setBusy(false); }
  };
  const close = () => { setOpen(false); setError(''); setIssues([]); };
  return (
    <div className="skill-form">
      <p className="plugin-when">
        A skill is a folder with a <code>SKILL.md</code> (the Agent Skills format other agents
        use). Upload the folder as a zip, paste just its <code>SKILL.md</code>, or fetch it from a
        public GitHub repository.
      </p>
      <SegmentedControl className="sub skill-from" label="Where the skill comes from" value={from} onChange={setFrom}
        items={[{ id: 'file', label: 'Zip or SKILL.md' }, { id: 'github', label: 'From GitHub' }]} />
      {from === 'github' ? (
        <>
          <FromGithub cfg={cfg} onAdded={(m) => { close(); onAdded(m); }} />
          <div className="skill-actions">
            <button type="button" className="demoback" onClick={close}>Cancel</button>
          </div>
        </>
      ) : (<>
      <label className="skill-file">
        Zip file <input type="file" accept=".zip,application/zip"
                        onChange={(e) => setFile(e.target.files?.[0] || null)} />
      </label>
      <label className="tool-switch" title="A subagent is a helper with its own context that the agent can hand reading or searching to. Its definition is one file: a name, a description, optionally the tools it may use, then its instructions.">
        <input type="checkbox" checked={asAgent} disabled={!!file} onChange={(e) => setAsAgent(e.target.checked)} />
        <span>The pasted text defines a subagent</span>
      </label>
      <textarea rows={8} placeholder={asAgent
                  ? '---\nname: my-reader\ndescription: When the agent should hand work to it.\ntools: web_search, web_fetch\n---\n\nHow it works, and what its report holds…'
                  : '---\nname: my-skill\ndescription: What it does and when to use it.\n---\n\nSteps…'}
                value={text} disabled={!!file} onChange={(e) => setText(e.target.value)} />
      {error && <p className="skill-error" role="alert">{error}</p>}
      <Issues issues={issues} />
      <div className="skill-actions">
        <button type="button" className="demoback" disabled={busy || (!file && !text.trim())} onClick={submit}>
          {busy ? 'Checking…' : 'Add'}
        </button>
        <button type="button" className="demoback" onClick={() => setOpen(false)}>Cancel</button>
      </div>
      </>)}
    </div>
  );
}

export function SkillsSection({ cfg, live, where, sharedToken, onSharedTokenUsed, onListing, query = '' }: Props) {
  const [listing, setListing] = useState<SkillListing | null | undefined>(undefined);
  const [openId, setOpenId] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const [shared, setShared] = useState<SkillView | null>(null);

  const refresh = useCallback((msg?: string) => {
    if (msg !== undefined) setNote(msg);
    if (!live) { setListing(null); return; }
    listSkills(cfg).then((l) => { setListing(l); if (l) onListing?.(l); });
  }, [cfg, live, onListing]);

  useEffect(() => { refresh(); }, [refresh, where]);

  useEffect(() => {
    if (!sharedToken || !live) return;
    openSharedSkill(cfg, sharedToken)
      .then((s) => { setShared(s); setOpenId(s.id); refresh(); })
      .catch((e) => setNote(`That skill link did not open: ${e?.message || e}`))
      .finally(() => onSharedTokenUsed?.());
  }, [sharedToken, live, cfg, refresh, onSharedTokenUsed]);

  if (!live) {
    return <p className="pluginempty">Skills are kept on the agent; connect to a live agent to see them.</p>;
  }
  if (listing === undefined) return <p className="pluginempty">Loading skills…</p>;
  if (listing === null) {
    return (
      <p className="pluginempty">The skill list could not be read from the agent.
        <button type="button" className="demoback" onClick={() => refresh()}>Try again</button></p>
    );
  }
  const canShare = listing.canShare !== false;
  const refused = listing.notOpen ?? {};
  const kept = listing.mine.length + listing.installed.length;
  const row = (s: SkillView) => (
    <SkillRow key={s.id} skill={s} cfg={cfg} where={where} onChanged={refresh} canShare={canShare}
              subagentsOff={listing.subagentsEnabled === false} canModerate={listing.canModerate}
              open={openId === s.id} onToggle={() => setOpenId(openId === s.id ? null : s.id)} />
  );
  const keep = (list: SkillView[]) => list.filter((x) => matches(query, skillTexts(x)));
  const market = keep(listing.market);
  if (where === 'market') {
    return (
      <>
        {note && <p className="plugin-when skill-note" role="status">{note}</p>}
        {listing.market.length && !market.length ? <p className="pluginempty">Nothing listed matches “{query.trim()}”.</p>
          : listing.market.length ? <ul className="plugin-rows">{market.map(row)}</ul> : (
          <div className="pluginempty">
            <p><strong>No shared skills yet.</strong></p>
            <p>What people list for everyone appears here, once a moderator approved it, to read in full
              and install. Installing one adds it to your agent only, at the version you installed.</p>
          </div>
        )}
        <p className="plugin-foot">Skills and tools people listed for everyone. A moderator read and approved each version you see here{market.some((s) => s.reviewed === false) ? ', but for one that says “not reviewed”' : ''}, and the host ran the tests of each tool.</p>
      </>
    );
  }
  const linked = shared && !shared.mine && !shared.installed
    && !listing.installed.some((s) => s.id === shared.id) ? shared : null;
  return (
    <>
      {note && <p className="plugin-when skill-note" role="status">{note}</p>}
      <Notices cfg={cfg} notices={listing.notices || []} onChanged={refresh} />
      {linked && (
        <>
          <p className="plugintally">Shared with you by link</p>
          <ul className="plugin-rows">{row(linked)}</ul>
        </>
      )}
      {(listing.canCreate || kept > 0) && (
        <p className="plugintally">
          {listing.mine.length} of yours{canShare || listing.installed.length ? ` · ${listing.installed.length} installed from others` : ''}
        </p>
      )}
      {listing.canCreate
        ? <AddSkill cfg={cfg} canShare={canShare} onAdded={(m) => refresh(m)} />
        : refused.create ? <NotOpen cfg={cfg} right="create" refusal={refused.create} asked={listing.asked} onAsked={() => refresh()} />
          : <p className="plugin-when">Sign in to keep your own skills.</p>}
      {/* Nothing about sharing to someone who has nothing to share. */}
      {listing.mine.length > 0 && refused.share && (
        <NotOpen cfg={cfg} right="share" refusal={refused.share} asked={listing.asked} onAsked={() => refresh()} />
      )}
      {kept > 0 && (() => {
        const shown = keep([...listing.mine, ...listing.installed]);
        return shown.length ? <ul className="plugin-rows">{shown.map(row)}</ul>
          : <p className="pluginempty">None of your skills or tools match “{query.trim()}”.</p>;
      })()}
      {!!listing.lost?.length && (
        <ul className="plugin-rows" aria-label="Not in your turns any more">
          {listing.lost.filter((x) => matches(query, [x.name])).map((x) => (
            <li key={x.id} className="plugin-row is-off">
              <div className="plugin-head"><code className="plugin-id">{x.name}</code></div>
              <div className="plugin-when">{x.takenDown ? 'A moderator took it down' : 'It is not shared any more'}, so it is not in your turns.</div>
              <div className="skill-actions">
                <button type="button" className="demoback" title="Take it off this list"
                        onClick={() => uninstallSkill(cfg, x.id).then(() => refresh(''), (e) => setNote(String(e?.message || e)))}>Remove</button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
