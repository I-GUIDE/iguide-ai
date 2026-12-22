// npm run check:hubfiles — the choice to run a conversation's code on the user's JupyterHub
// (stage 193.9) belongs to the conversation: it is saved with it and comes back with it (stage 362).
import { host } from '../../shell/host';
import type { Shell, TurnHooks, TurnRequest } from '../../shell/plugin';
import type { StoredSession } from '../../sessionStore';
import { codeOnHub, plugin } from './index';

let failed = 0;
function ok(cond: unknown, what: string) {
  if (cond) console.log(`✓ ${what}`);
  else { failed += 1; console.error(`✗ ${what}`); }
}

host.install(plugin);
const [part] = host.list('session');
const [turn] = host.list('turn');
const at = (thread: string) => codeOnHub.set((s) => ({ ...s, thread }));
const sent = () => {
  const req = { extra: {} } as unknown as TurnRequest;
  (turn({} as never) as TurnHooks).request?.(req);
  return req.extra.codeOnHub === true;
};
const saved = (threadId: string) => ({ threadId, ...part.snapshot() }) as StoredSession;
/** The page after a reload: nothing of it is left but what was saved. */
const reload = async (rec: StoredSession) => {
  codeOnHub.set(() => ({ byThread: {}, thread: '' }));
  const missing = await part.restore(rec, {} as Shell);
  at(rec.threadId);
  return missing;
};

async function main() {
  at('a');
  ok(!sent() && !('codeOnHub' in part.snapshot()), 'off by default, and then nothing is sent or saved');
  codeOnHub.set((s) => ({ ...s, byThread: { a: true } }));
  const a = saved('a');
  ok(sent() && a.codeOnHub === true, 'on for this conversation: sent with its turns and saved with it');
  at('b');
  const b = saved('b');
  ok(!sent() && !b.codeOnHub, 'and for no other conversation');
  ok((await reload(a)).length === 0 && sent(), 'after a reload the code still runs on the hub');
  await reload(b);
  ok(!sent(), 'a conversation that uses the sandbox still does');
  codeOnHub.set((s) => ({ ...s, byThread: { ...s.byThread, b: true } }));
  await part.restore(b, {} as Shell);
  ok(!sent(), 'opening a saved conversation brings back what was saved of it');
  if (failed) { console.error(`${failed} failed`); process.exit(1); }
  console.log('code on the hub: all checks pass');
}
void main();
