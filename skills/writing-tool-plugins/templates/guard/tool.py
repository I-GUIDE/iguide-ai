"""A template guard: ask before a very wide buffer.

The host calls before_tool(call) in the code sandbox before each call to a tool this plugin names
in plugin.json. `call` is {"name": the tool's name, "args": the call's arguments}.

Return {"decision": "allow" | "ask" | "deny", "reason": "..."} on every path: a guard that crashes
or answers anything else denies the call.
"""
LIMIT_METERS = 50_000


def before_tool(call):
    args = call.get("args") or {}
    try:
        distance = float(args.get("distance_meters"))
    except (TypeError, ValueError):
        return {"decision": "allow", "reason": "no distance to check"}
    if distance > LIMIT_METERS:
        return {"decision": "ask",
                "reason": f"this buffer is {distance / 1000:.0f} km wide, over the "
                          f"{LIMIT_METERS / 1000:.0f} km this guard lets through unasked"}
    return {"decision": "allow", "reason": "within the limit"}
