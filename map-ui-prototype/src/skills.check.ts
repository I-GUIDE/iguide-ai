// The skill share link, as the UI builds and reads it. Run: npm run check:skills
import { skillShareUrl, skillTokenFrom, withoutSkillToken } from './skills';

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

if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all skill link checks passed');
