# plugin.json

```json
{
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

A structured value has no type of its own. Pass it as a `string` holding JSON and parse it in
`run`, or split it into separate parameters.

The deployed sandbox image has numpy, pandas, scipy, geopandas, shapely, pyproj, rasterio and
fiona, so a plugin that uses those lists no requirements. If an import fails in the test run, add
that package. Each requirement is installed before the tests run, which makes the first run slower.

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
