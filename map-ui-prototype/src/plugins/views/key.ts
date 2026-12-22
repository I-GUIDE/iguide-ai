/** The view's key in the `main` slot. Its own module, so the pane and the plugin share it
 *  without importing each other. */
export const KEY = 'view';

/** The button a row offers for a plugin's view (stage 297), or null. Its author opens or previews
 *  it, someone else who installed it opens it at a version a moderator approved, and a moderator
 *  opens the version they decide about (`review`). The server holds the same rule
 *  (user_skills.view_page). */
export function viewAction(item: {
  kind?: string; mine?: boolean; installed?: boolean; review?: string; view?: { held?: boolean } | null;
}): string | null {
  if (item.kind !== 'plugin' || !item.view) return null;
  if (item.mine && !item.installed) return 'Preview its view';
  return item.review || (item.installed && (item.mine || !item.view.held)) ? 'Open its view' : null;
}
