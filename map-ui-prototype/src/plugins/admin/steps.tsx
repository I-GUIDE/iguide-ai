// The engine's work, step by step (architecture stage 174): what it said, each call with what it
// asked and what came back. The conversation folds these into one line and shows them when opened.
import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { callSummary, callVerb, captionOf, pictureOf, resultSummary, type Row, type Shown, type ToolRow } from './timeline';
import { markdownHtml } from './preview';

export const Markdown = ({ text, className = '' }: { text: string; className?: string }) =>
  <div className={`md ${className}`} dangerouslySetInnerHTML={{ __html: markdownHtml(text) }} />;

/** Reads a picture of the run that is shown. The server gives it to a signed-in request only. */
export const Pictures = createContext<(name: string) => Promise<Blob>>(() => Promise.reject(new Error('no run is shown')));

/** What the engine saw of the page (stage 350), small; pressed, it is as large as the window has room for. */
export function Picture({ name, of = 'The changed page, as the engine saw it' }: { name: string; of?: string }) {
  const read = useContext(Pictures);
  const [src, setSrc] = useState('');
  const large = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    let made = '';
    let gone = false;
    read(name).then((blob) => { if (!gone) setSrc(made = URL.createObjectURL(blob)); }, () => { /* it was forgotten with its run */ });
    return () => { gone = true; if (made) URL.revokeObjectURL(made); };
  }, [read, name]);
  if (!src) return null;
  return (<>
    <button type="button" className="adm-shot" title="See it larger" onClick={() => large.current?.showModal()}>
      <img src={src} alt={of} /></button>
    <dialog ref={large} className="adm-large" aria-label={of} onClick={() => large.current?.close()}>
      <img src={src} alt={of} /></dialog>
  </>);
}

/** Pictures put before the admin (stage 408): with a question, or before and after with what was reported. */
export const Pictured = ({ pictures }: { pictures: Shown[] }) => (
  <div className="adm-shown">{pictures.map((p) => (
    <figure key={p.picture}>
      <div>{p.before && <span><Picture name={p.before} of={`Before: ${captionOf(p)}`} />Before</span>}
        <span><Picture name={p.picture} of={p.before ? `After: ${captionOf(p)}` : captionOf(p)} />{p.before && 'After'}</span></div>
      <figcaption>{captionOf(p)}</figcaption>
    </figure>))}
  </div>);

const json = (v: unknown) => (typeof v === 'string' ? v : JSON.stringify(v, null, 2));

/** What a call's row shows when opened: the content it wrote, the lines it read, the tests' output. */
function ToolBody({ row }: { row: ToolRow }) {
  const a = row.args as Record<string, any>;
  const r = (row.result?.value ?? null) as Record<string, any> | null;
  const asked = (() => {
    switch (row.name) {
      case 'write_package_file': case 'write_file': return <pre className="tl-code add">{String(a.content ?? '')}</pre>;
      case 'edit_package_file': case 'edit_file': return (<>
        <pre className="tl-code del">{String(a.old ?? '')}</pre><pre className="tl-code add">{String(a.new ?? '')}</pre></>);
      case 'add_architecture_entry': return <Markdown className="tl-entry" text={String(a.text ?? '')} />;
      // The summary line already says all these asked for.
      case 'read_repo_file': case 'search_repo': case 'list_repo_files': case 'run_package_tests': case 'run_tests':
      case 'check_change': case 'run_frontend_checks': case 'try_change': case 'open_page': case 'copy_attached': case 'look_at': return null;
      case 'ask_admin': return a.notes ? <Markdown className="tl-entry" text={String(a.notes)} /> : null;
      default: return Object.keys(a).length ? <pre className="tl-code">{json(a)}</pre> : null;
    }
  })();
  const answered = (() => {
    if (!r) return null;
    if (row.name === 'open_page') {
      const { picture, before, looks, shows, error, errors, said, log, ok: _ok, finding: _finding, at: _at, seconds: _seconds, ...rest } = r;
      const broke = (errors || []).map((e: { error: string; in: string }) => `${e.error}${e.in && ` (in ${e.in})`}`);
      return <>
        {picture && <Pictured pictures={[{ picture: pictureOf(row), before, steps: a.steps, part: a.part, phone: a.phone }]} />}
        {looks && <Markdown className="tl-entry" text={looks} />}
        {error && <pre className="tl-code del said">{[...(broke.length ? broke : [error]), said, log].filter(Boolean).join('\n\n')}</pre>}
        {Object.keys(rest).length > 0 && <pre className="tl-code">{json(rest)}</pre>}
        {shows && <pre className="tl-code">{shows}</pre>}
      </>;
    }
    if (row.name === 'look_at' && r.looks) return <Markdown className="tl-entry" text={r.looks} />;
    if (r.error) return <pre className="tl-code del">{r.log ? `${r.error}\n\n${r.log}` : json(r)}</pre>;
    switch (row.name) {
      case 'read_repo_file': return <pre className="tl-code">{String(r.text ?? '')}{r.more ? `\n… ${r.more}` : ''}</pre>;
      case 'search_repo': return <pre className="tl-code">{(r.matches || []).join('\n') || '(nothing found)'}</pre>;
      case 'list_repo_files': return <pre className="tl-code">{(r.files || []).join('\n')}{r.truncated ? `\n… ${r.truncated}` : ''}</pre>;
      case 'run_package_tests': case 'run_tests': {
        // Stage 177: the base's tests that load every plugin run after the package's own pass.
        const reg = r.registry_tests;
        return <>
          <pre className={`tl-code${r.ok || (reg && reg.ok === false) ? '' : ' del'}`}>{String(r.output ?? json(r))}</pre>
          {reg && <pre className={`tl-code${reg.ok ? '' : ' del'}`}>{`The agent's tests that load every plugin (${reg.files} files): ${reg.summary}${reg.repeat ? ` (${reg.repeat})` : ''}`}{reg.ok ? '' : `\n${(reg.failing || []).join('\n')}${reg.output ? `\n\n${reg.output}` : ''}`}</pre>}
        </>;
      }
      case 'write_package_file': case 'write_file': case 'edit_package_file': case 'edit_file':
      case 'add_architecture_entry': case 'ask_admin': case 'copy_attached': return null;
      case 'try_change': return <>
        {(r.calls || []).map((c: Record<string, any>, i: number) => (
          <pre key={i} className={`tl-code${c.ok === false ? ' del' : ''}`}>{`${c.tool} ${c.args}\n${c.result ?? ''}`}</pre>))}
        <Markdown className="tl-entry" text={String(r.answer ?? '')} />
      </>;
      default: return <pre className="tl-code">{json(r)}</pre>;
    }
  })();
  return <div className="tl-body">{asked}{answered}</div>;
}

export function Step({ row }: { row: Row }) {
  switch (row.type) {
    case 'say': return <Markdown className="tl-say" text={row.text} />;
    case 'check': return <div className="tl-check">{row.text}</div>;
    case 'note': return <div className="tl-note">{row.text}</div>;
    case 'tool': {
      const state = !row.result ? 'running' : row.result.ok ? 'ok' : 'err';
      return (
        <details className={`tl-tool ${state}`}>
          <summary>
            <span className="tl-mark" aria-label={state === 'running' ? 'running' : state === 'ok' ? 'done' : 'refused'} />
            <span className="tl-name">{callVerb(row.name, !row.result)}</span>
            <span className="tl-arg">{callSummary(row.name, row.args)}</span>
            {row.result && <span className="tl-res">{resultSummary(row.name, row.result.value)}</span>}
          </summary>
          <ToolBody row={row} />
        </details>);
    }
    default: return null;
  }
}
