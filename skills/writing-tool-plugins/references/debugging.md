# When a test fails

Read the failing result before changing anything. It carries:

- **`next`:** what this failure means and what to do about it.
- **`failed`:** each key that did not match, with the expected value and what the tool returned.
  `["__missing__"]` means the result has no such key.
- **`called_with`:** the names in `args` and the paths in `files` the tool was handed.
- **`result`:** what `run` returned.
- **`error`:** the traceback, when `run` raised.

## Common causes

| What you see | Usual cause |
|---|---|
| `got` is `["__missing__"]` for every file-derived key | `run` never opened the file. Check that it reads `files[param]` or `args[param]` and that nothing returns early first |
| `got` is close to the expected float | Compare with `{"approx": v, "tol": t}`, not an exact value |
| The stage is `checks` | The package's shape is wrong and nothing ran. Fix the named field |
| `importing the plugin failed` | A syntax error, or an import the sandbox lacks. Add it to `requirements` |
| `the test run printed no result` | The run timed out or was killed. Use a smaller test file |
| The same failure twice | The last change did not touch the cause. Stop rewriting and look closer |

## Looking closer

Run the draft yourself with `execute_code`. The draft is in the working directory, so this calls
`run` exactly as the host does:

```python
import sys, json
sys.path.insert(0, "plugin_draft")
import tool
path = "plugin_draft/tests/three_points.geojson"
print(json.dumps(tool.run({"layer": path}, {"layer": path}), indent=1, default=str))
```

Call `run` itself, with the same `args` and `files` the case uses. Calling an inner function
directly skips the code before it, which is where the fault often is.

## Fixing

Patch the one place with `edit_workspace_file` on `plugin_draft/tool.py`. Rewrite a whole file
with `plugin_draft_write` only when most of it changes.
