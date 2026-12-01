// Which chrome this build wears. ONE source of truth, imported by both the header and the
// starter prompts so they can never disagree.
//
//   VITE_UI_VARIANT=platform   the ORIGINAL prototype page — I-GUIDE platform chrome,
//                              "Knowledge Elements", the generic starter prompts
//   (unset, default)           the rs-embed deployment from issue #20
//
// To switch back:
//   VITE_UI_VARIANT=platform npm run dev     (or `npm run build`)
//
// Written as a DIRECT string comparison on purpose. Vite inlines import.meta.env at build time,
// so `"platform" === "platform"` constant-folds and Rollup drops the branch that is not built —
// the unused variant is not shipped. An earlier version wrapped this in `?? 'rsembed'` and
// `.toLowerCase()`, which is not statically analysable: both variants then survived in every
// bundle, verified by grepping dist/ for each one's marker strings.
export const isPlatformVariant = import.meta.env.VITE_UI_VARIANT === 'platform';

// Which surface of the app is showing: Chat, Plugins (what the agent has installed, and the
// market), and Workflows (the step-by-step examples; `demos` is its id from when the tab was
// called Demos, kept so a share link and the saved state still mean the same tab).
//
// The satellite-embedding operations had a tab of their own, `rs`. rs-embed is a plugin, so its
// panel now opens from its row under Plugins > Installed.
//
// The tabs beside Chat come from frontend plugins now (the `tabs` slot, stage 136), so a tab's id
// is a string: `chat`, or the key a plugin registered. `plugins` and `demos` are the ids the
// Tools and Workflows plugins keep.
export type AppTab = string;

export type UiVariant = 'platform' | 'rsembed';
export const UI_VARIANT: UiVariant = isPlatformVariant ? 'platform' : 'rsembed';
