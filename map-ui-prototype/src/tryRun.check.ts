// Where a page that tries a change sends its requests (architecture stage 345). Run: npm run check:try
//
// Which page this is is read from the address when the module loads, so the address is set first and
// the modules are imported after it.
const RUN = 'a1b2c3d4e5f6';
(globalThis as any).location = { origin: 'http://page.test', search: `?ui-without=map&try=${RUN}` };
const { absoluteUrl, cancelTurn, fetchUiConfig } = await import('./agentClient');
const { TRY_RUN, tryPath, tryRunIn } = await import('./tryRun');
const { getRefreshUrl } = await import('./auth');

let failed = 0;
const check = (what: string, got: unknown, want: unknown) => {
  if (JSON.stringify(got) === JSON.stringify(want)) return;
  failed += 1;
  console.error(`FAIL ${what}\n  got  ${JSON.stringify(got)}\n  want ${JSON.stringify(want)}`);
};

check('a run id in the address', TRY_RUN, RUN);
check('nothing else is one', ['', '?try=', '?try=../../x', '?try=A1B2C3D4E5F6', `?try=${RUN}0`].map(tryRunIn),
  [null, null, null, null, null]);
check('admin mode\'s own paths stay with the deployed agent',
  tryPath(`/agent/admin/changes/${RUN}/try`), `/agent/admin/changes/${RUN}/try`);
check('a path that is not the agent\'s is left alone', tryPath('/examples/index.json'), '/examples/index.json');
check('an ordinary page changes no path', tryPath('/agent/chat/stream', null), '/agent/chat/stream');

const cfg = { endpoint: '/agent/chat/stream', uploadEndpoint: '/agent/files/upload', apiKey: 'k' };
const there = `http://page.test/agent/admin/changes/${RUN}/try/agent`;
check('the agent\'s paths go to the changed agent', absoluteUrl('/agent/files/file_1/download?x=1', cfg),
  `${there}/files/file_1/download?x=1`);
check('a sandbox: link too', absoluteUrl('sandbox:/agent/files/file_1/download', cfg), `${there}/files/file_1/download`);
check('an address that is already whole stays', absoluteUrl(`${there}/models`, cfg), `${there}/models`);

const asked: string[] = [];
(globalThis as any).fetch = async (u: unknown) => {
  asked.push(String(u));
  return { ok: true, json: async () => ({ mode: 'token', demo_mode: false, api_key_required: true, refresh_url: 'https://sign.in/refresh' }) };
};
await cancelTurn({ ...cfg, endpoint: absoluteUrl('/agent/chat/stream', cfg) }, 't1');
check('Stop reaches the changed agent', asked.splice(0), [`${there}/chat/cancel`]);

// Signing in is the deployed agent's business: the changed code must not say where the browser
// takes its credentials.
const ui = await fetchUiConfig(cfg);
check('the page asks the deployed agent how to sign in', asked, ['http://page.test/agent/ui-config']);
check('and refreshes where that one says', getRefreshUrl(), 'https://sign.in/refresh');
check('the changed agent identifies nobody', [ui?.mode, ui?.persistent_memory], ['local', false]);

if (failed) process.exit(1);
console.log('try: ok');
export {};
