/** The view's key in the `main` slot. Its own module, so the pane and the plugin share it
 *  without importing each other. */
export const KEY = 'view';

/** The button a row offers for a plugin's view (stage 297), or null. Its author opens or previews
 *  it; someone else who installed it opens it once a moderator reviewed that version; a moderator
 *  may review a listed one. The server holds the same rule (user_skills.view_page). */
export function viewAction(item: {
  kind?: string; mine?: boolean; installed?: boolean;
  view?: { held?: boolean; reviewable?: boolean } | null;
}): string | null {
  if (item.kind !== 'plugin' || !item.view) return null;
  if (item.mine) return item.installed ? 'Open its view' : 'Preview its view';
  if (item.installed && !item.view.held) return 'Open its view';
  if (item.view.reviewable) return 'Review its view';
  return null;
}
