"""A refusal or an offer that names the map is not a claim that a layer is on it (stage 125).

Found live: with the terrain tools switched off, "I cannot put a slope map on the map" matched the
map-claim pattern, the single loop's check handed back "This turn has no add_map_layer record…",
and the retry's final message was the model deliberating in front of the user.
"""
import pytest

from agent_runtime.supervisor.graph import _affirms_map


@pytest.mark.parametrize("text, claims", [
    ("The slope layer is on the map.", True),
    ("Here are the tracts, shown on the map. I could not compute slope.", True),
    ("The heat layer shows density; it is on the interactive map beside this answer.", True),
    ("I cannot put a slope map on the map because the terrain tools are off.", False),
    ("Nothing was added to the map layer list.", False),
    ("Turn terrain back on and I will put it on the map.", False),
    ("If you upload a DEM, I can show it on the map.", False),
    ("The slope wasn't computed, so it isn't on the map.", False),
])
def test_only_an_affirmative_sentence_claims_the_map(text, claims):
    assert _affirms_map(text) is claims
