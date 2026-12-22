// A user's on/off switches on built-in tools (agent_runtime/plugin_prefs.py, architecture stage
// 125): the client for /agent/tool-switches. Switching one off removes its tools from the user's
// own turns, from the next turn. The deployment's own settings always win.
//
// A change is announced on the window (SWITCHES_EVENT) so parts of the page that depend on a
// switch, such as create mode's composer button, follow it without a reload (stage 185).

import { type AgentConfig, CREDENTIALS, absoluteUrl, authHeaders } from './agentClient';
import { authErrorFrom, isAuthStatus, withTokenRetry } from './auth';

export interface ToolSwitches {
  disabled: string[]; switchable: string[]; canEdit: boolean;
  /** The Market built-ins (stage 182) the caller installed, and those the Market offers. Absent
   *  from an older agent. */
  installed?: string[]; installable?: string[];
  /** The plugins that stay on whatever the user does, with the reason (stage 185): the
   *  deployment's guards, checks and delivery. Absent from an older agent. */
  alwaysOn?: Record<string, string>;
  /** What takes a right the caller does not have here, with the reason (stage 365). It is off for them
   *  whatever they switch, and in `disabled` too. Absent from an older agent. */
  held?: Record<string, string>;
  /** The shared dev profile's name, when nobody is signed in and the deployment set one (stage 126). */
  standIn?: string;
}

async function call(cfg: AgentConfig, path: string, init: RequestInit = {}, json = false): Promise<any> {
  return withTokenRetry(async () => {
    const r = await fetch(absoluteUrl(path, cfg), { ...init, credentials: CREDENTIALS, headers: authHeaders(cfg, json) });
    if (isAuthStatus(r.status)) {
      const body = await r.clone().json().catch(() => null);
      if (body?.reason !== 'switches_need_sign_in' && body?.reason !== 'installs_need_sign_in') {
        throw await authErrorFrom(r);
      }
    }
    const body = await r.json().catch(() => null);
    if (!r.ok) throw new Error(body?.error || `HTTP ${r.status}`);
    return body;
  });
}

export const SWITCHES_EVENT = 'iguide-tool-switches';

function announce(switches: ToolSwitches): ToolSwitches {
  try { globalThis.dispatchEvent?.(new CustomEvent(SWITCHES_EVENT, { detail: switches })); } catch { /* no window */ }
  return switches;
}

/** Null when the agent could not be asked (an older agent has no switches). */
export async function fetchToolSwitches(cfg: AgentConfig): Promise<ToolSwitches | null> {
  try { return (await call(cfg, '/agent/tool-switches')) as ToolSwitches; } catch { return null; }
}

export async function setToolSwitch(cfg: AgentConfig, pluginId: string, on: boolean): Promise<ToolSwitches> {
  return announce((await call(cfg, `/agent/tool-switches/${encodeURIComponent(pluginId)}`,
                              { method: 'PUT', body: JSON.stringify({ on }) }, true)) as ToolSwitches);
}

/** Install or uninstall a Market built-in for the caller's own turns (stage 182). */
export async function setToolInstall(cfg: AgentConfig, pluginId: string, installed: boolean): Promise<ToolSwitches> {
  return announce((await call(cfg, `/agent/tool-installs/${encodeURIComponent(pluginId)}`,
                              { method: 'PUT', body: JSON.stringify({ installed }) }, true)) as ToolSwitches);
}
