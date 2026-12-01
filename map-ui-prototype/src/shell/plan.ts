/** The plugins to load, in order, and the ones left out with the reason. A plugin whose need is
 *  left out is left out too. Pure, so `npm run check:slots` holds the rule. */
export function plan(available: { id: string; needs?: string[] }[], without: Set<string>):
    { load: string[]; leftOut: { id: string; why: string }[] } {
  const load: string[] = [];
  const leftOut: { id: string; why: string }[] = [];
  for (const p of available) {
    if (without.has(p.id)) { leftOut.push({ id: p.id, why: 'left out of this page' }); continue; }
    const missing = (p.needs || []).find((n) => !load.includes(n));
    if (missing) { leftOut.push({ id: p.id, why: `needs ${missing}, which is not loaded` }); continue; }
    load.push(p.id);
  }
  return { load, leftOut };
}
