# tests.json

A list of 1 to 20 cases. The host runs each one in the sandbox and compares every `expect` entry
with the value `run` returned.

```json
[
  {
    "name": "three points",
    "args": {"label": "sample"},
    "files": {"layer": "tests/three_points.geojson"},
    "expect": {
      "feature_count": 3,
      "bbox.0": {"approx": -88.3, "tol": 0.0001},
      "geometry_types": ["Point"]
    }
  },
  {
    "name": "a file that is not GeoJSON is refused",
    "args": {},
    "files": {"layer": "tests/not_geojson.txt"},
    "expect": {"error": {"contains": "not a GeoJSON"}}
  }
]
```

- **`args`** holds the non-file parameters.
- **`files`** maps a file parameter to a path inside the package, under `tests/`. The tool receives
  that file's local path in `args[param]` and in `files[param]`.
- **`expect`** maps a key of the result to the value it must have.
  - A dotted key reaches inside: `stats.mean`, or `rows.0.name` for the first item of a list.
  - A plain value must be equal.
  - `{"approx": 1.23, "tol": 0.01}` passes within the tolerance. Use it for every computed float.
  - `{"contains": "text"}` passes when the value contains the text, in any case. A value that is
    not text (a list, an object, a number) is compared as its JSON.

## The grade

| Grade | Meaning |
|---|---|
| 1 | A case passes on a result the source repository itself reports (`references/sources.md`) |
| 2 | Every case passes, and at least one checks a value |
| 3 | Every case runs, but none checks a value. It can be kept, and it cannot be listed for everyone |

A failing case refuses the plugin. Cover the ordinary call and at least one refusal, such as a bad
argument or a file of the wrong kind.

## Where expected values come from

Use a value you can justify without running the tool: a hand calculation on a tiny input, a number
the user gave, a published figure, or a value an earlier turn of this conversation produced. An
expected value copied from the tool's own output only checks that the tool repeats itself.

## Checking a package outside this conversation

A user who keeps a tool in their own repository can run the store's checks there, with the same
messages and grade a submit gives:

```bash
python -m agent_runtime.plugin_check path/to/package
```

It takes several paths, a `.zip`, `--json` for one object per path, and `--no-tests` for the
static checks alone. The tests need Docker and the sandbox image, as on the server. It exits 1 when
a package fails, so it can stop a CI job.
