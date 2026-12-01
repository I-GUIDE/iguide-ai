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
