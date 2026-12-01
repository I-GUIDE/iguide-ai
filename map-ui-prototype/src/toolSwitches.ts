// A user's on/off switches on built-in tools (agent_runtime/plugin_prefs.py, architecture stage
// 125): the client for /agent/tool-switches. Switching one off removes its tools from the user's
// own turns, from the next turn. The deployment's own settings always win.

import { type AgentConfig, CREDENTIALS, absoluteUrl, authHeaders } from './agentClient';
import { authErrorFrom, isAuthStatus, withTokenRetry } from './auth';

export interface ToolSwitches {
  disabled: string[]; switchable: string[]; canEdit: boolean;
  /** The shared dev profile's name, when nobody is signed in and the deployment set one (stage 126). */
  standIn?: string;
}

async function call(cfg: AgentConfig, path: string, init: RequestInit = {}, json = false): Promise<any> {
  return withTokenRetry(async () => {
    const r = await fetch(absoluteUrl(path, cfg), { ...init, credentials: CREDENTIALS, headers: authHeaders(cfg, json) });
    if (isAuthStatus(r.status)) {
      const body = await r.clone().json().catch(() => null);
      if (body?.reason !== 'switches_need_sign_in') throw await authErrorFrom(r);
    }
    const body = await r.json().catch(() => null);
    if (!r.ok) throw new Error(body?.error || `HTTP ${r.status}`);
    return body;
  });
}

/** Null when the agent could not be asked (an older agent has no switches). */
export async function fetchToolSwitches(cfg: AgentConfig): Promise<ToolSwitches | null> {
  try { return (await call(cfg, '/agent/tool-switches')) as ToolSwitches; } catch { return null; }
}

export async function setToolSwitch(cfg: AgentConfig, pluginId: string, on: boolean): Promise<ToolSwitches> {
  return (await call(cfg, `/agent/tool-switches/${encodeURIComponent(pluginId)}`,
                     { method: 'PUT', body: JSON.stringify({ on }) }, true)) as ToolSwitches;
}
