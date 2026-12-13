// npm run check:autoapprove — the auto approval toggle's decisions (stage 329).
import { BYPASS_CONFIRM, available, levelOf, ranEntry } from './model';

let failed = 0;
function ok(cond: unknown, what: string) {
  if (cond) console.log(`✓ ${what}`);
  else { failed += 1; console.error(`✗ ${what}`); }
}

const list = { plugins: [{ id: 'auto_approve', state: 'on' }] };
const sw = (installed: string[] | undefined, disabled: string[] = []) =>
  ({ disabled, switchable: [], canEdit: true, installed });

ok(available('auto_approve', null, null) === null, 'no answer from the agent: unknown');
ok(available('auto_approve', list, sw(['auto_approve'])) === true, 'installed and on: shown');
ok(available('auto_approve', list, sw([])) === false, 'not installed: hidden');
ok(available('auto_approve', list, sw(undefined)) === false, 'an agent that reports no installs: hidden');
ok(available('auto_approve', list, sw(['auto_approve'], ['auto_approve'])) === false, 'paused: hidden');
ok(available('auto_approve', list, null) === false, 'switches unreadable: hidden');
ok(available('auto_approve', { plugins: [{ id: 'auto_approve', state: 'disabled' }] }, sw(['auto_approve'])) === false,
   'left out by the deployment: hidden');
ok(available('auto_approve', { plugins: [] }, sw(['auto_approve'])) === false, 'an agent without the plugin: hidden');

ok(ranEntry({ command: 'ls', why: 'reads only (ls)', by: 'rules' })?.command === 'ls', 'an event becomes a row');
ok(ranEntry({ command: 'x', by: 'audit' })?.by === 'audit', 'the audit is named');
ok(ranEntry({ command: 'x', by: 'anything' })?.by === 'rules', 'an unknown source reads as rules');
ok(ranEntry({ why: 'no command' }) === null, 'no command: no row');
ok(ranEntry('ls') === null, 'not an object: no row');
ok((ranEntry({ command: 'a'.repeat(500) })?.command.length ?? 0) === 300, 'a long command is cut');

ok(ranEntry({ command: 'make', by: 'bypass' })?.by === 'bypass', 'a bypassed command is named so');

ok(levelOf(true) === 'reads', 'a stage-329 conversation (true) is the reads level');
ok(levelOf('reads') === 'reads' && levelOf('bypass') === 'bypass', 'the two levels');
ok(levelOf(undefined) === null && levelOf(false) === null && levelOf('all') === null, 'anything else is off');
ok(/not a sandbox/.test(BYPASS_CONFIRM) && /git push/.test(BYPASS_CONFIRM), 'the confirmation says what still asks and that it is no sandbox');

if (failed) { console.error(`${failed} failed`); process.exit(1); }
console.log('auto approval: all checks pass');
