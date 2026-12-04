// The rule sets of the user's installed layer-management plugins (layerRules.ts, stage 220),
// fetched from the skill listing, which carries the rules of the version each user installed.
// Refreshed as each turn starts, so a plugin installed or switched off in the Tools tab counts
// from the next turn. No answer (signed out, offline, a replay) leaves the last known sets.
import type { AgentConfig } from '../../agentClient';
import { listSkills } from '../../skills';
import { ruleSetsOf, type RuleSet } from './layerRules';

let sets: RuleSet[] = [];

export const rulesNow = (): RuleSet[] => sets;

export async function refreshRules(cfg: AgentConfig): Promise<void> {
  const listing = await listSkills(cfg);
  if (!listing) return;
  sets = ruleSetsOf([...(listing.mine || []), ...(listing.installed || [])] as any);
}
