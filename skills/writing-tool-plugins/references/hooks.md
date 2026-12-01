# Guards and answer checks

Instead of a tool, or beside one, a plugin may declare hooks. They run in the sandbox, only in
their owner's turns.

```json
"hooks": {
  "before_tool": {"tools": ["qgis_metric_buffer"]},
  "answer_check": {}
}
```

## before_tool

`before_tool(call)` runs before a call to one of the named tools. `call` is
`{"name": tool name, "args": the call's arguments}`. Return:

```python
{"decision": "allow" | "ask" | "deny", "reason": "why, in a sentence the user can read"}
```

- `ask` puts the call to the user for approval. `deny` refuses it with the reason.
- Name 1 to 10 tools. There is no wildcard: every guarded call costs a sandbox run.
- **A guard that fails denies.** A crash, a timeout or any other answer refuses the call, so return
  a decision on every path.

## answer_check

`answer_check(turn)` runs once the answer is written. `turn` is
`{"answer", "task", "tool_calls"}`. Return a note to hand back for one retry, or `None` when the
answer is fine. A check that fails is skipped.

## Testing a hook

A case for a hook names it and gives its input:

```json
[
  {"name": "a long buffer asks", "hook": "before_tool",
   "call": {"name": "qgis_metric_buffer", "args": {"distance_meters": 80000}},
   "expect": {"decision": "ask"}},
  {"name": "a short buffer is allowed", "hook": "before_tool",
   "call": {"name": "qgis_metric_buffer", "args": {"distance_meters": 500}},
   "expect": {"decision": "allow"}},
  {"name": "an answer in degrees gets a note", "hook": "answer_check",
   "turn": {"answer": "The buffer is 0.5 degrees wide.", "task": "", "tool_calls": []},
   "expect": {"observation": {"contains": "metres"}}}
]
```

Every hook a plugin declares needs at least one case. A plugin with a tool also needs a case that
calls the tool. The `guard` template is a working `before_tool` package.
