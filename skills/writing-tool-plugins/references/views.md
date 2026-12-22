# A view: a panel of your own in the user's page

A plugin can carry one page of HTML that the app shows beside the chat: a table editor, a chart,
a form the declared panels cannot express. Declare it in `plugin.json`:

```json
"view": {
  "title": "CSV editor",
  "entry": "view.html",
  "capabilities": ["files.read", "files.save"]
}
```

A package may be only a view (`plugin.json` and `view.html`, no `tool.py`, no `tests.json`), or a
view beside a tool. Start from the `view` template: `plugin_draft_start("view")`.

## What the page is

- **One self-contained file.** Put the script and the style inline. At most 256 KB.
- **It has no network.** A `<script src="https://...">`, a web font, an image from an address or a
  `fetch` does nothing: the frame blocks every request. The host refuses a page that loads a
  script, image or stylesheet from an address. Use plain JavaScript; there is no library to load.
- **It has no access to the app.** No cookie, no storage (`localStorage` throws), no way to read
  the page around it or to open a window. It cannot draw on the main map.
- **It cannot navigate.** A link or `location = ...` that leaves the page is blocked.

## Reaching the app: `iguide.call`

The host puts `iguide.call(type, params)` in the page. It returns a promise that resolves with the
answer or rejects with the host's reason. A request for a capability the manifest did not declare
is refused, so declare exactly what the page uses. The user reads the list before installing.

| Capability | Request | Answer |
|---|---|---|
| `files.read` | `iguide.call('files.list')` | `{ files: [{ id, name, kind }] }`: this conversation's files |
| `files.read` | `iguide.call('files.read', { id })` | `{ name, text }`. Text files only, at most 2 MB |
| `files.save` | `iguide.call('files.save', { name, text })` | `{ id, name }`. Saved as a new file attached to the conversation, which the agent can then read. At most 2 MB; the name ends in `.csv`, `.tsv`, `.txt`, `.json`, `.geojson` or `.md` |
| `composer.stage` | `iguide.call('composer.stage', { text })` | `{}`. Puts a question in the message box for the user to read and send. It is never sent for them |

`iguide.call('ready')` needs no capability and answers `{ title, capabilities }`.

Always catch a rejected call and show the reason in the page: a view that fails silently looks
broken.

## Parsing a file

`files.read` gives text. Parse it in the page. For CSV, handle a quoted field that contains a
comma, a doubled quote inside a quoted field, and both `\n` and `\r\n` line ends, and write the
same rules when saving. Do not split on commas alone.

## What the host checks, and what it cannot

The host checks the manifest and that the page is one self-contained file. There is no test to
pass and no grade to earn.

Where the deployment has a browser for it, `plugin_draft_test` also opens the page headless, in
the frame and under the policy the user's page gives it, with one sample file (`sample.csv`) in
the conversation. It picks the first option of each list and presses each button, then reports
under `view_check`: the page's own errors with their line (a `TypeError` or `ReferenceError` it
catches itself included, since a status line saying "Could not read it" is still a fault), the
requests it refused and why,
anything the policy blocked, and what it saved or staged. Any of the first three fails the test,
and `next` says which. A page that passes has opened and answered its own controls once, with one
file. It has not been read by the user, so the user's first look still matters.

Where `plugin_draft_test` reports no `view_check`, nothing opened the page: the user opens it and
sees whether it works. Say that plainly when you hand it over, and say what you did not try.

## Who can use it

Its author, at every version. For anyone else the page would run in their browser, so it opens for
them only at a version a moderator approved, which is what listing it for everyone takes. Someone
who got it by link has its tools until then, and not its page.

## After submitting

The draft waits under Tools > Installed. The user reads the page's source and its capabilities
on the card, installs it, and opens it with "Open its view".

**Without `view_check`, the first time it is opened is its first test.** When the user reports what they saw (an error
in the page, a button that stays disabled), fix that in `view.html` and submit again. If they had
already installed it, start from it with `plugin_draft_start(existing="<its name>")` when the
draft is not in this conversation, and tell them to press Update on its row.

Before submitting, read the page once for the faults a browser would show at once: an element
looked up by an id that no element has, a function called and never defined, a handler attached
before its element exists.
