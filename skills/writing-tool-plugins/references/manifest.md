# plugin.json

```json
{
  "format": 1,
  "name": "feature-summary",
  "description": "What the package is for, in a sentence or two.",
  "license": "MIT",
  "requirements": [],
  "tool": {
    "name": "feature_summary",
    "description": "What the tool computes and when to use it. The model reads this to choose.",
    "parameters": {
      "layer": {"type": "file", "description": "A GeoJSON file of the conversation."},
      "label": {"type": "string", "description": "A name for the output.", "default": "features"}
    }
  },
  "provenance": {"from": "description", "note": "Where the method and the expected values come from."}
}
```

| Field | Rule |
|---|---|
| `format` | The version of this package format, which is 1. An agent that reads only older ones refuses the package and says why. Without it, 1 |
| `name` | Lowercase letters, digits and single hyphens, at most 64 characters |
| `description` | 1 to 1024 characters |
| `license` | The licence the code is offered under. Leave `""` when you cannot grant one |
| `tool.name` | 3 to 48 lowercase letters, digits and underscores. Not the name of a tool this agent already has |
| `tool.description` | 1 to 1024 characters |
| `tool.parameters` | At most 12. Each name is a lowercase identifier |
| parameter `type` | `string`, `number`, `integer`, `boolean` or `file` |
| parameter `default` | Makes the parameter optional. Without it the parameter is required |
| `entry` | Optional. The Python file, `tool.py` unless you name another |
| `requirements` | pip names, only for packages the sandbox lacks |
| `provenance` | Optional. See `references/sources.md` |
| `network` | Optional. `{"hosts": [...]}`: 1 to 10 host names the tool's code fetches from |

A structured value has no type of its own. Pass it as a `string` holding JSON and parse it in
`run`, or split it into separate parameters.

The deployed sandbox image has numpy, pandas, scipy, geopandas, shapely, pyproj, rasterio and
fiona, so a plugin that uses those lists no requirements. If an import fails in the test run, add
that package. Each requirement is installed before the tests run, which makes the first run slower. In a package
with hooks it is installed for every call that a hook looks at, so write hooks with Python's own library.

A tool runs in the sandbox, which has no network on most deployments. So take data as a `file`
parameter: it is fetched or attached first, and the tool reads it, on every deployment. Where the
user has a JupyterHub, a tool of their own can run there instead, with that server's network (Tools >
Installed, in the tool's settings). Where a deployment does give code a network, a tool reaches only
the hosts it declares in `network`, and only those that the user's own settings allow or the user
approves (`request_network_host`). Installing the tool grants nothing. The host's tests always run
offline, so a case must not need the network: test the parsing on a file in `tests/`.

## Layer rules

A plugin can manage the user's map instead of computing something: rules the map applies to each
layer as it arrives. They are data, not code. A plugin made only of `layer_rules` has no
`tool.py` and no `tests.json`, and the host reads every value when it checks the draft.

```json
{
  "name": "tidy-map",
  "description": "Groups OpenStreetMap results and keeps only the newest one visible.",
  "license": "MIT",
  "layer_rules": [
    {"when": {"tool": "overpass_search"}, "group": "OpenStreetMap", "hide_older": true},
    {"when": {"label": "buffer"}, "color": "orange", "opacity": 0.3}
  ]
}
```

| Field | Rule |
|---|---|
| `layer_rules` | 1 to 20 rules, applied in order to each new layer |
| `when` | Optional. Any of `tool` (the tool that made the layer), `source` (`analysis`, `overpass`, `kb`, `upload`) and `label` (a part of the layer's name, any case). Every condition given must hold. Without `when`, the rule applies to every layer |
| `group` | Put the layer in the group of this name |
| `color` | One colour for a vector layer: a name (red, orange, yellow, green, teal, cyan, blue, purple, magenta, pink, brown, gray, black, white) or `#rrggbb`. An image layer keeps its own |
| `opacity` | 0 to 1: the fill of a vector layer, the whole of an image |
| `hide_older` | `true` hides the layers already on the map that the same rule matched, so only the newest shows |

A rule needs at least one of `group`, `color`, `opacity` and `hide_older`. Rules apply only for the
user who installed the plugin and switched it on.

## A panel

A plugin can give the user buttons: a panel under Tools > Installed, opened from the plugin's row
and drawn above the message box. It is data the page draws with its own controls, in the same
shape as the agent's built-in panels. A plugin made only of a panel has no `tool.py` and no
`tests.json`.

`slot` says where it goes: `composer` (above the message box), `sidebar` (also above the message
box for a user's plugin), `map`, a card over the map's top right that stays open while the user
moves between tabs, or `answer`, a block under each answer whose turn ran the plugin's tool. Choose
`map` for a legend or a layer list. A page without a map draws a `map` panel above the message box.
An `answer` panel needs the plugin's own tool, is not opened from Tools, and its tables show that
turn's result of the tool without a button (a `table` names the plugin's tool).

```json
{
  "name": "ring-buffer",
  "description": "Buffers the last layer by a distance, with buttons for it.",
  "license": "MIT",
  "tool": {"name": "ring_buffer", "description": "...", "parameters": {"distance_m": {"type": "number", "description": "metres"}}},
  "panel": {"title": "Buffer", "slot": "composer", "elements": [
    {"type": "input", "id": "dist", "label": "Distance (m)", "placeholder": "500"},
    {"type": "button", "label": "Ask for it", "action": "prompt",
     "template": "Buffer the last layer by {dist} m and put it on the map."},
    {"type": "button", "label": "Run it", "action": "tool", "tool": "ring_buffer",
     "args": {"distance_m": "{dist}"}},
    {"type": "button", "label": "Hide buffers", "action": "map",
     "map": {"action": "hide", "layers": {"tool": "ring_buffer"}}}
  ]}
}
```

| Element | What it is |
|---|---|
| `text` | A line of text, up to 500 characters |
| `input` | A one-line field: `id` (lowercase), `label`, optional `placeholder` and `default`. Optional `kind`: `text` (the default), `number`, `date` (YYYY-MM-DD) or `area`; a number or date may give `min` and `max` |
| `choice` | 1 to 12 `options` of `{value, label}`, optional `default` |
| `button`, `action: "prompt"` | Puts `template` in the message box, with each `{id}` filled from the fields; the user reads it and sends it |
| `button`, `action: "tool"` | Runs this plugin's own tool now, without a model step. `args` maps the tool's parameters to values or `{id}` text. Only this plugin's tool, and only its parameters |
| `table` | The latest result of this panel's own tool button, as a table: `tool` (the tool a button of the panel runs), optional `rows` (the result's list of objects, dotted for a nested one; without it the result is one row), `columns` (1 to 8 of `{key, label}`, a key dotted for a nested field), optional `label` |
| `button`, `action: "map"` | Changes layers already on the map. `map.action` is one of show, hide, show_only, remove, bring_to_front, send_to_back, zoom_to, group (with `label`), ungroup, opacity (with `value`, 0 to 1), color (with `#rrggbb`). `map.layers` names the layers by `tool` (a name or a list), `source`, `label` (a part of it) or `group` |
| `layers` | The layers on the map that `layers` names (as a map button names them), each with a switch to show or hide it and a button to zoom to it; optional `label`. No `{id}` text: it shows what is on the map |
| `legend` | The legends of the layers `layers` names: each layer's classes, or its one colour; optional `label`. No `{id}` text |

A typed field's value is checked twice: the page says what is wrong under the field and keeps the
button off, and the host checks it again when a button runs your tool. When a tool button's
argument is exactly one typed field (`"radius_km": "{radius}"`), your tool gets a number for a
`number` field, `YYYY-MM-DD` for a `date`, and `west,south,east,north` in degrees for an `area`.
On a page with the map, an area field has a "Use drawn area" button that takes the region the user
drew; it has no default. Inside longer text (`"note": "around {day}"`) a field is plain text.

`title` is up to 60 characters, a panel has 1 to 30 elements, and a field's `id` must come before
any button that names it. A panel is elements only: the page's own widgets are not offered to a
plugin. A tool button runs through the same path as the agent's call, with the user's guards, and
the conversation's record shows it.

## Subagents and skills a plugin carries

A plugin can carry subagent definitions and skills that belong with its tool, for example a flood
depth tool, a "hydrology reviewer" subagent and a guide to reading the depth grid. Each is a file
of the same shape the store keeps on its own, in a directory named after it:

```json
{
  "agents": ["hydrology-reviewer"],
  "skills": ["flood-basics"]
}
```

with `agents/hydrology-reviewer/AGENT.md` and `skills/flood-basics/SKILL.md` in the package.

| Field | Rule |
|---|---|
| `agents` | Up to 8 names. Each is `agents/<name>/AGENT.md`, whose front matter `name` is `<name>`: a description, instructions, optional `tools` and `max_steps` |
| `skills` | Up to 8 names. Each is `skills/<name>/SKILL.md` (and its files), whose front matter `name` is `<name>` |

A directory under `agents/` or `skills/` that the manifest does not name is refused. So is a name
the deployment already ships. A plugin may be only these, with no tool and no tests. Once
installed, they join their owner's turns as the plugin's tool does, and they leave with it when it
is switched off or uninstalled. A subagent's `tools` may name the plugin's own tool.
