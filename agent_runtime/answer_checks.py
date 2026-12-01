"""What counts as a claim about the user's map, as text rules (gateway G3e).

Moved here from ``agent_runtime/supervisor/graph.py``, unchanged, so that the two readers share one
copy: the supervisor's own checks after an answer is written (``_correct_artifact_claims``,
``_is_map_claim``), and the gateway's final judges (``gateway/checks.py``), which apply the same
rules to records the gateway holds itself. Pure functions and patterns: nothing here reads a
turn's state.
"""
from __future__ import annotations

import re

# The auditor compares an answer against retrieved DOCUMENTS, and no document ever says
# "a layer is on the user's map" — so a correct map claim looks unsupported to it. Observed:
# a run that really did deliver a 31,977-point density layer plus a 708-cell grid choropleth
# was stamped "high-severity hallucination ... unsupported claims about the interactive map".
# The tool record settles it, so reconcile against that instead of warning the user off a
# true statement. (A claim made with NO layer delivered still gets flagged — that is the
# failure the analyze peer's own map check exists to catch.)
_MAP_CLAIM_MARKERS = (
    "interactive map", "on the map", "on your map", "map beside", "map layer",
    "heat layer", "density layer", "displayed on", "shown on the map", "panning", "zooming",
)


# An AFFORDANCE claim — what the user can DO with the map a layer just landed on — is the
# residue left after the markers above. Pan, zoom, layer toggle and click-for-attributes are
# properties of the CLIENT (deck.gl's getTooltip/onClick over MapLibre, plus the layer panel's
# show/hide), not of the data, so NO tool result can ever carry a span evidencing one. The
# auditor therefore marks the row "absent" every single time the synthesizer describes the map
# it was just told to describe — and SYNTHESIS_PROMPT rule 7 and VISUALIZATION_ROUTES_RULE both
# tell it to, because the alternative (answers claiming no map exists, or pointing the user at
# QGIS to view their own result) is the bug those rules were written to fix.
#
# Observed: "Show hospitals near Chicago on the map" delivered one layer with 49 features, the
# auditor accepted the count, the location and the OpenStreetMap source, and flagged only
# "You can pan, zoom, and click the hospital markers for details" — high severity, so the user
# got a hallucination caveat stapled to a wholly correct answer.
#
# Matched with WORD BOUNDARIES and in one of two shapes, never as a bare substring: "pan" as a
# substring hits "expand"/"Japan"/"company", and "click" hits the "[popularity: 42 clicks]" that
# real evidence carries — which would turn a fabricated click-count into an amnestied claim.
#   1. a capability frame aimed at the user ("you can …", "lets you …") + any affordance verb
#   2. a GESTURE verb applied to a map noun ("click the hospital markers for details"), with no
#      frame needed because the sentence often has none.
#
# The two verb sets differ on purpose. "select" and "inspect" describe analysis as readily as
# interaction, so tier 2 would read "the model selected 4096 features" as a map affordance and
# amnesty an invented figure; they are admitted only under tier 1's explicit frame. Tier 2 is
# restricted to verbs that mean nothing else here — no analysis step pans or zooms.
_MAP_AFFORDANCE_VERBS = (r"pan(?:s|ned|ning)?|zoom(?:s|ed|ing)?|toggl(?:e|es|ed|ing)|"
                         r"click(?:s|ed|ing)?|tap(?:s|ped|ping)?|hover(?:s|ed|ing)?|"
                         r"select(?:s|ed|ing)?|inspect(?:s|ed|ing)?|explor(?:e|es|ed|ing)|"
                         r"drag(?:s|ged|ging)?|show/hide|hide")
_MAP_GESTURE_VERBS = (r"pan(?:s|ned|ning)?|zoom(?:s|ed|ing)?|toggl(?:e|es|ed|ing)|"
                      r"click(?:s|ed|ing)?|tap(?:s|ped|ping)?|hover(?:s|ed|ing)?|"
                      r"explor(?:e|es|ed|ing)|show/hide")
_MAP_AFFORDANCE_NOUNS = (r"map|layers?|markers?|features?|points?|polygons?|shapes?|"
                         r"attributes?|details?|popup|pop-up|tooltip|legend")
_MAP_AFFORDANCE_RE = re.compile(
    rf"\b(?:you|users?|they)\s+(?:can|could|may|are\s+able\s+to|will\s+be\s+able\s+to)\b"
    rf"[^.;]{{0,120}}?\b(?:{_MAP_AFFORDANCE_VERBS})\b"
    rf"|\b(?:allows?|lets?|enables?)\s+(?:you|users?|them)\b[^.;]{{0,120}}?"
    rf"\b(?:{_MAP_AFFORDANCE_VERBS})\b"
    rf"|\b(?:{_MAP_GESTURE_VERBS})\b[^.;]{{0,40}}?\b(?:{_MAP_AFFORDANCE_NOUNS})\b",
    re.I,
)


def _claims_map_in_text(text: str) -> bool:
    """Whether an answer talks about a map: the same markers and affordances ``_is_map_claim``
    reads in one claim, applied to the whole text. Used on chat-only turns, where any such
    sentence describes something the user cannot see."""
    low = str(text or "").lower()
    return (any(m in low for m in _MAP_CLAIM_MARKERS)
            or bool(_MAP_AFFORDANCE_RE.search(str(text or ""))))


# An answer that tells the user to add a layer they can already see. The map is delivered as
# an SSE event and rendered before the answer is read, so "paste this URL into the map" is not
# a harmless extra instruction — it tells the user the delivery failed when it did not.
_DENIES_MAP_RE = re.compile(
    r"\badd\s+(?:the\s+)?(?:layer|it|this|the\s+file)\b[^.\n]{0,40}\b(?:to|into)\b[^.\n]{0,30}\bmap\b"
    r"|\badd\s+layer\s*(?:→|->|:)\s*from\s+url"
    r"|\bpaste\s+the\s+(?:download\s+)?link\b"
    r"|\b(?:load|import|upload|drag)\s+(?:it|this|the\s+\w+)\s+(?:in)?to\b[^.\n]{0,30}\bmap\b",
    re.I,
)


__all__ = ["_MAP_CLAIM_MARKERS", "_MAP_AFFORDANCE_VERBS", "_MAP_GESTURE_VERBS",
           "_MAP_AFFORDANCE_NOUNS", "_MAP_AFFORDANCE_RE", "_claims_map_in_text", "_DENIES_MAP_RE"]
