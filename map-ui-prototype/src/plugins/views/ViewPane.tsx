import { useEffect, useRef } from 'react';
import { useShell } from '../../shell/ShellContext';
import { createStore, useStore } from '../../shell/store';
import type { ViewPage } from '../../skills';
import { MAX_FILE_BYTES, SANDBOX, answer, decide, frameDocument, refusal } from './bridge';

/** The view that is open, if any. Kept outside the component: the pane is taken off the page
 *  when it is closed or the map takes it, and reopening should not ask the server again. */
export const viewStore = createStore<{ page: ViewPage | null }>({ page: null });

// How many files one view may save while it is open. A page in a loop must not fill the
// conversation, and nobody saves an edited table twenty times by hand in one sitting... if they
// do, closing and reopening the view starts the count again.
const MAX_SAVES = 20;

/** The pane beside the chat, showing a plugin's view in its frame, and the only thing that
 *  answers the frame's messages. The rules for a message are `bridge.decide`; this acts on what
 *  it allows, through the shell, as the user. */
export function ViewPane() {
  const shell = useShell();
  const page = useStore(viewStore, (s) => s.page);
  const frame = useRef<HTMLIFrameElement | null>(null);
  const shellRef = useRef(shell); shellRef.current = shell;
  const saves = useRef(0);

  useEffect(() => {
    if (!page) return;
    saves.current = 0;
    const onMessage = async (e: MessageEvent) => {
      const win = frame.current?.contentWindow;
      // Only the frame this pane made. A message from any other window is not this view's.
      if (!win || e.source !== win) return;
      const req = (e.data as { req?: unknown } | null)?.req;
      const reply = (body: Record<string, unknown>) => win.postMessage(body, '*');
      const d = decide(e.data, page.capabilities);
      if (d.act === 'ignore') return;
      if (d.act === 'refuse') { reply(refusal(req, d.error)); return; }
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
        <span className="viewpane-from" title={`From your plugin ${page.name}, version ${page.version}. Its page runs in a frame with no network and no access to this app; it may ${page.capabilities.join(', ') || 'only show what is written in it'}.`}>
          {page.name} · may {page.capabilities.join(', ') || 'nothing outside itself'}
        </span>
        <button type="button" className="demoback" onClick={() => shell.closeMain()}>Close</button>
      </div>
      {/* Keyed on the version, so a newer page replaces the frame instead of patching it. */}
      <iframe key={`${page.id}:${page.version}`} ref={frame} className="viewpane-frame" title={page.title}
              sandbox={SANDBOX} srcDoc={frameDocument(page.html)} />
    </div>
  );
}
