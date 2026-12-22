// `?try=<run id>` (architecture stage 345): this page, opened on the agent that was made from an
// admin run's change, so an admin can use a change before anyone merges it.
//
// The page itself is the deployed one, and so is who may use it: the deployed agent checks the
// admin and passes each request on to the changed agent (`agent_runtime/admin_try.py`). What
// differs is where the agent's paths are answered, and that the browser keeps nothing: no
// conversation, no setting.

export function tryRunIn(search: string): string | null {
  const id = new URLSearchParams(search).get('try') || '';
  return /^[0-9a-f]{12}$/.test(id) ? id : null;
}

/** The run whose change this page is trying, or null on an ordinary page. */
export const TRY_RUN: string | null = typeof location === 'undefined' ? null : tryRunIn(location.search);

/** Where one of the agent's paths is answered. Admin mode's own stay with the deployed agent. */
export function tryPath(path: string, run: string | null = TRY_RUN): string {
  return run && /^\/agent\/(?!admin\/)/.test(path) ? `/agent/admin/changes/${run}/try${path}` : path;
}
