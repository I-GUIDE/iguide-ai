# Frontend layout redesign: the brief

**Status:** decided by the maintainer on 2026-12-01. Built: step 1 in
[stage 145](agent-architecture-changes.md#stage-145), step 2 in
[stage 146](agent-architecture-changes.md#stage-146), step 3 in
[stage 147](agent-architecture-changes.md#stage-147). One measured change to this brief: with the
map open, the drawer starts below 1,018 px (where three columns stop fitting), not 760 px; stage
147 has the measurements. This document is the whole brief
for whoever builds it: the decisions, the design, the code it touches, the order of work and how
to check it. It was written against `dsh` at stage 141 (`178c90e9`) and the page deployed on the
prototype server at `60d0d3d6`.

**The drafts** are on a design canvas, private to the maintainer's account:
https://claude.ai/artifact/PX9r6bDCgvjwfxmnwkueeo. Its boards: *Today*, *A · Left panel*
(clickable), *A · Before a map is opened*, *A · Narrow window*, *B · Icon rail* (not chosen) and
*Controls*. Everything a builder needs from them is also written out below, so the canvas is a
picture of this text and not a second source.

## Why

Three things on the page are inconsistent. Each was read off the live page, not from the code.

1. **The top switcher looks like three views and is not.** The chat is always on screen. "Tools"
   and "Workflows" open a 320 px column on the left, and "Chat" means "close that column".
2. **History is a dropdown that covers the conversation it belongs to.** It is a 420 px overlay,
   top right, listing every past conversation over the chat.
3. **There are two switch styles.** The top switcher is a pill with one travelling glass lens
   (`.tabglass`, 460 ms). Installed/Market, the kind of rule, and where a skill comes from are
   loose pills (`.subtab`) with no lens and no motion.

## Decisions (settled, do not reopen)

- **Design A:** one left panel with three sections. Design B (an icon rail with a flyout) was
  considered and not chosen.
- **The left panel can be hidden,** from one toggle button at the left of the top bar. The panel
  has no "Hide" button of its own. *Revised by the maintainer on 2026-12-01, after it was built:
  while the panel is shown, the toggle sits at the top of the panel, left of the section tabs;
  only while it is hidden is the toggle in the top bar, at the same left edge
  ([stage 148](agent-architecture-changes.md#stage-148)). Revised again the same day, after
  using that: the toggle is back at the left of the top bar in both states, as first decided, and
  the top bar is flush with the panel and the chat column, as the draft drew it
  ([stage 150](agent-architecture-changes.md#stage-150)).*
- **"New conversation" sits directly below the search box** in the Chats section, full width. It
  is not in the top bar. With the panel hidden, or on another section, there is no visible way to
  start a conversation, and the maintainer declined a fallback (a top-bar icon or a shortcut).
- **The implementation is one ordinary reviewed change** by the session that owns the shell. It is
  not an admin-mode change: it edits the shell, and admin mode's first scope is one backend plugin
  package.

## The design

### Regions

```text
+--------------------------------------------------------------------------------+
| [panel toggle]  (mark) I-GUIDE AI                                   [settings] |  top bar
+----------------+-------------------------------------------+-------------------+
| Chats|Tools|Wf |                                           |                   |
|----------------|                                           |   transcript      |
| section        |          the pane (`main` slot):          |                   |
| content        |          the map, or a plugin's view      |                   |
| (scrolls)      |                                           |-------------------|
|                |                                           |   composer        |
+----------------+-------------------------------------------+-------------------+
   left panel                    pane                            chat
   320 px, hidable               flexible, min 360 px            460 px, min 380 px
```

- **Top bar.** Left to right: the panel toggle, the mark and name, a spacer, connection settings.
  The Chat/Tools/Workflows switcher and the History button leave it. The account badge of token
  mode stays where it is.
- **Left panel.** 320 px, white, a 1 px line on its right. At its top, the segmented control with
  the sections. Below it the open section, which scrolls on its own.
- **The pane.** Unchanged in this round: the `main` slot, one entry at a time.
- **Chat.** Unchanged, with one difference in the composer's buttons (below).
- **Before a map is opened** the pane is absent, and the chat is a centred column (maximum 820 px
  in the draft; today's rule is 900 px, keep today's) beside the left panel.

### The left panel's sections

**Chats** (new; this is History, moved):
- a search field, 44 px tall, pill, on the soft grey;
- "New conversation", full width, 44 px, directly below it;
- conversations grouped under **Today**, **Yesterday**, **Earlier**, newest first;
- each row: the title on one line with an ellipsis, and under it a line of counts ("2 messages ·
  1 layer"). The row of the open conversation has a pale green fill (`#eaf5f0`) and a bold title;
- everything the History overlay does today stays: opening a conversation, deleting one with its
  confirmation line, the delete being disabled where it is today, the empty state, and the note
  about where conversations are kept (it differs in token mode).

**Tools** (today's Tools column, restyled):
- Installed/Market as a segmented control, left aligned;
- "Yours" cards as today (name, kind, verification state, description, actions);
- built-in tools as rows with a **switch** in place of the checkbox and the "on" chip;
- rules, the compute environment and declared panels keep their places.

**Workflows:** today's column, unchanged apart from sitting under the shared control.

### Narrow windows

- **Below the width where three columns fit** (the draft uses 900 px; today's breakpoints are
  1180 px for a narrower column and 760 px for the drawer, keep those unless they prove wrong),
  the left panel is a drawer over the pane and chat, with a scrim behind it.
- The drawer closes when a conversation is opened, a workflow step is asked, or the scrim is
  pressed. `foldSidebarIfNarrow` already does the first two.

## The controls

**One rule:** one of several views is a segmented control; on or off is a toggle button; a
setting that stays is a switch. All three use the same lens, so a selected state looks the same
wherever it appears.

### Segmented control

This is today's top-bar switcher made into one shared component. Nothing about its look changes.

| Part | Value |
|---|---|
| Track | `var(--soft)` (`#f4f5f6`), 3 px inset, fully round |
| Lens | `linear-gradient(180deg, #158664, #127658)`, with the four shadows `.tabglass-lens` has today |
| Label | 13 px, weight 600; white on the lens, `#3d444c` off it (today `#5b6167`; either passes) |
| Motion | the lens travels: `transform` and `width`, 460 ms, `cubic-bezier(.22, 1.18, .36, 1)`, with the `tab-lens` squash at 45% |
| Reduced motion | no travel and no squash; the lens arrives in place (today's rule) |
| Height | 38 px segments in a 44 px track in the drafts. Today's is about 30 px; a taller one is a suggestion, not a decision |
| Roles | `role="tablist"` on the track, `role="tab"` and `aria-selected` on each segment, the lens `aria-hidden` |

- The white-on-green contrast is why the lens is a shade below `--brand`: the comment in
  `styles.css` gives 4.54:1 and 5.59:1 for the two stops. Keep those stops.
- Today's component measures the active tab and sizes the lens to it. Keep that: the drafts use
  fixed widths only because a drawing cannot measure.

**Where it replaces what exists:**

| Place | Today | File |
|---|---|---|
| Chats / Tools / Workflows | `.tabs` in the top bar | `components/TopNav.tsx` |
| Installed / Market | `.subtabs` | `components/PluginPanel.tsx` |
| Kind of rule | `.subtabs` | `components/RulesSection.tsx` |
| Where a skill comes from | `.subtabs.skill-from` | `components/SkillsSection.tsx` |

### Toggle button

- The existing 42 px circle (`.circle`). Off: white with a line border. On: the lens, with its
  top highlight and dark underside, in place of today's flat fill.
- **Green for something shown** (the left panel, the map). **Purple for a mode** that changes what
  the agent does (create mode): `linear-gradient(180deg, #6b5bd2, #5747b8)`.
- `aria-pressed` on each. The icon is the same in both states.
- The drafts draw these at 44 px. That is a suggestion.

### Switch

- For a built-in tool's "on for me". A 44 x 24 px track with a 20 px white knob; the track is
  `#158664` on and `#c3c9cf` off; the knob travels 20 px in 320 ms on the same curve.
- `PluginPanel.tsx` already renders `<input type="checkbox" role="switch">`, so this is a
  restyle of an existing control, with the "On for me" / "Off for me" text kept.

## What it changes in the code

Paths are under `map-ui-prototype/src/`. This is a reading of the code at stage 141, to save the
builder a search; the code is the authority.

- **`components/TopNav.tsx`:** the tab list and its lens move out, into a shared component. The
  History button goes. A panel toggle is added at the left. `TopNav.platform.tsx` (the
  `VITE_UI_VARIANT=platform` page) is a different header and is **not** part of this change.
- **A new shared component** for the segmented control, taking the items, the selected id and a
  change handler. The measuring, the `travelling` state and the `ResizeObserver` come with it.
- **`App.tsx`:**
  - `tab` no longer has a `'chat'` value that means "no column". It becomes "which section is
    open", and whether the panel is shown is a separate boolean. Today that boolean is
    `demoOpen`, and a closed column leaves a 40 px vertical rail (`.demoside.closed`,
    `.demorail`). The rail goes: a hidden panel takes no width.
  - `showHistory`, the `.history` overlay and its markup move into the Chats section. The
    session list, `refreshSessions`, `startNewSession` and the delete flow are the shell's and
    stay the shell's.
  - The open section and whether the panel is shown should persist with the other preferences
    (`prefs` in the `iguide-map-ui` local storage entry), so a reload does not reopen what the
    user closed.
- **The `tabs` slot** (`shell/plugin.ts`): its entry (`label`, `title`, `Sidebar`,
  `opensAtLoad`, `starters`) can stay as it is. What changes is its description and where its
  label is drawn: an entry is now a section of the left panel. **Chats is the shell's own
  section,** not a plugin's, and is always first.
- **`shell.hideSidebar` and `foldSidebarIfNarrow`** keep their meaning.
- **`components/PluginPanel.tsx`, `RulesSection.tsx`, `SkillsSection.tsx`:** `.subtabs` becomes
  the shared control. `PluginPanel.tsx` also gets the switch styling.
- **The "Hide" buttons go:** one in `PluginPanel.tsx` and two in `DemoPanel.tsx` (the Workflows
  column). The top bar's toggle replaces all three.
- **`plugins/map/index.tsx` and `plugins/tools/index.tsx`:** the composer's `.circle.map` and
  `.circle.create` take the lens when on.
- **`styles.css`:** `.tabs`, `.tab`, `.tabglass*` become the shared control's styles; `.subtab*`,
  `.history*` (as an overlay), `.demoside.closed` and `.demorail` go.

**Not touched:** the `main` slot and the pane, the chat column, the splitter, the map plugin's
store and turn handling, every backend file.

## Assumptions the drafts make, for the builder to confirm or change

- **Search filters the loaded list by title, in the page.** There is no search today and no route
  for one. Searching message text would need the server.
- **Grouping by day uses the conversation's last-updated time** in the browser's zone.
- **The panel is shown by default on a wide window and hidden on a narrow one,** on a first visit.
- **A section a plugin adds appears after Workflows.**

## Questions the maintainer answered

Asked on 2026-12-01. All three are answered.

1. **The first section's label. Decided (maintainer, 2026-12-01): "Chats".** "Conversations" does
   not fit a three-way control in 320 px (about 96 px a segment with three, 72 px with four). The
   segment's accessible name is its visible label, "Chats", and "Conversations" is its tooltip: a
   name that does not contain what the control shows fails WCAG 2.5.3 (raised when it was built,
   changed by the maintainer's decision the same day). The regions around the list, which show no
   label, are still named "Conversations".
2. **Create mode's colour. Decided (maintainer, 2026-12-01): purple stays.** Green for something
   shown, purple for a mode, as under "Toggle button".
3. **Four or more sections. Decided (maintainer, 2026-12-01): the control scrolls horizontally.**
   How it is built (the builder's reading of that decision, not part of it):
   - a segment keeps the width of its label: no label is cut or shrunk to make room;
   - the track scrolls sideways under the pointer, a wheel, a trackpad and touch, with no visible
     scrollbar;
   - the open segment is scrolled into view when it is chosen, at load, and when the window
     narrows;
   - the clipped edge fades, so it reads as more to the side;
   - the lens travels within the scrolled track, and the arrow keys move between segments, as a
     `tablist` does.
   With three sections nothing scrolls, so the first two steps of the work look as drawn.

## Later, and not part of this change

These were discussed and deliberately left out. They are recorded so the redesign does not close
them off.

- **Tabs in the pane.** A tab strip over the pane (Map, then one per open view), with the hidden
  ones kept alive. Today only the shown entry is mounted (`App.tsx`: "MOUNT the main pane only
  while it is shown"), so leaving a view loses its unsaved state and leaving the map loses its
  camera, and `viewStore` holds one page. The known trap is in that same comment: a map hidden
  with `display:none` "never fired `load`", so a kept-alive map has to stay sized and be moved
  out of sight.
- **Two panels at once.** A split inside the pane, for the map and one view together. Cramped
  with the left panel and the chat both open.
- **Events pushed into a view.** A view only gets answers to its own requests
  (`plugins/views/bridge.ts`), so it cannot learn that a file arrived or a turn ended. That would
  be a new declared capability beside `files.read`, `files.save` and `composer.stage`
  (`VIEW_CAPABILITIES` in `agent_runtime/sandboxed_plugins.py`, which the admin gate lists as a
  protected path).
- **Frontend plugins in admin mode.** The gate's scope is the backend package directory. A
  frontend plugin is also not one directory yet: adding one edits the list in
  `plugins/index.ts`. Discovery by directory and a grade from the base commit (the checks, the
  build, the recorded-turn screenshots) would come first.

## Order of work

Each step leaves a working page and can be deployed on its own.

1. **The shared segmented control.** *Built: [stage 145](agent-architecture-changes.md#stage-145).* Extract it from `TopNav.tsx` and use it for the three
   `.subtabs` places. Restyle the toggles and the switch. No layout change: the top bar and the
   History overlay stay as they are.
2. **The left panel.** *Built: [stage 146](agent-architecture-changes.md#stage-146).* Move the control from the top bar to the panel, add the panel toggle, turn
   History into the Chats section, remove the rail and the "Hide" button.
3. **The narrow-window drawer,** *built: [stage 147](agent-architecture-changes.md#stage-147),
   with the drawer below 1,018 px while the map is open.* Checked at the existing breakpoints.

## How to check it

- **The page's own checks** (`npm run check:*` in `map-ui-prototype`), `check:slots` and
  `check:shell` above all: the shell must still load no plugin code by a static import.
- **The recorded turns** (`python -m gis_harness.screenshots <run dir>`). Stage 134 held twelve
  turns to the same layers and near-identical pixels. Step 1 should keep the pixels outside the
  controls. Steps 2 and 3 change the layout, so the screenshots need new baselines; the **layers
  each turn draws must not change**.
- **In a browser, by hand,** since "the stream contains the event" has passed here while the map
  was broken:
  - a map turn still draws its layer with the panel shown and with it hidden;
  - hiding and showing the panel does not reload the map or lose its camera;
  - a conversation opened from Chats restores its messages and layers, and deleting one asks first;
  - a workflow started from its section starts a new conversation with its data;
  - a view opened from a tool's row still opens in the pane;
  - `?ui-without=map`, `?ui-without=tools` and `?ui-without=workflows` each still give a working
    page, with the control showing only the sections that exist;
  - the `VITE_UI_VARIANT=platform` build is unchanged;
  - with reduced motion the lens arrives without travelling;
  - the tab key reaches every control, and the control announces its selected segment.

## Done when

- Chats, Tools and Workflows are sections of one left panel, switched by one control, and the top
  bar holds no tabs and no History button.
- The panel hides to no width from the top bar, and stays hidden across a reload.
- There is one segmented-control component, used in all four places, and no `.subtab` rule left.
- The map, create and panel toggles share one on-state, and a built-in tool is switched with a
  switch.
- The recorded turns draw the layers they drew before.
- An entry in `docs/agent-architecture-changes.md` records the change and its reason, as this
  repository's rule requires.
