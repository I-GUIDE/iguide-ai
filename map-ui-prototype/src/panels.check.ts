// Declared panels' helpers (panels.ts). Run: npm run check:panels
import { drawable, fillTemplate, initialValues, missingFields, type PanelElement } from './panels';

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
if (failed) { console.error(`${failed} check(s) failed`); process.exit(1); }
console.log('all panel checks passed');
