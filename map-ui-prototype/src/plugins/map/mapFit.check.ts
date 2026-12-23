/** What the map frames when an answer has several layers. `npm run check:mapfit` (architecture stage 402). */
import { frame, type Box } from './mapFit';

const STATE: Box = [-91, 37, -87, 42], CITY: Box = [-88.3, 40.0, -88.1, 40.2], NEXT: Box = [-88.0, 40.0, -87.9, 40.3];
let bad = 0;
const eq = (name: string, got: unknown, want: unknown) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) bad += 1;
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}: ${JSON.stringify(got)}`);
};

eq('nothing drawn, nothing to frame', frame([]), null);
eq('one layer', frame([CITY]), CITY);
eq('a city in the state that was drawn before it', frame([STATE, CITY]), CITY);
eq('the state after its city', frame([CITY, STATE]), STATE);
eq('two places side by side', frame([CITY, NEXT]), [-88.3, 40.0, -87.9, 40.3]);
eq('all three', frame([STATE, CITY, NEXT]), [-88.3, 40.0, -87.9, 40.3]);
eq('one above the other', frame([[0, 0, 1, 1], [0, 2, 1, 3]]), [0, 0, 1, 3]);
eq('two that touch are both in view already', frame([[0, 0, 1, 1], [1, 0, 2, 1]]), [1, 0, 2, 1]);
if (bad) { console.error(`${bad} check(s) failed`); process.exit(1); }
