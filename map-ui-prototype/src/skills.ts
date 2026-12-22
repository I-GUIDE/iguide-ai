// Users' skills (architecture stage 115): the client for /agent/skills.
//
// A skill is a SKILL.md and its files in the Agent Skills format, stored per user on the agent
// (agent_runtime/user_skills.py). The rules live there: who may see a skill, the checks, the
// version an install is pinned to. This module only asks and reports what it was told.

import { type AgentConfig, CREDENTIALS, absoluteUrl, authHeaders } from './agentClient';
import { authErrorFrom, isAuthStatus, withTokenRetry } from './auth';

export interface SkillIssue { level: 'error' | 'warning'; message: string }

export interface PluginVerification {
  grade?: 1 | 2 | 3 | null; ran_at?: string; cases?: { name: string; ok: boolean }[];
  /** Grade 1 (stage 128): results the source itself reports, which the host found in the source at
   *  this commit and a passing test checks. */
  /** What grade 1 was checked against: a repository at a commit (stage 128), or the host's copy
   *  of a paper create mode read, by its text's sha256 (stage 235). */
  reproduces?: { repo?: string; commit?: string; paper?: string;
                 claims: { case: string; path?: string; quote: string }[] };
  /** A claim the host could not check because the source could not be reached. */
  reproduction_unchecked?: string;
  /** Made from a paper or repository, and no test reproduces a result it reports (stage 238). */
  not_reproduced?: string;
  /** The plugin is only a view: a page the host does not run, so there was nothing to test. */
  view_only?: boolean;
}

export interface SkillView {
  id: string;
  /** A skill (text) or a sandboxed tool plugin (code that runs in the sandbox, stage 121). */
  kind: 'skill' | 'plugin' | 'agent';
  /** A subagent definition's tools (null: every tool the turn has) and step cap (stage 130). */
  agent?: { tools?: string[] | null; max_steps?: number | null };
  /** A plugin's tool name. */
  tool?: string;
  /** What the host found when it ran the plugin's own tests. */
  verification?: PluginVerification;
  /** Hooks a plugin declares (stage 123): a guard asked before calls to the named tools, and a
   *  check on the finished answer. Both run only in the sandbox. */
  hooks?: { before_tool?: { function: string; tools?: string[] }; answer_check?: { function: string } };
  /** Where the method and the tests' expected values come from, as its author declared it (stage
   *  127). A statement to read, not something the host verified. */
  provenance?: { from?: string; note?: string; repo?: string; commit?: string; path?: string; doi?: string; url?: string };
  /** Submitted by create mode and not yet installed by its owner. */
  draft?: boolean;
  pluginJson?: string;
  entrySource?: string;
  testsJson?: string;
  /** A view the plugin carries (stage 139): a page of its author's, shown in a sandboxed frame,
   *  and what it may ask the app to do. Only its author can open it. */
  view?: {
    title: string; entry: string; capabilities: { id: string; allows: string }[];
    /** A moderator reviewed the view at the caller's version (stage 297). */
    reviewed?: boolean;
    /** Installed by someone else at a version nobody reviewed: its page does not open for them. */
    held?: boolean;
    /** The caller is a moderator and it is listed: they may open its latest version to review it. */
    reviewable?: boolean;
  };
  /** The hosts a tool plugin's code fetches from (stage 254): declared, never granted by
   *  installing; `allows` is the server's sentence for the card. */
  network?: {
    hosts: string[]; allows: string;
    /** Declared hosts the user allowed for this plugin only (stage 193.12). */
    allowed?: string[];
    /** What each declared host reaches now, for the user who installed it. */
    status?: { declared?: string[]; reachable?: string[]; not_reachable?: string[];
               granted_for_this_plugin?: string[]; why?: string };
  };
  /** A plugin's layer rules (stage 220): the installed version's, checked by the host. */
  layerRules?: import('./plugins/map/layerRules').LayerRule[];
  /** Subagent definitions and skills a tool plugin carries (stage 234); they join the installer's
   *  turns with it. */
  agents?: { name: string; description: string; tools?: string[] | null }[];
  skills?: { name: string; description: string }[];
  /** A panel the plugin declares (stage 222), of the version installed; drawn by the page. */
  panel?: import('./panels').PanelDecl;
  /** The view's page, on a single plugin's card: what will run in the frame. */
  viewSource?: string;
  name: string;
  description: string;
  /** A handle derived from the owner's id; the id itself never leaves the server. */
  author: string;
  /** The latest version: the first 16 hex digits of a hash over the skill's files. */
  version: string;
  mine: boolean;
  visibility: 'private' | 'link' | 'public';
  installed: boolean;
  /** Installed and switched on for the caller's own turns (stage 185). Absent from an older
   *  agent, where every install is on. */
  on?: boolean;
  /** The version this user installed, which an edit does not move. */
  installedVersion?: string | null;
  updateAvailable: boolean;
  /** Where a tool plugin's calls run for this user: `sandbox`, or a runner such as `hub`, their
   *  own JupyterHub server (stage 193.11). Elsewhere than the sandbox only for their own plugin. */
  runsOn?: string;
  /** Where it could run for this user now; just `sandbox` for someone else's plugin. */
  runsOnChoices?: string[];
  /** `language` is set for a file under scripts/ (stage 292): what will run in the sandbox. */
  files: { path: string; bytes: number; language?: string }[];
  bytes: number;
  license?: string;
  compatibility?: string;
  issues: SkillIssue[];
  /** Owner only. */
  shareToken?: string | null;
  takenDown?: boolean;
  /** A moderator verified this version while it is listed (stage 224). An edit ends it. */
  verified?: boolean;
  /** The caller has an open report on it; absent for its owner and for nobody signed in. */
  reportedByMe?: boolean;
  /** The SKILL.md text, on a single skill's view. */
  skillMd?: string;
  /** Where it came from: an upload, or a GitHub repository at a commit (stage 116). */
  source?: SkillSource;
}

export interface SkillSource {
  kind: 'upload' | 'github';
  repo?: string;
  path?: string;
  ref?: string;
  commit?: string;
  license?: string;
  url?: string;
}

export interface GithubPreview {
  repo: string;
  ref: string;
  path: string;
  commit: string;
  license: string;
  /** Each skill's own licence (stage 257): its licence file, its front matter, or the repository's;
   *  `shareable` only for a licence the host recognises as open. */
  skills: { path: string; name: string; description: string; ok: boolean; issues: SkillIssue[]; url: string;
            license?: string; license_file?: string; shareable?: boolean }[];
}

export interface GithubCheck { current: string; latest: string; changed: boolean; version?: string; note?: string; url?: string }

export interface SkillListing {
  mine: SkillView[];
  installed: SkillView[];
  market: SkillView[];
  canCreate: boolean;
  /** Whether they may share what they made; absent from an older agent, where everyone may. */
  canShare?: boolean;
  /** What someone signed in may not do here, why, and whether an admin could open it to them; and the right they
   *  asked for and wait for an answer about (stage 365). */
  notOpen?: Record<string, { why: string; ask: boolean }>;
  asked?: string;
  /** The caller is a moderator: the Market shows the reports queue and Verify (stage 224). */
  canModerate?: boolean;
  limits?: Record<string, number>;
  /** Whether this deployment uses subagents at all; an installed definition is idle when not. */
  subagentsEnabled?: boolean;
  /** The caller's unread notices, newest first (stage 291). */
  notices?: SkillNotice[];
  unread?: number;
  /** For a moderator: items with open reports, and reports since they last read the queue. */
  moderation?: { open: number; new: number };
}

/** What a moderator did to one of the caller's items. Never who reported it, or why. */
export interface SkillNotice {
  id: string;
  at: string;
  kind: 'taken_down' | 'restored' | 'verified' | 'badge_removed';
  skill: { id: string; name: string };
  text: string;
}

/** A refusal that carries the checks' reasons, so the panel can list them. */
export class SkillRefused extends Error {
  constructor(message: string, readonly issues: SkillIssue[] = []) { super(message); }
}

async function call(cfg: AgentConfig, path: string, init: RequestInit = {}, json = false): Promise<any> {
  return withTokenRetry(async () => {
    const r = await fetch(absoluteUrl(path, cfg), {
      ...init, credentials: CREDENTIALS, headers: authHeaders(cfg, json),
    });
    // "Nobody to own this with" (a mode that identifies nobody) is not an expired session; only
    // the session refusals go to the sign-in flow.
    if (isAuthStatus(r.status)) {
      const body = await r.clone().json().catch(() => null);
      if (body?.reason !== 'skills_need_sign_in') throw await authErrorFrom(r);
    }
    const body = await r.json().catch(() => null);
    if (!r.ok) throw new SkillRefused(body?.error || `HTTP ${r.status}`, body?.issues || []);
    return body;
  });
}

const enc = encodeURIComponent;

/** Null when the server could not be asked, which must not read as "you have none". */
export async function listSkills(cfg: AgentConfig): Promise<SkillListing | null> {
  try {
    const body = await call(cfg, '/agent/skills');
    return Array.isArray(body?.mine) ? (body as SkillListing) : null;
  } catch { return null; }
}

export async function getSkill(cfg: AgentConfig, id: string): Promise<SkillView> {
  return call(cfg, `/agent/skills/${enc(id)}`);
}

export interface ViewPage {
  id: string; name: string; version: string; title: string; capabilities: string[]; html: string;
  /** The author's own latest version, not installed (stage 167). */
  preview?: boolean;
  /** Opened by a moderator to review it, not installed (stage 297). */
  review?: boolean;
}

/** The page of a plugin's view: the version the caller installed, or, for its author, the latest
 *  version as a preview before installing it. */
export async function getViewPage(cfg: AgentConfig, id: string): Promise<ViewPage> {
  return call(cfg, `/agent/skills/${enc(id)}/view`);
}

/** A new skill from a zip of its directory, or from pasted SKILL.md text. */
export async function createSkill(cfg: AgentConfig, source: File | string, asAgent = false): Promise<SkillView> {
  if (typeof source === 'string') {
    const body = asAgent ? { agentMd: source } : { skillMd: source };
    return call(cfg, '/agent/skills', { method: 'POST', body: JSON.stringify(body) }, true);
  }
  const fd = new FormData();
  fd.append('file', source, source.name);
  return call(cfg, '/agent/skills', { method: 'POST', body: fd });
}

/** What a fetch from a GitHub repository would bring; stores nothing. */
export async function previewGithub(cfg: AgentConfig, url: string, ref = '', path = ''): Promise<GithubPreview> {
  return call(cfg, '/agent/skills/github/preview', { method: 'POST', body: JSON.stringify({ url, ref, path }) }, true);
}

/** Fetch one skill from a repository, pinned to the commit its ref names now. */
export async function importGithub(cfg: AgentConfig, url: string, path: string, ref = ''): Promise<SkillView> {
  return call(cfg, '/agent/skills/github', { method: 'POST', body: JSON.stringify({ url, path, ref }) }, true);
}

export async function checkGithub(cfg: AgentConfig, id: string): Promise<GithubCheck> {
  return call(cfg, `/agent/skills/${enc(id)}/github/check`, { method: 'POST' });
}

export async function updateFromGithub(cfg: AgentConfig, id: string): Promise<SkillView> {
  return call(cfg, `/agent/skills/${enc(id)}/github/update`, { method: 'POST' });
}

export async function deleteSkill(cfg: AgentConfig, id: string): Promise<void> {
  await call(cfg, `/agent/skills/${enc(id)}`, { method: 'DELETE' });
}

export async function installSkill(cfg: AgentConfig, id: string, version?: string): Promise<SkillView> {
  return call(cfg, `/agent/skills/${enc(id)}/install`,
              { method: 'POST', body: JSON.stringify(version ? { version } : {}) }, true);
}

export async function uninstallSkill(cfg: AgentConfig, id: string): Promise<void> {
  await call(cfg, `/agent/skills/${enc(id)}/install`, { method: 'DELETE' });
}

/** Switch an installed skill, tool or subagent on or off for the caller's own turns, keeping the
 *  install (stage 185). */
export async function setSkillOn(cfg: AgentConfig, id: string, on: boolean): Promise<SkillView> {
  return call(cfg, `/agent/skills/${enc(id)}/switch`, { method: 'PUT', body: JSON.stringify({ on }) }, true);
}

/** Where the user's own installed tool plugin runs: the sandbox, or e.g. their JupyterHub
 *  (stage 193.11). */
export async function setSkillRunsOn(cfg: AgentConfig, id: string, where: string): Promise<SkillView> {
  return call(cfg, `/agent/skills/${enc(id)}/runs-on`, { method: 'PUT', body: JSON.stringify({ where }) }, true);
}

/** The hosts a plugin declared that the user allows it to reach, for it only (stage 193.12). */
export async function setSkillHosts(cfg: AgentConfig, id: string, hosts: string[]): Promise<SkillView> {
  return call(cfg, `/agent/skills/${enc(id)}/hosts`, { method: 'PUT', body: JSON.stringify({ hosts }) }, true);
}

export async function setSkillPublic(cfg: AgentConfig, id: string, on: boolean): Promise<SkillView> {
  return call(cfg, `/agent/skills/${enc(id)}/publish`, { method: on ? 'POST' : 'DELETE' });
}

/** The share link's token, made on first use. */
export async function shareSkill(cfg: AgentConfig, id: string): Promise<string> {
  const body = await call(cfg, `/agent/skills/${enc(id)}/share`, { method: 'POST', body: '{}' }, true);
  return String(body?.shareToken || '');
}

export async function unshareSkill(cfg: AgentConfig, id: string): Promise<void> {
  await call(cfg, `/agent/skills/${enc(id)}/share`, { method: 'DELETE' });
}

export async function openSharedSkill(cfg: AgentConfig, token: string): Promise<SkillView> {
  return call(cfg, '/agent/skills/open', { method: 'POST', body: JSON.stringify({ token }) }, true);
}

export function skillExportUrl(cfg: AgentConfig, id: string): string {
  return absoluteUrl(`/agent/skills/${enc(id)}/export`, cfg);
}

/** The address a link reader opens: the page with the skill's share token. */
export const SKILL_SHARE_PARAM = 'skill';

export function skillShareUrl(token: string, href: string = location.href): string {
  const u = new URL(href);
  u.search = '';
  u.hash = '';
  u.searchParams.set(SKILL_SHARE_PARAM, token);
  return u.toString();
}

export function skillTokenFrom(href: string = location.href): string | null {
  try {
    const t = new URL(href).searchParams.get(SKILL_SHARE_PARAM);
    return t && /^[A-Za-z0-9_-]{8,64}$/.test(t) ? t : null;
  } catch { return null; }
}

/** The address without the skill's share token, so a reload does not open the link again. */
export function withoutSkillToken(href: string = location.href): string {
  const u = new URL(href);
  u.searchParams.delete(SKILL_SHARE_PARAM);
  return u.toString();
}

// --- reports, the moderators' queue and the Verified badge (stage 224) ------------------------

/** One item in the moderators' queue. A report is its reason and time; the server never says who. */
export interface ReportItem {
  skill: SkillView;
  open: number;
  reports: { reason: string; at: string }[];
}

export const REPORT_MAX_CHARS = 500;

export async function reportSkill(cfg: AgentConfig, id: string, reason: string): Promise<SkillView> {
  return call(cfg, `/agent/skills/${enc(id)}/report`, { method: 'POST', body: JSON.stringify({ reason }) }, true);
}

export async function listReports(cfg: AgentConfig): Promise<ReportItem[]> {
  const body = await call(cfg, '/agent/skills/reports');
  return Array.isArray(body?.items) ? body.items : [];
}

export async function resolveReports(cfg: AgentConfig, id: string, action: 'dismiss' | 'takedown'): Promise<{ closed: number; takenDown: boolean }> {
  return call(cfg, `/agent/skills/${enc(id)}/reports/resolve`, { method: 'POST', body: JSON.stringify({ action }) }, true);
}

export async function setSkillVerified(cfg: AgentConfig, id: string, on: boolean): Promise<{ verified: boolean }> {
  return call(cfg, `/agent/skills/${enc(id)}/verify`, { method: on ? 'POST' : 'DELETE' });
}

/** Mark the caller's notices read: those named, or all (stage 291). */
export async function markNoticesRead(cfg: AgentConfig, ids?: string[]): Promise<{ read: number }> {
  return call(cfg, '/agent/skills/notices/read', { method: 'POST', body: JSON.stringify(ids ? { ids } : {}) }, true);
}
