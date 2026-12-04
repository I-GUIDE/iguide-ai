# Case study: a user asks for a CSV viewer and editor panel

The test the plugin system was given on 2026-12-01: can a user, with no access to the
repository, get a new panel in the interface by asking for it? The request was a CSV viewer and
editor. This records what the system lacked, what was built for it (architecture stage 139), how
the run went, and what it shows about the design.

![The CSV editor a user's create-mode turn wrote, in the pane beside the chat](csv-view-editor.png)

## What the system could not do before

| Need | State before | Built |
|---|---|---|
| A user's code in the page | Not allowed at all. A user's plugin ran only in the code sandbox, and its interface was at most a declared panel: a few inputs and a button | A plugin may carry a **view**: one `view.html` the page shows in a sandboxed frame |
| Somewhere to show it | The pane beside the chat had one occupant, the map | The `main` slot is keyed: the map and a view take turns in it |
| A way to reach conversation files from a page | None | Three requests the frame can make (`files.read`, `files.save`, `composer.stage`), each allowed only if the manifest declares it |
| A button to open it | The Tools list drew fixed buttons | The tools plugin declares a slot for row actions; the views plugin adds "Open its view" |
| Create mode writing one | Templates for a tool, a guard and a subagent | A `view` template and a guide topic |
| A fix to something already installed | Refused: an installed plugin could not be resubmitted | Stored as a new version; the user's installed copy moves only when they press Update |

The last row was found by the run itself, below.

## The boundary, and how it was measured

A view is code its author wrote running in someone's browser, and the page around it is signed
in as that person. So the frame must give it nothing the page has. Before choosing the shape,
every way out was tried in Chromium from a probe page, with an outside server counting requests:

| Attempt | Sandboxed frame with its own content policy | ...inside a host frame that allows no frame addresses (the design) |
|---|---|---|
| Read the cookie, storage, the parent page | blocked | blocked |
| `fetch`, XHR, image, beacon, WebSocket, form, stylesheet, script, prefetch | blocked | blocked |
| Open a window, navigate the top page or the parent | blocked | blocked |
| Navigate itself to an address carrying data | **reached the outside server** | blocked |

A frame's own policy does not govern where it navigates; its parent's does. So the view sits in
a second frame the host writes, whose policy is `frame-src 'none'`, and that last request stopped.

The same probe was then installed as a real plugin and opened in the app, declaring only
`composer.stage`. It could not read the cookie or storage, reach the app's own API, or reach the
outside server by any of 19 routes; its requests for files were refused with the reason, and
an unknown request type was refused. The page stayed the app and opened no window.

**Not measured:** WebRTC. The frame could create a peer connection and gather a local candidate.
The probe's outside server listened only for HTTP, so whether a STUN request left the machine was
not observed. Chromium does not support the content-policy directive that would block it.

## The run

Local agent, Lumen deepseek-v4-flash, the single loop. A new conversation, create mode on:

> Make me a CSV viewer and editor panel. It should open one of this conversation's CSV files as a
> table, let me edit a cell, add a row, delete a row and sort by a column, and save the edited
> table as a new CSV file.

**First turn, 106 s.** The agent searched the gallery, started from the view template, wrote a
7,841-character page with its own CSV parser and writer, declared `files.read` and `files.save`
(not `composer.stage`, which it did not use), passed the host's checks and submitted. Its answer
said plainly that a view cannot be run by the host and that it had not opened it.

The card under Tools showed the page's whole source and, in words, what installing allows. The
user installed it and opened it on an uploaded `cities.csv`.

**It failed on first use.** Picking the file showed "Could not read it: Cannot set properties of
null (setting 'textContent')", and Save stayed disabled. The page wrote a row count to an element
it never created. Nothing the host checked could have caught this: the host does not run a view.

**Second turn, a new conversation, 101 s.** The user pasted the error and asked for a fix. The
first attempt to store the fix would have been refused: the store did not accept a new version of
a plugin its owner had already installed. That rule existed so an agent could not change what
the user approved. It now stores the fix as a new version, and the installed copy stays where it
is until the user presses Update, after reading the new page on the card. The agent started from
the stored tool (`plugin_draft_start(existing="csv-table-editor")`), removed the one bad line,
then checked in the sandbox that every id the script looks up exists in the page, and submitted.

**After Update, everything worked:** the table opened (4 rows × 4 columns, a quoted comma intact);
a cell edit, a numeric sort and its reverse, a deletion and a new row with quotes and a comma in
it all held. Save wrote `cities_edited.csv` into the conversation, with CRLF line ends and correct
quoting. Asked about it, the agent read the new file in 15 s and quoted the awkward note exactly.

## What it shows

- **The slots carried it.** Showing a user's page beside the chat needed no change to the shell's
  layout code: a second entry in the `main` slot, one button through a slot the tools plugin
  declared, and four new shell functions (list, read, upload, which pane is open).
- **The frame is the security, not the review.** The page's code was never trusted. What the user
  approves is a short list in words, and the host refuses anything outside it.
- **Create mode wrote a working editor in two turns,** and the second was needed because nothing
  ran the page before the user did. The agent's own check in the second turn (every looked-up id
  exists) is now in the guide as something to do before submitting.
- **The store's approval rule needed a second form.** "An agent cannot change what you installed"
  had been implemented as "an agent cannot submit again", which leaves a broken tool unfixable.
  Approval is now the Update button.

## What is still missing

- **The host cannot test a view.** Built since as stage 208: create mode's test opens the page
  headless with a fake bridge and one sample file, and presses its controls. A first build listened
  only for uncaught errors and missed this run's bug, because the page caught the TypeError itself.
  With the debugger watching caught exceptions it reports it: "TypeError: Cannot set properties of
  null (setting 'textContent')", line 17, caught by the page.
- **WebRTC from the frame** is unmeasured (above).
- **Only the author can use a view.** Sharing waits for a review step for shared plugins.
- **A view cannot draw on the map,** by design. A plugin that wants a new kind of layer asks for
  it as a host feature.
