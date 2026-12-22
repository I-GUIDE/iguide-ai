import { useState } from 'react';

import { type AgentConfig, absoluteUrl } from '../agentClient';
import { type FileChange, type Issue, KIND_WORD, changeLines } from '../catalogue';
import { formatBytes } from '../demos';
import { type SkillView, getSkillFile } from '../skills';
import type { UserExample } from '../userExamples';
import { DiffLines } from './DiffLines';

// What an item holds, whole: read before installing one, and by a moderator before everyone sees it.

export function Issues({ issues }: { issues: Issue[] }) {
  if (!issues.length) return null;
  return (
    <ul className="skill-issues">
      {issues.map((i, n) => <li key={n} className={`is-${i.level}`}>{i.level}: {i.message}</li>)}
    </ul>
  );
}

/** One of its files, read when it is opened. */
function ItemFile({ item, file, cfg }: { item: SkillView; file: SkillView['files'][number]; cfg: AgentConfig }) {
  const [text, setText] = useState<string | null>(null);
  const read = () => {
    if (text === null) getSkillFile(cfg, item.id, file.path, item.version).then(setText).catch((e) => setText(String(e?.message || e)));
  };
  return (
    <details className="df-file" onToggle={(e) => { if (e.currentTarget.open) read(); }}>
      <summary><code>{file.path}</code><span className="muted">{formatBytes(file.bytes)}</span></summary>
      <pre className="skill-md">{text ?? 'Loading…'}</pre>
    </details>
  );
}

/** What differs from the version everyone sees. */
export function Changes({ changes }: { changes: FileChange[] }) {
  return (
    <div className="itemfiles">
      {changes.map((c) => (
        <details key={c.path} className="df-file" open={changes.length <= 6}>
          <summary><code>{c.path}</code>{c.change !== 'changed' && <span className={c.change === 'added' ? 'df-new' : 'df-del'}>{c.change === 'added' ? 'new' : 'removed'}</span>}</summary>
          <DiffLines lines={changeLines(c)} />
        </details>
      ))}
    </div>
  );
}

/** A skill, a tool or a subagent. */
export function ItemDetail({ detail, cfg }: { detail: SkillView; cfg: AgentConfig }) {
  // Shown whole below; the others open one by one.
  const shown = ['plugin.json', 'tests.json', 'SKILL.md', 'AGENT.md', detail.entry, detail.view?.entry];
  const others = detail.files.filter((f) => !shown.includes(f.path));
  return (
    <>
      <Issues issues={detail.issues || []} />
      <div className="plugin-when">
        {detail.files.length} file{detail.files.length === 1 ? '' : 's'}:{' '}
        {detail.files.map((f) => (f.language ? `${f.path} (${f.language})` : f.path)).join(', ')}
        {detail.license ? ` · licence ${detail.license}` : ''}
        {detail.compatibility ? ` · ${detail.compatibility}` : ''}
      </div>
      {detail.kind === 'plugin' ? (
        <>
          {/* What will run, whole: the manifest, the code, and the tests with what the host found. */}
          {detail.verification?.cases?.length ? (
            <ul className="skill-issues">
              {detail.verification.cases.map((c) => (
                <li key={c.name} className={c.ok ? 'is-ok' : 'is-error'}>{c.ok ? 'passed' : 'failed'}: {c.name}</li>
              ))}
            </ul>
          ) : null}
          {detail.verification?.reproduces?.claims?.length ? (
            <ul className="skill-issues">
              {detail.verification.reproduces.claims.map((c) => {
                const r = detail.verification!.reproduces!;
                const where = r.paper ? `its copy of the paper ${r.paper.slice(0, 12)}`
                  : `${c.path} of ${r.repo} at ${(r.commit || '').slice(0, 10)}`;
                return (
                  <li key={c.case} className="is-ok"
                      title={`The host read ${where} and found these words; the test "${c.case}" checks that number and passes.`}>
                    reproduces {r.paper ? 'the paper' : c.path}: “{c.quote}”
                  </li>
                );
              })}
            </ul>
          ) : null}
          {detail.verification?.not_reproduced ? (
            <div className="plugin-when" title="The host's label: it checked that no test claims a number the source reports.">{detail.verification.not_reproduced}</div>
          ) : null}
          {detail.verification?.reproduction_unchecked ? (
            <div className="plugin-when">A claim to reproduce its source was not checked: {detail.verification.reproduction_unchecked}</div>
          ) : null}
          {detail.provenance?.from ? (
            <div className="plugin-when" title="As its author declared it. The host verified the tests above, not this statement.">
              Made from {detail.provenance.from === 'conversation' ? 'a conversation' : `a ${detail.provenance.from}`}
              {detail.provenance.repo ? ` · ${detail.provenance.repo}` : ''}
              {detail.provenance.commit ? ` @ ${detail.provenance.commit.slice(0, 10)}` : ''}
              {detail.provenance.path ? ` · ${detail.provenance.path}` : ''}
              {detail.provenance.doi ? ` · doi ${detail.provenance.doi}` : ''}
              {detail.provenance.note ? `. ${detail.provenance.note}` : ''}
            </div>
          ) : null}
          {detail.network?.hosts.length ? (
            <>
              <div className="plugin-when">{detail.network.allows}</div>
              <ul className="skill-issues">
                {detail.network.hosts.map((h) => <li key={h} className="is-warning"><code>{h}</code></li>)}
              </ul>
            </>
          ) : null}
          {detail.view ? (
            <>
              <div className="plugin-when">
                Its view, “{detail.view.title}”, is a page its author wrote. It runs in a frame with no
                network and no access to this app or your sign-in. Installing lets it:
              </div>
              <ul className="skill-issues">
                {detail.view.capabilities.length
                  ? detail.view.capabilities.map((c) => <li key={c.id} className="is-warning">{c.allows} <code>{c.id}</code></li>)
                  : <li className="is-ok">nothing outside itself</li>}
              </ul>
            </>
          ) : null}
          <div className="plugin-when">plugin.json</div>
          <pre className="skill-md">{detail.pluginJson}</pre>
          {detail.entrySource ? <><div className="plugin-when">code</div><pre className="skill-md">{detail.entrySource}</pre></> : null}
          {detail.testsJson ? <><div className="plugin-when">tests.json</div><pre className="skill-md">{detail.testsJson}</pre></> : null}
          {detail.viewSource ? <><div className="plugin-when">the view's page ({detail.view?.entry})</div><pre className="skill-md">{detail.viewSource}</pre></> : null}
          {detail.skillMd ? <><div className="plugin-when">SKILL.md</div><pre className="skill-md">{detail.skillMd}</pre></> : null}
        </>
      ) : (
        /* The whole SKILL.md (or AGENT.md), because it is what the model will read once this is installed. */
        <pre className="skill-md">{detail.skillMd}</pre>
      )}
      {others.length > 0 && (
        <div className="itemfiles">
          <div className="plugin-when">{others.length === 1 ? 'Its other file' : 'Its other files'}</div>
          {others.map((f) => <ItemFile key={f.path} item={detail} file={f} cfg={cfg} />)}
        </div>
      )}
    </>
  );
}

/** A workflow: its questions in the order they are asked, its data, and what it needs. */
export function WorkflowDetail({ detail, cfg }: { detail: UserExample; cfg: AgentConfig }) {
  return (
    <>
      <div className="plugin-when">{[detail.category, ...detail.tags].join(' · ')}</div>
      <ol className="workflow-steps">
        {detail.steps.map((s, i) => <li key={i}><strong>{s.label}</strong><p>{s.prompt}</p></li>)}
      </ol>
      {detail.files.length > 0 && (
        <div className="plugin-when">
          Its data: {detail.files.map((f, i) => (
            <span key={f.name}>{i ? ', ' : ''}<a href={absoluteUrl(f.url, cfg)} download={f.name}>{f.name}</a> ({formatBytes(f.bytes)})</span>
          ))}
        </div>
      )}
      {!!detail.plugins?.length && (
        <div className="plugin-when">
          It needs: {detail.plugins.map((x, i) => (
            <span key={x.id}>{i ? ', ' : ''}{x.available ? <><code>{x.name}</code> ({KIND_WORD[x.kind || 'skill']})</> : 'one that is not shared with you'}</span>
          ))}
        </div>
      )}
    </>
  );
}
