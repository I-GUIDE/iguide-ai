// The skill share link, as the UI builds and reads it, and what a tool's settings say about its network.
// Run: npm run check:skills
import { markNoticesRead, networkWords, skillShareUrl, skillTokenFrom, withoutSkillToken } from './skills';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};

const token = 'HsqY9NOctHcmO03UDsh7L_J1';   // the server's token_urlsafe(18): 24 characters
eq('the link keeps the page and drops the rest of the address',
  skillShareUrl(token, 'https://agent.example/app/?example=abc#x'),
  `https://agent.example/app/?skill=${token}`);
eq('the token reads back from the link', skillTokenFrom(skillShareUrl(token, 'https://a.example/')), token);
eq('no token, no skill', skillTokenFrom('https://a.example/?other=1'), null);
eq('a value that is not a token is ignored', skillTokenFrom('https://a.example/?skill=<script>'), null);
eq('a too-short value is ignored', skillTokenFrom('https://a.example/?skill=abc'), null);
eq('removing the token keeps the other parameters',
  withoutSkillToken(`https://a.example/?skill=${token}&tab=x`), 'https://a.example/?tab=x');

// The hosts a tool declared (stage 368): a switch for each only where one could do something.
const net = { hosts: ['data.example.org'], allows: 'The server says this on the card.' };
const offline = { ...net, status: { why: 'this deployment gives code no network' } };
const words = (s: Parameters<typeof networkWords>[0]) => { const w = networkWords(s); return [w.choose, w.says]; };
eq('before it is installed: the server\'s own sentence, and nothing to choose', words({ network: net, installed: false }),
  [false, 'The server says this on the card.']);
eq('where code has a network: a switch per host', words({ network: { ...net, status: { reachable: [] } }, installed: true })[0], true);
eq('where it has none: said once, with no switch', words({ network: offline, installed: true, runsOn: 'sandbox', runsOnChoices: ['sandbox'] }),
  [false, 'It declared these hosts. In the sandbox it reaches none of them: this deployment gives code no network.']);
eq('and that the hub has one, for whoever can run it there',
  words({ network: offline, installed: true, runsOn: 'sandbox', runsOnChoices: ['sandbox', 'hub'] })[1],
  'It declared these hosts. In the sandbox it reaches none of them: this deployment gives code no network. It has a network when it runs on your JupyterHub.');
eq('on the hub the hosts limit nothing', words({ network: offline, installed: true, runsOn: 'hub', runsOnChoices: ['sandbox', 'hub'] }),
  [false, 'It declared these hosts. Where it runs now it has that server\'s network, and they do not limit it.']);

// Marking notices read (stage 291): named ids are sent as such, and no ids means all of them.
const sent: { url: string; method?: string; body?: unknown }[] = [];
(globalThis as any).fetch = async (url: string, init: RequestInit = {}) => {
  sent.push({ url: String(url), method: init.method, body: init.body ? JSON.parse(String(init.body)) : undefined });
  return new Response(JSON.stringify({ read: 1 }), { status: 200, headers: { 'Content-Type': 'application/json' } });
};
const cfg = { endpoint: 'http://agent.example/agent/chat/stream', apiKey: '' } as any;

(async () => {
  eq('one notice read', await markNoticesRead(cfg, ['nt_0a1b2c3d4e5f']), { read: 1 });
  eq('the named id is sent', [sent[0].method, sent[0].url.endsWith('/agent/skills/notices/read'), sent[0].body],
    ['POST', true, { ids: ['nt_0a1b2c3d4e5f'] }]);
  await markNoticesRead(cfg);
  eq('no ids marks all', sent[1].body, {});
  if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
  console.log('all skill checks passed');
})();
