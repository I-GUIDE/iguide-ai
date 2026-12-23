"""A guard and a check, run in the sandbox (stage 123).

embed_zones has no cap, and one county's tracts need 1140 tiles (AGENTS.md, "Named areas without an
upload"). The agent itself counts a sweep's tiles and asks above 300 of them (stage 381). This guard
is stricter: it asks before every sweep that has no cap, whatever its size, and refuses a cap over
2000.
"""
ASK_ABOVE = 300
REFUSE_ABOVE = 2000


def before_tool(call):
    args = call.get("args") or {}
    cap = args.get("max_tiles")
    if args.get("zone_ids"):
        return {"decision": "allow", "reason": "a few named zones"}
    if cap in (None, 0, ""):
        return {"decision": "ask",
                "reason": "this sweep has no max_tiles, so it embeds every tile of every zone; "
                          f"allow it, or ask for at most {ASK_ABOVE} tiles"}
    cap = int(cap)
    if cap > REFUSE_ABOVE:
        return {"decision": "deny",
                "reason": f"max_tiles={cap} is over this guard's limit of {REFUSE_ABOVE}; "
                          "use fewer tiles or name zone_ids"}
    if cap > ASK_ABOVE:
        return {"decision": "ask", "reason": f"max_tiles={cap} is more than {ASK_ABOVE}"}
    return {"decision": "allow"}


def answer_check(turn):
    calls = [c for c in turn.get("tool_calls") or [] if c.get("name") in ("embed_zones", "embed_region")]
    if not calls:
        return None
    answer = (turn.get("answer") or "").lower()
    if not any(w in answer for w in ("20", "date", "year", "season")):
        return ("The answer reports embeddings without their date range. State the year or the "
                "start and end dates the embeddings were computed for.")
    return None
