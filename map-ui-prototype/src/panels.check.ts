// Declared panels' helpers (panels.ts). Run: npm run check:panels
import { drawable, fillTemplate, initialValues, missingArgFields, missingFields, toolArgs, type PanelElement, type ToolButton } from './panels';

let failed = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) { failed += 1; console.error(`✗ ${name}\n   got  ${JSON.stringify(got)}\n   want ${JSON.stringify(want)}`); }
  else console.log(`✓ ${name}`);
};
const els: PanelElement[] = [
  { type: 'input', id: 'place', label: 'Place' },
  { type: 'choice', id: 'product', label: 'Show', options: [{ value: 'slope', label: 'Slope' }, { value: 'aspect', label: 'Aspect' }] },
  { type: 'choice', id: 'level', label: 'Level', options: [{ value: '1', label: '1 m' }, { value: '3', label: '3 m' }], default: '3' },
];
const v = initialValues(els);
eq('a choice starts at its default, else its first option; an input empty', v, { place: '', product: 'slope', level: '3' });
eq('an empty field is named as missing', missingFields('Show the {product} of {place}.', v), ['place']);
eq('a blank value counts as missing', missingFields('{place}', { place: '   ' }), ['place']);
eq('the template fills and trims values', fillTemplate('Show the {product} of {place}.', { ...v, place: ' Urbana, IL ' }), 'Show the slope of Urbana, IL.');
eq('a known widget is drawable', drawable({ title: 'S', slot: 'composer', widget: 'rs-embed-operations' }), true);
eq('an unknown widget is not', drawable({ title: 'S', slot: 'composer', widget: 'someone-elses' }), false);
eq('elements are drawable', drawable({ title: 'T', slot: 'sidebar', elements: els }), true);
eq('no panel is not', drawable(undefined), false);
// A button that runs a tool (stage 187).
const tb: ToolButton = { type: 'button', label: 'Elevation here', action: 'tool', tool: 'dem_for_region',
                         args: { lat: '{lat}', lon: '{lon}', size: 256, clip_to_shape: false, name: 'here {lat}' } };
eq('a tool button names the fields its arguments still need', missingArgFields(tb, { lat: '40.1' }), ['lon']);
eq('its arguments are filled; literals stay as they are',
   toolArgs(tb, { lat: ' 40.1 ', lon: '-88.2' }), { lat: '40.1', lon: '-88.2', size: 256, clip_to_shape: false, name: 'here 40.1' });
eq('an argument left empty is not sent', toolArgs({ ...tb, args: { lat: '{lat}', note: '{note}' } }, { lat: '1', note: '' }), { lat: '1' });
if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all panel checks passed');
