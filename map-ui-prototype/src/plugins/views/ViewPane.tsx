import { useEffect, useRef, useState } from 'react';
import { useShell } from '../../shell/ShellContext';
import { createStore, useStore } from '../../shell/store';
import type { ViewPage } from '../../skills';
import { KEY } from './key';
import { MAX_FILE_BYTES, SANDBOX, answer, decide, frameDocument, refusal } from './bridge';

/** The view that is open, if any. Kept outside the component: the pane is taken off the page
 *  when it is closed or the map takes it, and reopening should not ask the server again. */
export const viewStore = createStore<{ page: ViewPage | null }>({ page: null });

// How many files one view may save while it is open. A page in a loop must not fill the
// conversation, and nobody saves an edited table twenty times by hand in one sitting... if they
// do, closing and reopening the view starts the count again.
const MAX_SAVES = 20;
// The errors a pane lists; it counts them all.
const MAX_SHOWN = 3;

/** The pane beside the chat, showing a plugin's view in its frame, and the only thing that
 *  answers the frame's messages. The rules for a message are `bridge.decide`; this acts on what
 *  it allows, through the shell, as the user. */
export function ViewPane() {
  const shell = useShell();
  const page = useStore(viewStore, (s) => s.page);
  const frame = useRef<HTMLIFrameElement | null>(null);
  const shellRef = useRef(shell); shellRef.current = shell;
  const saves = useRef(0);
  // What the view reported going wrong while it ran (stage 154): the count, and the last few.
  const [errors, setErrors] = useState<{ count: number; last: { message: string; where: string }[] }>({ count: 0, last: [] });

  useEffect(() => {
    if (!page) return;
    saves.current = 0;
    setErrors({ count: 0, last: [] });
    const onMessage = async (e: MessageEvent) => {
      const win = frame.current?.contentWindow;
      // Only the frame this pane made. A message from any other window is not this view's.
      if (!win || e.source !== win) return;
      const req = (e.data as { req?: unknown } | null)?.req;
      const reply = (body: Record<string, unknown>) => win.postMessage(body, '*');
      const d = decide(e.data, page.capabilities);
      if (d.act === 'ignore') return;
      if (d.act === 'refuse') { reply(refusal(req, d.error)); return; }
      if (d.act === 'error') {
        setErrors((s) => ({ count: s.count + 1, last: [...s.last, { message: d.message, where: d.where }].slice(-MAX_SHOWN) }));
        return;
      }
      const sh = shellRef.current;
      try {
        if (d.act === 'ready') reply(answer(req, { title: page.title, capabilities: page.capabilities }));
        else if (d.act === 'files.list') reply(answer(req, { files: sh.files() }));
        else if (d.act === 'files.read') reply(answer(req, await sh.readFile(d.id, MAX_FILE_BYTES)));
        else if (d.act === 'composer.stage') { sh.ask(d.text, false); reply(answer(req, {})); }
        else if (d.act === 'files.save') {
          if (!sh.live) throw new Error('saving a file needs the live agent');
          if (++saves.current > MAX_SAVES) throw new Error(`a view may save ${MAX_SAVES} files each time it is opened`);
          const [rec] = await sh.upload([new File([d.text], d.name, { type: 'text/plain' })]);
          if (!rec) throw new Error('the file could not be saved');
          reply(answer(req, { id: rec.file_id, name: rec.filename }));
        }
      } catch (err: any) {
        reply(refusal(req, String(err?.message || err)));
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [page]);

  if (!page) {
    return <div className="viewpane"><p className="viewpane-empty">No view is open. Open one from Tools &gt; Installed.</p></div>;
  }
  return (
    <div className="viewpane">
      <div className="viewpane-head">
        <strong>{page.title}</strong>
        {page.review && <span className="plugin-state" title="You are reviewing this version as a moderator. Verifying it lets everyone who installs this version open its view.">review</span>}
        {page.preview && !page.review && <span className="plugin-state" title="Your latest version, not installed yet. Installing it is what puts it in your turns.">preview</span>}
        <span className="viewpane-from" title={`From your plugin ${page.name}, version ${page.version}. Its page runs in a frame with no network and no access to this app; it may ${page.capabilities.join(', ') || 'only show what is written in it'}.`}>
          {page.name} · may {page.capabilities.join(', ') || 'nothing outside itself'}
        </span>
        <button type="button" className="demoback" onClick={() => shell.closeMain(KEY)}>Close</button>
      </div>
      {errors.count > 0 && (
        // The view's own report of its errors (stage 154), shown as text. Fixing it is the
        // author's: the button puts the request in the composer for the user to read and send.
        <div className="viewpane-errors" role="alert">
          <p>
            This view reported {errors.count === 1 ? 'an error' : `${errors.count} errors`} while it ran
            {errors.count > errors.last.length ? `; the last ${errors.last.length}` : ''}:
          </p>
          <ul>{errors.last.map((e, i) => <li key={i}><code>{e.message}</code>{e.where ? ` (${e.where})` : ''}</li>)}</ul>
          <div className="viewpane-errors-actions">
            <button type="button" onClick={() => shell.ask(
              `My view "${page.title}" (my plugin ${page.name}, version ${page.version}) reports `
              + (errors.last.length === 1 ? 'this error' : 'these errors') + ' when it runs: '
              + errors.last.map((e) => `${e.message}${e.where ? ` (${e.where})` : ''}`).join('; ')
              + '. Please fix the view in create mode.', false)}>Ask the agent to fix it</button>
            <button type="button" onClick={() => setErrors({ count: 0, last: [] })}>Dismiss</button>
          </div>
        </div>
      )}
      {/* Keyed on the version, so a newer page replaces the frame instead of patching it. */}
      <iframe key={`${page.id}:${page.version}`} ref={frame} className="viewpane-frame" title={page.title}
              sandbox={SANDBOX} srcDoc={frameDocument(page.html)} />
    </div>
  );
}
