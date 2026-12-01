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

/** The page plugins to leave out because the agent leaves out the backend plugin each one fronts
 *  (stage 158), with the reason: `{ id: why }`. Only `disabled` counts (left out by the
 *  deployment's profile or AGENT_PLUGINS_DISABLED); a plugin that is `off` for want of a setting
 *  is still the page's to show. Pure, so `npm run check:slots` holds the rule. */
export function backendLeftOut(available: { id: string; backend?: string }[],
                               agent: { plugins: { id: string; state: string }[] } | null): Record<string, string> {
  const out: Record<string, string> = {};
  if (!agent) return out;
  const disabled = new Set(agent.plugins.filter((p) => p.state === 'disabled').map((p) => p.id));
  for (const p of available) {
    if (p.backend && disabled.has(p.backend)) out[p.id] = `the agent leaves out its ${p.backend} plugin`;
  }
  return out;
}
