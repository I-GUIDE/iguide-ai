// The Tools tab's one rule (architecture stage 185), held without a browser:
// npm run check:toolcontrols
import { availableFrom } from './plugins/create/index';
import { onForMe, rowControl, shows } from './toolControls';
import type { ToolSwitches } from './toolSwitches';

let failed = 0;
function eq(name: string, got: unknown, want: unknown) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failed += 1;
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok ? '' : `: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
}

const sw: ToolSwitches = {
  disabled: ['create_mode', 'terrain'], switchable: ['terrain', 'create_mode', 'repeated_failure', 'look_at_image'],
  canEdit: true, installed: ['look_at_image'], installable: ['look_at_image'],
  alwaysOn: { rules: "the deployment's: it guards tool calls and checks the answer" },
};
const on = (id: string) => ({ id, state: 'on' });

eq('a switched-off built-in has its switch, off', rowControl(on('terrain'), sw), { kind: 'switch', on: false });
eq('a helper has a switch, on', rowControl(on('repeated_failure'), sw), { kind: 'switch', on: true });
eq('an installed Market built-in has a switch', rowControl(on('look_at_image'), sw), { kind: 'switch', on: true });
eq('a guard is always on, with its reason', rowControl(on('rules'), sw),
   { kind: 'always', reason: "the deployment's: it guards tool calls and checks the answer" });
eq('nobody signed in gets no switch', rowControl(on('terrain'), { ...sw, canEdit: false }), { kind: 'none', offForMe: true });
eq('a plugin the deployment left out gets no switch', rowControl({ id: 'terrain', state: 'disabled' }, sw),
   { kind: 'none', offForMe: true });
eq('an older agent (no switches) gets no switch', rowControl(on('terrain'), null), { kind: 'none', offForMe: false });

// What a release does not open to someone (stage 365).
const why = 'Making your own skills and tools is not open to your account here. An administrator can open it.';
const held: ToolSwitches = { ...sw, disabled: ['create_mode'], held: { create_mode: why } };
eq('what is not open to them has no switch, and says why', rowControl(on('create_mode'), held), { kind: 'none', offForMe: true, why });
eq('and their composer has no Create button', availableFrom({ plugins: [on('create_mode')] }, held), false);
const release = { plugins: [on('rules'), { id: 'compute_env', state: 'disabled' }] };
eq('a section shows unless the deployment left its plugin out, once the list has answered',
   [shows('rules', release, false), shows('compute_env', release, false), shows('rules', null, true), shows('rules', null, false)],
   [true, false, false, true]);

const list = { plugins: [on('create_mode'), on('terrain')] };
eq('create mode switched off hides the button', availableFrom(list, sw), false);
eq('create mode on for the user shows it', availableFrom(list, { ...sw, disabled: [] }), true);
eq('create mode with no switches read still shows', availableFrom(list, null), true);
eq('create mode not loaded hides it', availableFrom({ plugins: [on('terrain')] }, null), false);
eq('the agent not asked: unknown', availableFrom(null, sw), null);
eq('onForMe follows the deployment first', onForMe('terrain', { plugins: [{ id: 'terrain', state: 'disabled' }] }, null), false);

if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log('all passed');
