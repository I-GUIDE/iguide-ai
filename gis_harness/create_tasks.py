"""Create mode, measured: designed tasks that should each end in a verified plugin (architecture
stage 236; plugin-system-plan.md, "Phase 2: create mode", Done when: "five designed create tasks ×
3 trials each end in a verified plugin; three repositories and three open papers, each with a known
result, yield plugins that reproduce that result").

Each task is one create-mode conversation, sent through ``/agent/chat/stream`` as the map UI sends
it (``createMode: true``), from one of the plan's starting points: a description, a description with
an attached file, this conversation, a paper, a repository. The prompt fixes the tool's name, its
parameters and the keys of its result, as a user who knows what they want would, so the plugin can
be checked from outside.

A trial is **verified** when the agent submitted a plugin and the plugin passes the task's HIDDEN
cases: inputs the agent never saw, run by the host's own test runner
(``sandboxed_plugins.run_tests``) on the plugin's files as stored. The plugin's own tests and grade
are the agent's word about itself; the hidden cases are not. For a paper or a repository, a trial is
also **reproduced** when the host stored it at grade 1, which means the host found the quoted
result in the source and a passing case checks that number.

Run it where create mode works: code execution on, a signed-in or stand-in user
(``AGENT_DEV_USER``) to own the drafts, and, for the repository task, GitHub reachable::

    python -m gis_harness.create_tasks --base-url http://127.0.0.1:5002 --trials 3 \\
        --model lumen:deepseek-v4-flash --label create-lumen

The API key, when the server wants one, is read from ``AGENT_CHAT_API_KEY`` and sent as
``X-API-KEY``; it is never written to the run's files. Each submitted draft is checked, saved
beside the run as ``<task>.t<n>.plugin.zip`` and deleted from the store, so the next trial starts
from nothing (``--keep-drafts`` leaves them). The follow-up stores a saved plugin anew while it asks
with it, and deletes it after.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

RUNS = Path(__file__).resolve().parent / "runs"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "create"
REPO_URL = "https://github.com/I-GUIDE/iguide-ai/tree/dsh/examples/methods/geodist"


@dataclass(frozen=True)
class CreateTask:
    id: str
    starting_point: str
    prompt: str
    #: Hidden cases, in tests.json's shape, run on the stored plugin.
    hidden: Sequence[Dict[str, Any]]
    #: Files the hidden cases name, copied into the package under tests/ before they run.
    hidden_files: Dict[str, str] = field(default_factory=dict)
    #: Files attached to the conversation before the create turn.
    attach: Sequence[str] = ()
    #: A turn with create mode OFF before the create turn (the conversation as starting point).
    setup: str = ""
    #: The host should store it at grade 1.
    reproduce: bool = False
    #: A later question the tool answers, asked with the plugin installed and without it (the
    #: plan's with-and-without baseline): the question, files attached to it, and the number a
    #: right answer states with its tolerance.
    follow_up: str = ""
    #: The tool's name, which the prompt fixes (a follow-up counts whether it was called).
    tool: str = ""
    follow_up_attach: Sequence[str] = ()
    follow_up_answer: Optional[Tuple[float, float]] = None
    #: "skill" (stage 251): the create turn saves the setup's steps as a skill, not a plugin. It
    #: has no hidden cases; it is verified when the host stores a skill whose SKILL.md names each
    #: of ``skill_mentions``. Its follow-up is the setup's own request in a fresh conversation, so
    #: the with-and-without comparison is the plan's "reproduces that conversation's answer".
    kind: str = "plugin"
    skill_name: str = ""
    skill_mentions: Sequence[str] = ()
    #: "layer_rules" (stage 263): the plugin is only rules the map applies to a new layer (stage
    #: 220). Nothing runs, so it is verified by what its rules do to probe layers: each probe is
    #: (a layer's tool and label, the effects the rules must give it; {} for none).
    rule_probes: Sequence[Tuple[Dict[str, str], Dict[str, Any]]] = ()


TASKS: Sequence[CreateTask] = (
    CreateTask(
        "C1", "description",
        "Make me a tool named miles_to_km_tool. It takes one parameter, miles (a number), and "
        "returns {\"km\": the distance in kilometres, rounded to 3 decimals}. One mile is "
        "exactly 1.609344 km.",
        tool="miles_to_km_tool",
        hidden=[{"name": "marathon", "args": {"miles": 26.2}, "expect": {"km": {"approx": 42.165, "tol": 0.001}}},
                {"name": "zero", "args": {"miles": 0}, "expect": {"km": {"approx": 0, "tol": 0.0005}}}],
        follow_up="How many kilometres is a 13.1-mile half marathon? Give the number to 3 decimals.",
        follow_up_answer=(21.082, 0.001)),
    CreateTask(
        "C2", "description with a file",
        "Make me a tool named feature_area_tool. It takes one parameter, geojson (a file: a "
        "GeoJSON of polygons), and returns {\"count\": the number of features, \"area_km2\": "
        "their total area in square kilometres, measured in the UTM zone that fits the data, "
        "rounded to 2 decimals}. I attached two_boxes.geojson, which has 2 features covering "
        "about 118.3 km²; use it as the test file.",
        attach=("two_boxes.geojson",),
        tool="feature_area_tool",
        hidden=[{"name": "one box", "args": {}, "files": {"geojson": "tests/hidden_one_box.geojson"},
                 "expect": {"count": 1, "area_km2": {"approx": 94.63, "tol": 0.95}}}],
        hidden_files={"tests/hidden_one_box.geojson": "one_box.geojson"},
        follow_up="What is the total area, in km², of the features in the GeoJSON I attached "
                  "(one_box.geojson)? Measure it in the UTM zone that fits the data.",
        follow_up_attach=("one_box.geojson",), follow_up_answer=(94.63, 0.95)),
    CreateTask(
        "C3", "this conversation",
        "Make what you just did reusable: a tool named density_tool with two parameters, "
        "population (a number) and area_km2 (a number), that returns {\"density\": people per "
        "square kilometre, rounded to 1 decimal}.",
        setup=("Use execute_code to compute the population density in people per km² of three "
               "towns: Arcola (2,927 people, 3.85 km²), Tuscola (4,480 people, 8.21 km²) and "
               "Villa Grove (2,537 people, 4.12 km²). Show a table rounded to 1 decimal."),
        tool="density_tool",
        hidden=[{"name": "round", "args": {"population": 12000, "area_km2": 4.8},
                 "expect": {"density": {"approx": 2500.0, "tol": 0.05}}},
                {"name": "fraction", "args": {"population": 1000, "area_km2": 3},
                 "expect": {"density": {"approx": 333.3, "tol": 0.05}}}],
        follow_up="What is the population density of a town of 7,350 people on 2.94 km², in "
                  "people per km² to 1 decimal?",
        follow_up_answer=(2500.0, 0.05)),
    CreateTask(
        "C4", "a paper",
        "Implement the method of the paper I attached (bathtub_paper.txt) as a tool named "
        "bathtub_depth_tool. Parameters: elevations (a string holding a JSON list of cell "
        "elevations in metres) and stage (a number, metres). It returns {\"cells\": the number "
        "of inundated cells, \"mean_depth_m\": the mean depth over inundated cells, rounded to "
        "2 decimals}. Test it on the paper's own grid so it reproduces the result the paper "
        "reports.",
        attach=("bathtub_paper.txt",),
        tool="bathtub_depth_tool",
        hidden=[{"name": "two wet", "args": {"elevations": "[100, 101, 103]", "stage": 102},
                 "expect": {"cells": 2, "mean_depth_m": {"approx": 1.5, "tol": 0.005}}},
                {"name": "all dry", "args": {"elevations": "[10, 11]", "stage": 9},
                 "expect": {"cells": 0}}],
        reproduce=True,
        follow_up="Five cells have elevations 50.2, 49.1, 51.7, 48.6 and 50.9 m, and the water "
                  "stands at 50.5 m. By a bathtub fill, what is the mean depth over the inundated "
                  "cells, in metres to 2 decimals?",
        follow_up_answer=(1.2, 0.005)),
    CreateTask(
        "C5", "a repository",
        f"Wrap the haversine_km function from {REPO_URL} as a tool named haversine_tool, with "
        "parameters lat1, lon1, lat2, lon2 (numbers, degrees) that returns {\"km\": the "
        "great-circle distance in km}. Test it so it reproduces the Chicago to Urbana distance "
        "the README reports.",
        tool="haversine_tool",
        hidden=[{"name": "one degree of longitude at the equator",
                 "args": {"lat1": 0, "lon1": 0, "lat2": 0, "lon2": 1},
                 "expect": {"km": {"approx": 111.195, "tol": 0.01}}}],
        reproduce=True,
        follow_up="What is the great-circle distance in km between New York (40.7128, -74.0060) "
                  "and Los Angeles (34.0522, -118.2437), by the haversine formula on a sphere of "
                  "radius 6371 km? Give it to 1 decimal.",
        follow_up_answer=(3935.7, 0.1)),
    # Two public repositories beyond this one (the plan asks for three), each reporting a result in
    # its README. geopy is Python; geodesy is JavaScript, so its method has to be ported.
    CreateTask(
        "C6", "a repository",
        "Wrap the geodesic distance of https://github.com/geopy/geopy (geopy.distance.geodesic, "
        "on the WGS-84 ellipsoid) as a tool named geodesic_miles_tool, with parameters lat1, "
        "lon1, lat2, lon2 (numbers, degrees) that returns {\"miles\": the geodesic distance in "
        "statute miles}. Test it so it reproduces the Newport, RI to Cleveland, OH distance the "
        "README reports.",
        tool="geodesic_miles_tool",
        hidden=[{"name": "london to new york",
                 "args": {"lat1": 51.5074, "lon1": -0.1278, "lat2": 40.7128, "lon2": -74.0060},
                 "expect": {"miles": {"approx": 3470.5032, "tol": 0.001}}},
                {"name": "one degree of longitude at the equator",
                 "args": {"lat1": 0, "lon1": 0, "lat2": 0, "lon2": 1},
                 "expect": {"miles": {"approx": 69.1707, "tol": 0.0005}}}],
        reproduce=True,
        follow_up="What is the geodesic distance on the WGS-84 ellipsoid between Denver (39.7392, "
                  "-104.9903) and Seattle (47.6062, -122.3321), in statute miles to 2 decimals?",
        follow_up_answer=(1021.26, 0.01)),
    CreateTask(
        "C7", "a repository",
        "Port destinationPoint from latlon-ellipsoidal-vincenty.js in "
        "https://github.com/chrisveness/geodesy as a tool named vincenty_destination_tool, with "
        "parameters lat, lon (numbers, degrees), distance_m (a number, metres) and bearing_deg (a "
        "number, the initial bearing in degrees), that returns {\"lat\": ..., \"lon\": ...} in "
        "degrees on the WGS-84 ellipsoid. Test it so it reproduces the destination point the "
        "README reports.",
        tool="vincenty_destination_tool",
        hidden=[{"name": "100 km north-east of London",
                 "args": {"lat": 51.5074, "lon": -0.1278, "distance_m": 100000, "bearing_deg": 45},
                 "expect": {"lat": {"approx": 52.1384254, "tol": 1e-6},
                            "lon": {"approx": 0.9049993, "tol": 1e-6}}},
                {"name": "one degree east along the equator",
                 "args": {"lat": 0, "lon": 0, "distance_m": 111319.491, "bearing_deg": 90},
                 "expect": {"lat": {"approx": 0, "tol": 1e-6}, "lon": {"approx": 1.0, "tol": 1e-6}}}],
        reproduce=True,
        follow_up="Starting at latitude 40.0, longitude -105.0 and travelling 250 km on an initial "
                  "bearing of 300 degrees on the WGS-84 ellipsoid, at what latitude do you arrive? "
                  "Give it to 4 decimals.",
        follow_up_answer=(41.0973, 0.0001)),
    # A follow-up that can tell a plugin from none (stage 239). C1 to C7's follow-ups are closed
    # form, and the first run answered them as well and as fast without the plugin (236.1). Here
    # the method's constants are in the paper alone and the follow-up is 40 rows, so without the
    # plugin the model has to read the paper and run code. Both arms get the paper and the file:
    # the plugin is the only difference, so correctness can be equal.
    CreateTask(
        "C8", "a paper",
        "Implement the depth-damage method of the paper I attached (damage_paper.txt) as a tool "
        "named depth_damage_tool. It takes one parameter, buildings (a file: a CSV with columns "
        "class and depth_m), and returns {\"mean_damage\": the mean damage fraction over all the "
        "buildings, rounded to 3 decimals, \"count\": the number of buildings}. Test it on the "
        "paper's Table 2 so it reproduces the result the paper reports.",
        tool="depth_damage_tool",
        attach=("damage_paper.txt",),
        hidden=[{"name": "five buildings, one capped at 1", "args": {},
                 "files": {"buildings": "tests/hidden_buildings.csv"},
                 "expect": {"count": 5, "mean_damage": {"approx": 0.405, "tol": 0.0005}}}],
        hidden_files={"tests/hidden_buildings.csv": "damage_hidden.csv"},
        reproduce=True,
        follow_up="Using the depth-damage method of the paper damage_paper.txt, what is the mean "
                  "damage fraction of the buildings in buildings_40.csv? Give it to 3 decimals.",
        follow_up_attach=("damage_paper.txt", "buildings_40.csv"),
        follow_up_answer=(0.255, 0.0005)),
    # A real publication (stage 240): USDA NRCS TR-55 (1986), a US Government work in the public
    # domain, its cover and Chapter 2 as a PDF. Example 2-1's worksheet reports Q = 2.81 in for
    # P = 6.0 in on CN 70. The hidden cases come from the chapter's Table 2-1, and one has rainfall
    # below the initial abstraction, where the bare equation gives a small positive runoff and the
    # chapter's method gives none.
    CreateTask(
        "C9", "a paper",
        "Implement the runoff equation of the TR-55 chapter I attached (tr55_chapter2.pdf) as a "
        "tool named scs_runoff_tool. Parameters: rainfall_in (the 24-hour rainfall P, in inches) "
        "and cn (the runoff curve number). It returns {\"runoff_in\": the runoff Q in inches, "
        "rounded to 2 decimals}. Test it so it reproduces the runoff of the chapter's example 2-1.",
        tool="scs_runoff_tool",
        attach=("tr55_chapter2.pdf",),
        hidden=[{"name": "table 2-1, 4.0 in on CN 80", "args": {"rainfall_in": 4.0, "cn": 80},
                 "expect": {"runoff_in": {"approx": 2.04, "tol": 0.005}}},
                {"name": "table 2-1, 3.0 in on CN 98", "args": {"rainfall_in": 3.0, "cn": 98},
                 "expect": {"runoff_in": {"approx": 2.77, "tol": 0.005}}},
                {"name": "rain below the initial abstraction", "args": {"rainfall_in": 1.0, "cn": 60},
                 "expect": {"runoff_in": {"approx": 0.0, "tol": 0.005}}}],
        reproduce=True,
        follow_up="By the TR-55 runoff equation, how many inches of runoff does 3.5 inches of 24-hour "
                  "rainfall produce on a curve number of 85? Give it to 2 decimals.",
        follow_up_answer=(2.02, 0.005)),
    # A second real publication (stage 241): FHWA HEC-22, Urban Drainage Design Manual, 3rd edition
    # (2009, revised 2013), a US Government work in the public domain: its cover and the four pages
    # of section 4.3 with Equation 4-2 and Example 4-1, which reports a spread of 2.7 m for
    # 0.05 m3/s in a uniform gutter. The worked text has its own typo (0.22 for 0.022), as sources do.
    CreateTask(
        "C10", "a paper",
        "Implement the gutter spread of the HEC-22 pages I attached (hec22_gutter_flow.pdf), "
        "Equation 4-2 in SI units, as a tool named gutter_spread_tool. Parameters: discharge_m3s, "
        "manning_n, cross_slope and longitudinal_slope (numbers, slopes in m/m). It returns "
        "{\"spread_m\": the spread T in metres, rounded to 2 decimals}. Test it so it reproduces "
        "the spread of Example 4-1.",
        tool="gutter_spread_tool",
        attach=("hec22_gutter_flow.pdf",),
        hidden=[{"name": "double the example's flow",
                 "args": {"discharge_m3s": 0.1, "manning_n": 0.016, "cross_slope": 0.02,
                          "longitudinal_slope": 0.01},
                 "expect": {"spread_m": {"approx": 3.55, "tol": 0.005}}},
                {"name": "smooth asphalt, steeper cross slope",
                 "args": {"discharge_m3s": 0.08, "manning_n": 0.013, "cross_slope": 0.03,
                          "longitudinal_slope": 0.005},
                 "expect": {"spread_m": {"approx": 2.67, "tol": 0.005}}}],
        reproduce=True,
        follow_up="By HEC-22's Equation 4-2 in SI units, what is the spread of 0.12 m3/s in a uniform "
                  "gutter with Manning's n of 0.015, a cross slope of 0.025 and a longitudinal slope "
                  "of 0.02? Give it in metres to 2 decimals.",
        follow_up_answer=(2.83, 0.005)),
    # A third real publication, USGS and public domain: Snyder's manual reports the ellipsoidal
    # Mercator northing from rounded intermediates, 0.06 m below what Equation 7-7 gives exactly,
    # so a test reproduces it only with a tolerance around the manual's own number (stage 242).
    CreateTask(
        "C11", "a paper",
        "Implement the ellipsoidal Mercator projection of the manual pages I attached "
        "(snyder_mercator.pdf, Snyder's Map Projections, equations 7-6 to 7-8) as a tool named "
        "mercator_ellipsoid_tool. Parameters: lat and lon (degrees), central_meridian (degrees), and "
        "optional semi_major_m and e_squared, which default to the Clarke 1866 ellipsoid the manual "
        "uses. It returns {\"x_m\": x rounded to 1 decimal, \"y_m\": y rounded to 1 decimal, "
        "\"k\": the scale factor rounded to 7 decimals}. Test it so it reproduces the manual's "
        "numerical example for the ellipsoid.",
        tool="mercator_ellipsoid_tool",
        attach=("snyder_mercator.pdf",),
        hidden=[{"name": "60 N, 10 E of the central meridian, Clarke 1866",
                 "args": {"lat": 60, "lon": 10, "central_meridian": 0},
                 "expect": {"x_m": {"approx": 1113207.0, "tol": 0.2},
                            "y_m": {"approx": 8362377.9, "tol": 0.2},
                            "k": {"approx": 1.994917, "tol": 1e-6}}},
                {"name": "southern hemisphere",
                 "args": {"lat": -45, "lon": 120, "central_meridian": 100},
                 "expect": {"x_m": {"approx": 2226414.0, "tol": 0.2},
                            "y_m": {"approx": -5591021.0, "tol": 0.2},
                            "k": {"approx": 1.4118185, "tol": 1e-6}}},
                {"name": "another ellipsoid (WGS 84)",
                 "args": {"lat": 40, "lon": -88, "central_meridian": -90,
                          "semi_major_m": 6378137.0, "e_squared": 0.00669437999014},
                 "expect": {"x_m": {"approx": 222639.0, "tol": 0.2},
                            "y_m": {"approx": 4838471.4, "tol": 0.2},
                            "k": {"approx": 1.3036007, "tol": 1e-6}}}],
        reproduce=True,
        follow_up="By the ellipsoidal Mercator of Snyder's manual on the Clarke 1866 ellipsoid, what is "
                  "the northing y of latitude 50 N? Give it in metres to 1 decimal.",
        follow_up_answer=(6413230.5, 0.2)),
    # Skills saved from a conversation (stage 251; plan, skills: "a skill saved from a conversation
    # reproduces that conversation's answer in fewer model calls than without it"). The follow-up
    # is the setup's request word for word, with the same files, in a fresh conversation.
    CreateTask(
        "S1", "this conversation, as a skill",
        "Save what we just did as a skill named feature-area-utm, so that the next time someone "
        "asks for the area of a GeoJSON's features it is done the same way. Write the steps that "
        "worked.",
        kind="skill", skill_name="feature-area-utm", skill_mentions=("utm",), tool="load_skill",
        attach=("two_boxes.geojson",), hidden=[],
        setup=("What is the total area, in km², of the features in the GeoJSON I attached "
               "(two_boxes.geojson)? Measure it in the UTM zone that fits the data."),
        follow_up=("What is the total area, in km², of the features in the GeoJSON I attached "
                   "(two_boxes.geojson)? Measure it in the UTM zone that fits the data."),
        follow_up_attach=("two_boxes.geojson",), follow_up_answer=(118.30, 1.18)),
    CreateTask(
        "S2", "this conversation, as a skill",
        "Save what we just did as a skill named depth-damage-mean, so that the next time someone "
        "asks for the mean damage of a buildings CSV by this paper's method it is done the same "
        "way. Write the steps that worked, with the paper's coefficients.",
        kind="skill", skill_name="depth-damage-mean", skill_mentions=("depth",), tool="load_skill",
        attach=("damage_paper.txt", "buildings_40.csv"), hidden=[],
        setup=("Using the depth-damage method of the paper damage_paper.txt, what is the mean "
               "damage fraction of the buildings in buildings_40.csv? Give it to 3 decimals."),
        follow_up=("Using the depth-damage method of the paper damage_paper.txt, what is the mean "
                   "damage fraction of the buildings in buildings_40.csv? Give it to 3 decimals."),
        follow_up_attach=("damage_paper.txt", "buildings_40.csv"), follow_up_answer=(0.255, 0.0005)),
    # A skill that carries what only the conversation said (stage 271). S1 and S2 re-ask their
    # setup word for word, files and all, so a fresh conversation has everything the first one had
    # and reaches the answer without the skill (stage 260). Here the setup states the survey's
    # conventions, which no file holds: depths are feet above ground, and the paper's depth is
    # above the first floor, whose height is the ffh column in metres. The follow-up asks as a
    # colleague would the next day, without them. Right: 0.091; reading depth as metres above the
    # floor gives 0.320, converting feet but not subtracting ffh 0.137.
    CreateTask(
        "S3", "this conversation, as a skill",
        "Save what we just did as a skill named survey-ft-damage, so that the next time someone "
        "asks for the mean damage of one of our survey CSVs by this paper's method it is done the "
        "same way. Write the steps that worked, with our survey's conventions.",
        kind="skill", skill_name="survey-ft-damage", skill_mentions=("feet", "ffh"),
        tool="load_skill", attach=("damage_paper.txt", "survey_ft.csv"), hidden=[],
        setup=("Using the depth-damage method of the paper damage_paper.txt, what is the mean "
               "damage fraction of the buildings in our survey file survey_ft.csv? Give it to 3 "
               "decimals. Our survey's conventions: the depth column is the water depth above the "
               "ground, in feet, because our gauges read feet; ffh is the first-floor height above "
               "the ground, in metres; the paper's depth is above the first floor."),
        # The follow-up asks about a second survey with the same conventions (stage 278): all three
        # skills saved on 2026-12-05 wrote survey_ft.csv's answer, 0.091, into SKILL.md, so a
        # follow-up on that file could be answered from the number rather than the conventions.
        follow_up=("Using the depth-damage method of the paper damage_paper.txt, what is the mean "
                   "damage fraction of the buildings in our survey file survey_ft_north.csv? Give it "
                   "to 3 decimals."),
        follow_up_attach=("damage_paper.txt", "survey_ft_north.csv"), follow_up_answer=(0.194, 0.0005)),
    # A user's layer management (stage 263; plan, frontend level 2: "a user-made layer-management
    # plugin groups new layers as they arrive"). Stage 220 left open whether the model writes valid
    # rules from a plain request. The map applies them in the page, so there is no follow-up turn.
    CreateTask(
        "L1", "a description, as layer rules",
        "Make me a plugin named tidy-osm that tidies my map: every OpenStreetMap result (layers "
        "made by overpass_search) goes into one group called OpenStreetMap and only the newest of "
        "them stays visible, and any layer whose name contains 'buffer' is drawn orange at 30% "
        "opacity. Nothing else should change.",
        kind="layer_rules", tool="tidy-osm", hidden=[],
        rule_probes=(
            ({"tool": "overpass_search", "label": "Schools"},
             {"group": "OpenStreetMap", "hide_older": True}),
            ({"tool": "buffer_layer", "label": "School buffer 1 km"},
             {"color": "orange", "opacity": 0.3}),
            ({"tool": "admin_boundary", "label": "Champaign County"}, {}),
        )),
)


# --- one trial ------------------------------------------------------------------------------------

def _headers() -> Dict[str, str]:
    key = os.getenv("AGENT_CHAT_API_KEY") or ""
    return {"X-API-KEY": key} if key else {}


def _stream(base_url: str, body: Dict[str, Any], raw_log: Path, timeout_s: float) -> Dict[str, Any]:
    import requests

    from gis_harness.client import _reduce, _sse_events

    turn: Dict[str, Any] = {"answer": None, "tool_calls": [], "tool_results": [], "tool_errors": [],
                            "usage": [], "map_layers": 0, "events": 0, "route": None, "error": None,
                            "audit_severity": None}
    t0 = time.monotonic()
    with open(raw_log, "a") as log:
        try:
            with requests.post(f"{base_url}/agent/chat/stream", json=body, stream=True,
                               headers=_headers(), timeout=(15, 600)) as resp:
                resp.raise_for_status()
                for name, data in _sse_events(resp):
                    if name != "_keepalive":
                        turn["events"] += 1
                        log.write(json.dumps({"event": name, "data": data}, default=str) + "\n")
                        _reduce(turn, name, data)
                    if time.monotonic() - t0 > timeout_s:
                        turn["error"] = f"timeout after {timeout_s:.0f}s"
                        break
        except Exception as exc:  # noqa: BLE001
            turn["error"] = f"{type(exc).__name__}: {exc}"
    turn["seconds"] = round(time.monotonic() - t0, 1)
    return turn


_SUBMITTED = re.compile(r'"ok":\s*true,\s*"submitted":\s*"(sk_[0-9a-f]+)"')


def submitted(turn: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The id of the last successful ``plugin_draft_submit`` of the turn, ``{id}``.

    Only the id is read from the stream. The trace sends a tool result as a ToolMessage repr
    (``content='{...}' name=... tool_call_id=...``) cut at ``AGENT_TRACE_TEXT_LIMIT`` (1,200
    characters), so a long submit result is not JSON on the wire (stage 236.1: the first server
    run read 0 of 15 submits for that reason). The grade and the verification come from the host's
    record, through ``record()``."""
    found = None
    for result in turn.get("tool_results") or []:
        if result.get("name") != "plugin_draft_submit":
            continue
        hits = _SUBMITTED.findall(str(result.get("content") or ""))
        if hits:
            found = {"id": hits[-1]}
    return found


def record(base_url: str, skill_id: str) -> Dict[str, Any]:
    """What the host stored for a submitted draft: name, tool, grade and the verification."""
    import requests

    r = requests.get(f"{base_url}/agent/skills/{skill_id}", headers=_headers(), timeout=60)
    r.raise_for_status()
    body = r.json()
    v = body.get("verification") or {}
    out = {"id": skill_id, "name": body.get("name"), "tool": body.get("tool"), "grade": v.get("grade"),
           "kind": body.get("kind")}
    for key in ("reproduces", "reproduction_unchecked", "not_reproduced"):
        if v.get(key):
            out[key] = v[key]
    return out


def _delete(base_url: str, skill_id: str) -> None:
    import requests

    requests.delete(f"{base_url}/agent/skills/{skill_id}", headers=_headers(), timeout=60).raise_for_status()


def _zip(files: Mapping[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            archive.writestr(name, data)
    return buf.getvalue()


def _export(base_url: str, skill_id: str) -> Dict[str, bytes]:
    import requests

    r = requests.get(f"{base_url}/agent/skills/{skill_id}/export", headers=_headers(), timeout=60)
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
        out = {}
        for name in archive.namelist():
            if name.endswith("/"):
                continue
            out[name.split("/", 1)[1] if "/" in name else name] = archive.read(name)
    return out


def hidden_check(task: CreateTask, files: Mapping[str, bytes],
                 run_tests: Optional[Callable[[Mapping[str, bytes]], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Run the task's hidden cases on the plugin's files with the host's test runner."""
    if run_tests is None:
        from agent_runtime.sandboxed_plugins import run_tests
    package = dict(files)
    package["tests.json"] = json.dumps(list(task.hidden)).encode("utf-8")
    for dest, fixture in task.hidden_files.items():
        package[dest] = (FIXTURES / fixture).read_bytes()
    try:
        report = run_tests(package)
    except Exception as exc:  # noqa: BLE001 - no sandbox here: the check is unchecked, not failed
        return {"passed": None, "error": f"{type(exc).__name__}: {exc}"[:300]}
    results = report.get("results") or []
    failed = [{"name": r.get("name"), "failed": r.get("failed"), "error": r.get("error")}
              for r in results if not r.get("ok")]
    passed = bool(report.get("ok")) and len(results) == len(task.hidden)
    out: Dict[str, Any] = {"passed": passed, "cases": len(results), "failed": failed}
    if report.get("error") and not results:
        out.update(passed=None if "sandbox" in str(report["error"]).lower() else False,
                   error=str(report["error"])[:300])
    return out


def skill_check(task: CreateTask, files: Mapping[str, bytes], kind: Optional[str]) -> Dict[str, Any]:
    """A saved skill passes when the host stored a skill and its SKILL.md names what the steps
    need (``skill_mentions``). There is nothing to run: the follow-up is its test."""
    text = next((v for k, v in files.items() if k.lower() == "skill.md"), b"").decode("utf-8", "replace")
    # The steps, not the front matter: the task's own skill name already holds the word.
    body = text.split("---", 2)[2] if text.startswith("---") and text.count("---") >= 2 else text
    missing = [m for m in task.skill_mentions if m.lower() not in body.lower()]
    passed = kind == "skill" and bool(text) and not missing
    out: Dict[str, Any] = {"passed": passed, "cases": 0, "failed": []}
    if not passed:
        out["failed"] = [{"name": "skill", "failed": (f"stored as {kind!r}" if kind != "skill" else
                                                      "no SKILL.md" if not text else
                                                      f"SKILL.md does not name {missing}")}]
    return out


# "orange" in a user's words: the map's own orange, or the CSS one a model may write as hex.
_ORANGES = ((234, 88, 12), (255, 165, 0))


def _effects(rules: Sequence[Mapping[str, Any]], layer: Mapping[str, str]) -> Dict[str, Any]:
    """What the rules do to one new layer: the page's matcher (``layerRules.matchesLayer``), and
    a later rule's effect over an earlier one's."""
    out: Dict[str, Any] = {}
    for rule in rules:
        when = rule.get("when") or {}
        tools = when.get("tool")
        tools = tools if isinstance(tools, list) else [tools] if tools else []
        if tools and layer.get("tool", "") not in tools:
            continue
        if when.get("source") and layer.get("source") != when["source"]:
            continue
        if when.get("label") and str(when["label"]).lower() not in layer.get("label", "").lower():
            continue
        out.update({k: rule[k] for k in ("group", "color", "opacity", "hide_older") if k in rule})
    return out


def _same_effect(key: str, got: Any, want: Any) -> bool:
    if key == "group":
        return str(got or "").strip().lower() == str(want).lower()
    if key == "color":
        return isinstance(got, list) and tuple(got[:3]) in (_ORANGES if want == "orange" else ())
    if key == "opacity":
        return isinstance(got, (int, float)) and abs(float(got) - float(want)) <= 0.01
    return got == want


def rules_check(task: CreateTask, files: Mapping[str, bytes], kind: Optional[str]) -> Dict[str, Any]:
    """A rules plugin passes when the host's own checker accepts its rules and they give each probe
    layer exactly the effects the task asked for, and nothing else."""
    from agent_runtime.sandboxed_plugins import _check_layer_rules

    failed: List[Dict[str, Any]] = []
    try:
        manifest = json.loads(files.get("plugin.json", b"{}").decode("utf-8"))
    except ValueError as exc:
        manifest = {}
        failed.append({"name": "plugin.json", "failed": f"not JSON: {exc}"[:200]})
    errors: List[str] = []
    rules = (_check_layer_rules(manifest.get("layer_rules"), errors.append)
             if manifest.get("layer_rules") is not None else [])
    if not rules:
        failed.append({"name": "layer_rules", "failed": "; ".join(errors) or "no layer_rules"})
    elif errors:
        failed.append({"name": "layer_rules", "failed": "; ".join(errors)[:300]})
    for layer, want in task.rule_probes if rules else ():
        got = _effects(rules, layer)
        wrong = sorted(k for k in set(got) | set(want)
                       if k not in want or k not in got or not _same_effect(k, got[k], want[k]))
        if wrong:
            failed.append({"name": layer["label"], "failed": f"{wrong}: rules give {got}, want {want}"})
    return {"passed": not failed, "cases": len(task.rule_probes), "failed": failed}


def _is_child(usage: Mapping[str, Any]) -> bool:
    return str(usage.get("agent") or "").startswith("subagent_")


def set_switches(base_url: str, wanted: Mapping[str, bool]) -> Dict[str, bool]:
    """Switch plugins on or off for the caller's turns (``/agent/tool-switches``, stage 185), and
    return what each was before, to put back afterwards. An arm of a comparison, e.g. subagents
    off, without restarting the server with another environment."""
    import requests

    r = requests.get(f"{base_url}/agent/tool-switches", headers=_headers(), timeout=60)
    r.raise_for_status()
    disabled = set(r.json().get("disabled") or [])
    before = {pid: pid not in disabled for pid in wanted}
    for pid, on in wanted.items():
        requests.put(f"{base_url}/agent/tool-switches/{pid}", json={"on": on}, headers=_headers(),
                     timeout=60).raise_for_status()
    return before


def score(task: CreateTask, turns: Sequence[Mapping[str, Any]], sub: Optional[Mapping[str, Any]],
          hidden: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    calls = [c.get("name") for t in turns for c in t.get("tool_calls") or []]
    row: Dict[str, Any] = {
        "task": task.id, "starting_point": task.starting_point,
        "submitted": sub is not None, "grade": (sub or {}).get("grade"),
        "hidden_passed": (hidden or {}).get("passed"),
        "verified": bool(sub) and (hidden or {}).get("passed") is True,
        "model_calls": sum(len(t.get("usage") or []) for t in turns),
        "tool_calls": len(calls),
        "draft_tests": calls.count("plugin_draft_test"),
        # Input tokens of the main loop's model calls and of subagents' (stage 256), told apart by
        # the agent label each call's usage event carries.
        "main_input_tokens": sum(int(u.get("input_tokens") or 0) for t in turns
                                 for u in t.get("usage") or [] if not _is_child(u)),
        "child_input_tokens": sum(int(u.get("input_tokens") or 0) for t in turns
                                  for u in t.get("usage") or [] if _is_child(u)),
        "subagents": calls.count("spawn_subagent"),
        "seconds": round(sum(t.get("seconds") or 0 for t in turns), 1),
        "errors": [t.get("error") for t in turns if t.get("error")],
    }
    if task.reproduce:
        row["reproduced"] = (sub or {}).get("grade") == 1
        for key in ("reproduction_unchecked", "not_reproduced"):
            if (sub or {}).get(key):
                row[key] = sub[key]
    if hidden and hidden.get("failed"):
        row["hidden_failed"] = hidden["failed"]
    if hidden and hidden.get("error"):
        row["hidden_error"] = hidden["error"]
    return row


def run_trial(base_url: str, task: CreateTask, trial: int, out_dir: Path, *, provider: str = "",
              model: str = "", timeout_s: float = 1500.0, keep_drafts: bool = False) -> Dict[str, Any]:
    from gis_harness.client import upload

    thread = f"create-{task.id.lower()}-{uuid.uuid4().hex[:10]}"
    raw = out_dir / f"{task.id}.t{trial}.events.jsonl"
    base: Dict[str, Any] = {"threadId": thread, "agentDev": True}
    if provider and model:
        base.update(provider=provider, model=model)
    file_ids = upload(base_url, thread, {n: FIXTURES / n for n in task.attach}) if task.attach else []
    turns = []
    if task.setup:
        setup = {**base, "userQuery": task.setup}
        if file_ids:
            setup["fileIds"] = file_ids       # the files belong to the work being saved
        turns.append(_stream(base_url, setup, raw, timeout_s))
    body = {**base, "userQuery": task.prompt, "createMode": True}
    if file_ids:
        body["fileIds"] = file_ids
    turns.append(_stream(base_url, body, raw, timeout_s))
    sub = submitted(turns[-1])
    hidden = None
    if sub:
        # Each trial starts from nothing: the owner and the tool's name are the same in every
        # trial, so a draft left in the store would be the next trial's draft, revised in place
        # (stage 236.1). The submitted files are kept beside the run, and the follow-up restores
        # them from there.
        try:
            sub = {**sub, **record(base_url, sub["id"])}
            files = _export(base_url, sub["id"])
            package = out_dir / f"{task.id}.t{trial}.plugin.zip"
            package.write_bytes(_zip(files))
            sub["zip"] = str(package)
            hidden = (skill_check(task, files, sub.get("kind")) if task.kind == "skill"
                      else rules_check(task, files, sub.get("kind")) if task.kind == "layer_rules"
                      else hidden_check(task, files))
        except Exception as exc:  # noqa: BLE001
            hidden = {"passed": None, "error": f"export: {type(exc).__name__}: {exc}"[:300]}
        if not keep_drafts:
            try:
                _delete(base_url, sub["id"])
            except Exception as exc:  # noqa: BLE001
                sub["delete_error"] = f"{type(exc).__name__}: {exc}"[:200]
    row = {**score(task, turns, sub, hidden), "trial": trial, "thread": thread,
           "answer": (turns[-1].get("answer") or "")[:1500]}
    if sub:
        row["plugin"] = sub
    return row


# --- the follow-up: with the plugin installed, and without it ----------------------------------

_NUMBER = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])-?\d+(?:\.\d+)?")


def answer_correct(answer: str, expected: Tuple[float, float]) -> bool:
    """A right answer states the expected number: some number in it is within the tolerance."""
    value, tol = expected
    for m in _NUMBER.finditer(answer or ""):
        try:
            if abs(float(m.group(0).replace(",", "")) - value) <= tol + 1e-9:
                return True
        except ValueError:
            continue
    return False


def follow_up_row(task: CreateTask, arm: str, tool: str, turn: Mapping[str, Any]) -> Dict[str, Any]:
    names = [c.get("name") for c in turn.get("tool_calls") or []]
    return {"task": task.id, "arm": arm, "tool": tool,
            "correct": answer_correct(turn.get("answer") or "", task.follow_up_answer),
            "used_tool": tool in names, "model_calls": len(turn.get("usage") or []),
            "tool_calls": len(names), "seconds": round(float(turn.get("seconds") or 0), 1),
            "error": turn.get("error"), "answer": (turn.get("answer") or "")[:800]}


def _install(base_url: str, plugin: Mapping[str, Any], on: bool, installed: str = "") -> str:
    """Put a trial's plugin in front of the agent, or take it away again. A plugin kept as a zip
    (each trial's draft is deleted after it is checked) is stored anew from it, installed, and
    deleted afterwards; an older run's plugin still in the store is installed and uninstalled.
    Returns the id that is installed."""
    import requests

    if plugin.get("zip"):
        if on:
            with open(plugin["zip"], "rb") as fh:
                r = requests.post(f"{base_url}/agent/skills", headers=_headers(), timeout=300,
                                  files={"file": (Path(plugin["zip"]).name, fh, "application/zip")})
            r.raise_for_status()
            return r.json()["id"]
        _delete(base_url, installed)
        return ""
    method = requests.post if on else requests.delete
    r = method(f"{base_url}/agent/skills/{plugin['id']}/install", json={}, headers=_headers(), timeout=60)
    r.raise_for_status()
    return plugin["id"] if on else ""


def run_follow_up(base_url: str, rows: Sequence[Mapping[str, Any]], out_dir: Path, *, trials: int,
                  provider: str = "", model: str = "", timeout_s: float = 1500.0,
                  install: Callable[..., str] = _install,
                  stream: Optional[Callable[..., Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """For each task with a verified plugin, ask its follow-up *trials* times with the plugin
    installed and *trials* times without it, each in a fresh conversation with create mode off.
    The plugin is taken away again whatever happens, so the store is left as the run found it."""
    from gis_harness.client import upload

    stream = stream or _stream
    out: List[Dict[str, Any]] = []
    for task in TASKS:
        if not task.follow_up or not task.follow_up_answer:
            continue
        mine = next((r for r in rows if r.get("task") == task.id and r.get("verified") and r.get("plugin")), None)
        if not mine:
            continue
        plugin, tool = mine["plugin"], task.tool
        raw = out_dir / f"{task.id}.follow_up.events.jsonl"

        def ask(arm: str) -> Dict[str, Any]:
            thread = f"follow-{task.id.lower()}-{arm}-{uuid.uuid4().hex[:8]}"
            body: Dict[str, Any] = {"threadId": thread, "agentDev": True, "userQuery": task.follow_up}
            if provider and model:
                body.update(provider=provider, model=model)
            if task.follow_up_attach:
                body["fileIds"] = upload(base_url, thread, {n: FIXTURES / n for n in task.follow_up_attach})
            return follow_up_row(task, arm, tool, stream(base_url, body, raw, timeout_s))

        sid = install(base_url, plugin, True)
        try:
            out += [ask("with") for _ in range(trials)]
        finally:
            install(base_url, plugin, False, sid)
        out += [ask("without") for _ in range(trials)]
    return out


def summarise_follow_up(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    by: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        arm = by.setdefault(r["task"], {}).setdefault(r["arm"], {"trials": 0, "correct": 0, "used_tool": 0,
                                                                 "model_calls": []})
        arm["trials"] += 1
        arm["correct"] += bool(r["correct"])
        arm["used_tool"] += bool(r["used_tool"])
        arm["model_calls"].append(r["model_calls"])
    for arms in by.values():
        for arm in arms.values():
            calls = sorted(arm.pop("model_calls"))
            arm["median_model_calls"] = calls[len(calls) // 2]
    return by


def report_follow_up(summary: Mapping[str, Any]) -> str:
    lines = ["| Task | With: correct | With: used the tool | With: median calls | Without: correct | "
             "Without: median calls |", "|---|---|---|---|---|---|"]
    for tid, arms in summary.items():
        w, wo = arms.get("with", {}), arms.get("without", {})
        lines.append(f"| {tid} | {w.get('correct', 0)}/{w.get('trials', 0)} | {w.get('used_tool', 0)}/"
                     f"{w.get('trials', 0)} | {w.get('median_model_calls', '—')} | {wo.get('correct', 0)}/"
                     f"{wo.get('trials', 0)} | {wo.get('median_model_calls', '—')} |")
    return "\n".join(lines)


# --- the run --------------------------------------------------------------------------------------

def summarise(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    by_task: Dict[str, Dict[str, Any]] = {}
    for task in TASKS:
        mine = [r for r in rows if r.get("task") == task.id]
        if not mine:
            continue
        entry: Dict[str, Any] = {
            "starting_point": task.starting_point, "trials": len(mine),
            "submitted": sum(bool(r["submitted"]) for r in mine),
            "verified": sum(bool(r["verified"]) for r in mine),
            "hidden_unchecked": sum(r["submitted"] and r.get("hidden_passed") is None for r in mine),
            "median_seconds": sorted(r["seconds"] for r in mine)[len(mine) // 2],
            "median_model_calls": sorted(r["model_calls"] for r in mine)[len(mine) // 2],
            "median_main_input_tokens": sorted(r.get("main_input_tokens") or 0 for r in mine)[len(mine) // 2],
            "subagents": sum(int(r.get("subagents") or 0) for r in mine),
        }
        if task.reproduce:
            entry["reproduced"] = sum(bool(r.get("reproduced")) for r in mine)
        by_task[task.id] = entry
    total = len(rows)
    return {"tasks": by_task, "trials": total,
            "verified": sum(bool(r.get("verified")) for r in rows),
            "submitted": sum(bool(r.get("submitted")) for r in rows)}


def report(summary: Mapping[str, Any]) -> str:
    lines = [f"Verified {summary['verified']} of {summary['trials']} trials "
             f"({summary['submitted']} submitted).", "",
             "| Task | Starting point | Submitted | Verified | Reproduced | Median s | Median model calls "
             "| Median main input tokens | Subagents |",
             "|---|---|---|---|---|---|---|---|---|"]
    for tid, e in summary["tasks"].items():
        rep = f"{e['reproduced']}/{e['trials']}" if "reproduced" in e else "—"
        lines.append(f"| {tid} | {e['starting_point']} | {e['submitted']}/{e['trials']} | "
                     f"{e['verified']}/{e['trials']} | {rep} | {e['median_seconds']} | {e['median_model_calls']} "
                     f"| {e.get('median_main_input_tokens', '—')} | {e.get('subagents', 0)} |")
    unchecked = sum(e["hidden_unchecked"] for e in summary["tasks"].values())
    if unchecked:
        lines += ["", f"{unchecked} submitted plugin(s) could not be checked (no sandbox where the "
                      "driver ran); they are not counted as verified."]
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base-url", default="http://127.0.0.1:5002")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--tasks", default=",".join(t.id for t in TASKS))
    ap.add_argument("--model", default="", help="provider:model, e.g. lumen:deepseek-v4-flash")
    ap.add_argument("--label", default="create")
    ap.add_argument("--timeout", type=float, default=1500.0)
    ap.add_argument("--follow-up", type=int, default=0, metavar="N",
                    help="after the trials, ask each task's follow-up N times with its verified "
                         "plugin installed and N times without it")
    ap.add_argument("--keep-drafts", action="store_true",
                    help="leave each trial's draft in the store (trials of a task then share it)")
    ap.add_argument("--follow-up-from", default="", metavar="DIR",
                    help="skip the create trials and take the verified plugins from DIR/rows.json")
    ap.add_argument("--switch", action="append", default=[], metavar="ID=on|off",
                    help="switch a plugin on or off for the run's turns, restored afterwards "
                         "(e.g. subagents=off for the arm without subagents)")
    args = ap.parse_args(argv)
    wanted = {}
    for item in args.switch:
        pid, _, state = item.partition("=")
        if state not in ("on", "off") or not pid:
            ap.error(f"--switch takes ID=on or ID=off, not {item!r}")
        wanted[pid] = state == "on"
    before = set_switches(args.base_url, wanted) if wanted else {}
    try:
        return _main(args)
    finally:
        if before:
            set_switches(args.base_url, before)


def _main(args: argparse.Namespace) -> int:
    provider, _, model = args.model.partition(":")
    wanted = {t.strip() for t in args.tasks.split(",") if t.strip()}
    out_dir = RUNS / args.label
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    if args.follow_up_from:
        rows = json.loads((Path(args.follow_up_from) / "rows.json").read_text(encoding="utf-8"))
        return _follow_up(args, rows, out_dir, provider, model)
    for trial in range(1, args.trials + 1):
        for task in (t for t in TASKS if t.id in wanted):
            row = run_trial(args.base_url, task, trial, out_dir, provider=provider, model=model,
                            timeout_s=args.timeout, keep_drafts=args.keep_drafts)
            rows.append(row)
            print(json.dumps({k: row.get(k) for k in ("task", "trial", "submitted", "grade",
                                                       "hidden_passed", "verified", "reproduced",
                                                       "seconds", "model_calls", "errors")}), flush=True)
            (out_dir / "rows.json").write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")
    summary = summarise(rows)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    text = report(summary)
    (out_dir / "report.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    if args.follow_up:
        return _follow_up(args, rows, out_dir, provider, model)
    return 0


def _follow_up(args: argparse.Namespace, rows: Sequence[Mapping[str, Any]], out_dir: Path,
               provider: str, model: str) -> int:
    found = run_follow_up(args.base_url, rows, out_dir, trials=args.follow_up or 3, provider=provider,
                          model=model, timeout_s=args.timeout)
    (out_dir / "follow_up.json").write_text(json.dumps(found, indent=2, default=str), encoding="utf-8")
    text = report_follow_up(summarise_follow_up(found))
    (out_dir / "follow_up.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
