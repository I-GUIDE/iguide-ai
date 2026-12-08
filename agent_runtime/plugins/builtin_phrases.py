"""What each built-in plugin's tool calls are doing, in words (stage 322).

One table per built-in manifest, keyed by the tool names that manifest binds. ``builtin.py`` gives
each manifest its own (``describe=PHRASES["overlay"]``), so a plugin answers only for its own
tools, and ``test_tool_phrases.py`` holds every bound tool to a phrase from its own plugin.

Ported from the page's table (``map-ui-prototype/src/toolPhrases.ts``, read 2026-10-17), which
stays as the page's fallback for a server older than this stage. The argument names are the
tools' own. A file_id goes through ``f``, which names the file as its owner knows it.
"""
from __future__ import annotations

import re
from typing import Any, Dict

from agent_runtime.tool_phrases import cells, join, listing, named, number, quote, table, text, where


def _sentence(value: str, limit: int = 110) -> str:
    t = " ".join(str(value).split()).rstrip(".")
    return t if len(t) <= limit else t[: limit - 1] + "…"


def _first_comment(code: str) -> str:
    """The first comment or docstring line of a program, if it says something."""
    for raw in str(code or "").split("\n")[:15]:
        line = raw.strip()
        if not line:
            continue
        doc = re.match(r"^(?:\"\"\"|''')\s*(.+?)\s*(?:\"\"\"|''')?$", line)
        if doc and doc.group(1):
            return doc.group(1)
        hashed = re.match(r"^#\s*(.+)$", line)
        if hashed:
            if re.match(r"^!|coding[:=]|^-\*-", hashed.group(1)):
                continue
            return hashed.group(1)
        if not re.match(r"^(import|from)\s", line):
            return ""
    return ""


def code_run(a: Dict[str, Any]) -> str:
    """"Executing code to …", from the run's purpose, label, first comment or entrypoint."""
    purpose = re.sub(r"^to\s+", "", str(a.get("purpose") or "").strip(), flags=re.I)
    if purpose:
        if re.match(r"^[A-Z][a-z]", purpose):
            purpose = purpose[0].lower() + purpose[1:]
        return f"Executing code to {_sentence(purpose)}"
    label = str(a.get("label") or "").strip()
    if label:
        return f"Executing code: {_sentence(re.sub(r'[_-]+', ' ', label))}"
    comment = _first_comment(a.get("code") or "")
    if comment:
        return f"Executing code: {_sentence(comment)}"
    entry = str(a.get("entrypoint") or "").strip()
    return f"Running {entry}" if entry else "Executing code"


def _by(a: Dict[str, Any], key: str = "column", word: str = "by") -> str:
    return f"{word} {text(a.get(key), 30)}" if a.get(key) else ""


def _paren(value: Any, limit: int = 30) -> str:
    return f"({text(value, limit)})" if value not in (None, "") else ""


# Tools two manifests bind take the same words in both.
_WEB = {
    "web_search": lambda a, f: join("Searching the web for", quote(a.get("query"))),
    "web_fetch": lambda a, f: join("Reading", text(a.get("url"), 70)),
}
_DELIVERY = {
    "add_map_layer": lambda a, f: join("Adding", f(a.get("file_id")), "to the map",
                                       f"as {text(a.get('render'))}" if a.get("render") and a.get("render") != "auto" else "",
                                       _by(a)),
    "add_raster_layer": lambda a, f: join("Adding", f(a.get("file_id")), "to the map"),
}
_LIST_FILES = {"list_conversation_files": lambda a, f: "Listing this conversation's files"}


_MAP_VERBS = {"list": "Listing", "show": "Showing", "hide": "Hiding", "show_only": "Showing only",
              "remove": "Removing", "rename": "Renaming", "opacity": "Changing the opacity of",
              "zoom_to": "Zooming to", "bring_to_front": "Bringing to the front", "send_to_back": "Sending to the back",
              "group": "Grouping", "ungroup": "Ungrouping", "color": "Recolouring"}


PHRASES = {
    "skills": table({
        "list_available_skills": lambda a, f: "Listing the available skills",
        "load_skill": lambda a, f: join("Loading the skill", quote(a.get("name"))),
    }),
    "request_capability": table({
        "request_capability": lambda a, f: join("Asking for", text(a.get("capability")),
                                                f"({text(a.get('reason'), 60)})" if a.get("reason") else ""),
    }),
    "qgis": table({
        "qgis_processing_help": lambda a, f: join("Reading QGIS help for",
                                                  text(a.get("algorithm") or a.get("algorithm_id") or "")),
        "qgis_processing_run": lambda a, f: join("Running QGIS", text(a.get("algorithm"))),
        "qgis_metric_buffer": lambda a, f: join("Buffering in QGIS",
                                                f"by {text(a.get('distance_meters'))} m" if a.get("distance_meters") is not None else ""),
        "qgis_map_image": lambda a, f: "Rendering a map in QGIS",
        "pyqgis_layer_summary": lambda a, f: join("Inspecting", named(a.get("layer_name") or a.get("layer_path"), f),
                                                  "in QGIS"),
    }),
    "kb": table({
        "agent_kb_search": lambda a, f: join("Searching the I-GUIDE knowledge base for", quote(a.get("query"))),
        "get_kb_block": lambda a, f: join("Reading knowledge-base entry", text(a.get("doc_id"))),
        "kb_method_search": lambda a, f: join("Looking up methods for", quote(a.get("query"))),
        "get_method_contract": lambda a, f: join("Reading how to call", text(a.get("symbol"))),
        **_WEB,
    }),
    "geo_analysis": table({
        "kb_select_rows": lambda a, f: join("Selecting rows of", f(a.get("df_file_id")), _by(a, "column", "where"),
                                            f"is {text(a.get('values_csv'), 30)}" if a.get("values_csv") else ""),
        "heatmap_image": lambda a, f: join("Drawing a heat map image of", f(a.get("points_file_id"))),
        "choropleth_image": lambda a, f: join("Drawing a choropleth image of", f(a.get("gdf_file_id")), _by(a)),
    }),
    "geocode": table({
        "geocode_places": lambda a, f: join("Locating", listing(a.get("places"))),
        "reverse_geocode": lambda a, f: (f"Naming the places at {len(a['points'])} points"
                                         if isinstance(a.get("points"), list) and len(a["points"]) > 1
                                         else "Naming the place at a point"),
    }),
    "osm": table({
        "overpass_search": lambda a, f: join("Searching OpenStreetMap for", text(a.get("feature"), 50) or "features",
                                             f"in {text(a.get('place'), 50)}" if a.get("place")
                                             else "in the given area" if a.get("bbox") else ""),
    }),
    "staging": table({
        "stage_url": lambda a, f: join("Fetching", text(a.get("filename")) or text(a.get("url"), 70)),
        "stage_element": lambda a, f: join("Fetching platform element", text(a.get("element_id"))),
        "list_staged_inputs": lambda a, f: "Listing the staged inputs",
    }),
    "admin_boundary": table({
        "admin_boundary": lambda a, f: join("Fetching the boundary of",
                                            text(a.get("area") or a.get("name"), 50) or "the area",
                                            _paren(a.get("state"))),
    }),
    "map_delivery": table(dict(_DELIVERY)),
    "map_control": table({
        "map_action": lambda a, f: ("Listing the layers on the map" if text(a.get("action")).lower() == "list" else
                                    join(_MAP_VERBS.get(text(a.get("action")).lower(), "Changing"),
                                        listing(a.get("layers"), 3) or "layers on the map",
                                        f"to {quote(a.get('label'))}" if a.get("label") else "")),
    }),
    "conversation_files": table(dict(_LIST_FILES)),
    "file_tools": table({
        "read_text_file": lambda a, f: join("Reading", named(a.get("path"), f)),
        "inspect_file_for_analysis": lambda a, f: join("Reading", named(a.get("path"), f)),
        "write_text_file": lambda a, f: join("Writing", text(a.get("path"))),
        "write_output_file": lambda a, f: join("Saving", text(a.get("filename"))),
        **_LIST_FILES,
    }),
    "geo_vector": table({
        **_DELIVERY,
        "render_map_image": lambda a, f: join("Drawing a map image of", f(a.get("file_id")), _by(a)),
        "inspect_vector": lambda a, f: join("Inspecting", f(a.get("file_id"))),
        "vector_to_geojson": lambda a, f: join("Converting", f(a.get("file_id")), "to GeoJSON"),
        "reproject_vector": lambda a, f: join("Reprojecting", f(a.get("file_id")),
                                              f"to {text(a.get('target_crs'))}" if a.get("target_crs") else ""),
        "vector_spatial_join": lambda a, f: join("Joining", f(a.get("left_file_id")), "with", f(a.get("right_file_id")),
                                                 _paren(a.get("predicate"))),
    }),
    "overlay": table({
        "clip_layer": lambda a, f: join("Clipping", f(a.get("target_file_id")), "to", f(a.get("clip_file_id"))),
        "dissolve_layer": lambda a, f: join("Dissolving", f(a.get("file_id")), _by(a, "by")),
        "intersect_layers": lambda a, f: join("Intersecting", f(a.get("left_file_id")), "with", f(a.get("right_file_id"))),
        "erase_layer": lambda a, f: join("Removing", f(a.get("erase_file_id")), "from", f(a.get("target_file_id"))),
        "buffer_layer": lambda a, f: join("Buffering", f(a.get("file_id")),
                                          join("by", text(a.get("distance")), text(a.get("units")))
                                          if a.get("distance") is not None else ""),
        "simplify_layer": lambda a, f: join("Simplifying", f(a.get("file_id"))),
        "geometry_summary": lambda a, f: join("Measuring the shapes in", f(a.get("file_id"))),
    }),
    "aggregate": table({
        "select_by_attribute": lambda a, f: join("Selecting from", f(a.get("file_id")),
                                                 join("where", text(a.get("column"), 30), text(a.get("op")),
                                                      text(a.get("value"), 30)) if a.get("column") else ""),
        "count_points_in_areas": lambda a, f: join("Counting", f(a.get("points_file_id")), "in", f(a.get("areas_file_id"))),
        "aggregate_to_grid": lambda a, f: join("Gridding", f(a.get("points_file_id")),
                                               f"into {text(a.get('cell_km'))} km cells" if a.get("cell_km") else ""),
        "nearest_distance": lambda a, f: join("Measuring the distance from", f(a.get("from_file_id")),
                                              "to the nearest of", f(a.get("to_file_id"))),
        "cluster_points": lambda a, f: join("Finding clusters in", f(a.get("file_id"))),
        "summary_statistics": lambda a, f: join("Summarising", f(a.get("file_id")), _paren(a.get("column")), _by(a, "by")),
    }),
    "temporal": table({
        "detect_time_column": lambda a, f: join("Finding the time column in", f(a.get("file_id"))),
        "filter_by_time": lambda a, f: join("Filtering", f(a.get("file_id")),
                                            f"to {text(a.get('start')) or '…'} – {text(a.get('end')) or '…'}"
                                            if a.get("start") or a.get("end") else ""),
        "time_series": lambda a, f: join("Building a time series of", f(a.get("file_id")), _paren(a.get("freq"))),
        "compare_periods": lambda a, f: join("Comparing two periods of", f(a.get("file_id"))),
        "temporal_hotspots": lambda a, f: join("Finding emerging hot spots in", f(a.get("file_id"))),
    }),
    "spatial_stats": table({
        "global_spatial_autocorrelation": lambda a, f: join("Testing", f(a.get("file_id")), _paren(a.get("column")),
                                                            "for spatial clustering (Moran’s I)"),
        "local_moran_lisa": lambda a, f: join("Finding local clusters and outliers in", f(a.get("file_id")),
                                              _paren(a.get("column"))),
        "local_getis_ord": lambda a, f: join("Finding hot and cold spots in", f(a.get("file_id")), _paren(a.get("column"))),
        "moran_scatterplot": lambda a, f: join("Drawing a Moran scatterplot of", f(a.get("file_id"))),
        "spatial_regression": lambda a, f: join("Fitting a spatial regression of", text(a.get("y_column"), 30), "on",
                                                listing(a.get("x_columns"), 3)),
        "regionalize": lambda a, f: join("Grouping", f(a.get("file_id")),
                                         f"into {text(a.get('n_regions'))} regions" if a.get("n_regions") else "into regions"),
        "spatial_weights": lambda a, f: join("Building neighbour weights for", f(a.get("file_id"))),
    }),
    "rs_embed": table({
        "list_embedding_models": lambda a, f: "Listing the satellite embedding models",
        "list_prediction_heads": lambda a, f: "Listing the prediction models",
        "list_embedding_packages": lambda a, f: "Listing saved embedding packages",
        "embed_region": lambda a, f: join("Embedding satellite imagery", where(a, f),
                                          f"with {listing(a.get('models'), 3)}" if a.get("models")
                                          else f"with {text(a.get('model'))}" if a.get("model") else ""),
        "segment_region": lambda a, f: join("Segmenting satellite imagery", where(a, f)),
        "embedding_change": lambda a, f: join("Measuring change between", listing(a.get("years"), 3) or "years", where(a, f)),
        "compare_regions": lambda a, f: "Comparing two regions in satellite embeddings",
        "align_embedding_colors": lambda a, f: "Aligning embedding colours across images",
        "predict_for_region": lambda a, f: join("Predicting land cover", where(a, f)),
        "predict_from_package": lambda a, f: join("Predicting from", f(a.get("file_id"))),
    }),
    "rs_embed_zonal": table({
        "embed_zones": lambda a, f: join("Embedding satellite imagery for each zone of", f(a.get("file_id"))),
        "fit_zone_model": lambda a, f: join("Fitting a model of", text(a.get("label_column"), 30) or "zone labels",
                                            "from", f(a.get("vectors_csv_file_id"))),
    }),
    "terrain": table({
        "dem_for_region": lambda a, f: join("Fetching elevation", where(a, f)),
        "zonal_stats_for_raster": lambda a, f: join("Summarising", f(a.get("raster_file_id")), "within",
                                                    f(a.get("polygons_file_id"))),
        "terrain_derivative": lambda a, f: join("Computing", text(a.get("kind")) or "a terrain derivative", "from",
                                                f(a.get("raster_file_id"))),
        "inundation_at_level": lambda a, f: join("Mapping flooding at",
                                                 f"{text(a.get('level_m'))} m" if a.get("level_m") is not None else "a water level",
                                                 "on", f(a.get("raster_file_id"))),
    }),
    "code_exec": table({
        "execute_code": lambda a, f: code_run(a),
        "write_workspace_file": lambda a, f: join("Writing", text(a.get("path"))),
        "read_workspace_file": lambda a, f: join("Reading", text(a.get("path"))),
        "edit_workspace_file": lambda a, f: join("Editing", text(a.get("path"))),
    }),
    "public_data": table({
        "fetch_public_data": lambda a, f: join("Downloading", text(a.get("filename")) or text(a.get("url"), 70)),
    }),
    "unified_retrieval": table({
        "keyword_search": lambda a, f: join("Searching the platform for", quote(a.get("query"))),
        "semantic_search": lambda a, f: join("Searching the platform for", quote(a.get("query"))),
        "spatial_search": lambda a, f: join("Searching the platform by location for", quote(a.get("query"))),
        "opengeodata_search": lambda a, f: join("Searching OpenGeoData for", quote(a.get("query"))),
        "neo4j_search": lambda a, f: join("Searching the knowledge graph for", quote(a.get("query"))),
        "neo4j_get_element_by_id": lambda a, f: join("Opening platform element", text(a.get("element_id"))),
        "neo4j_explore_related_nodes": lambda a, f: join("Finding elements related to", text(a.get("element_id"))),
        **_WEB,
    }),
    "create_mode": table({
        "plugin_gallery_search": lambda a, f: join("Searching existing tools for", quote(a.get("query"))),
        "plugin_draft_from_conversation": lambda a, f: "Gathering this conversation's scripts for a tool",
        "plugin_source_repository": lambda a, f: join("Reading the repository", text(a.get("url"), 70),
                                                      f"at {text(a.get('path'), 40)}" if a.get("path") else ""),
        "plugin_source_paper": lambda a, f: join("Reading the paper", f(a.get("file_id")) if a.get("file_id")
                                                 else text(a.get("doi"), 60)),
        "plugin_draft_start": lambda a, f: (join("Starting a draft from your tool", quote(a.get("existing")))
                                            if a.get("existing") else
                                            join("Starting a tool draft", f"from the {text(a.get('template'))} template"
                                                 if a.get("template") else "")),
        "plugin_guide": lambda a, f: join("Reading the tool guide", f"on {text(a.get('topic'), 40)}" if a.get("topic") else ""),
        "plugin_draft_write": lambda a, f: join("Writing", text(a.get("path")), "in the draft"),
        "plugin_draft_read": lambda a, f: join("Reading", text(a.get("path")) or "the draft",
                                               "in the draft" if a.get("path") else ""),
        "plugin_draft_test": lambda a, f: "Testing the tool draft",
        "plugin_draft_submit": lambda a, f: "Submitting the tool draft",
    }),
    "subagents": table({
        "spawn_subagent": lambda a, f: join("Asking the", text(a.get("agent"), 40), "subagent to",
                                            text(a.get("task"), 80) or "help"),
    }),
    "ask_user": table({
        "ask_user": lambda a, f: join("Asking you", quote(a.get("question"), 90)),
    }),
    "compute_env": table({
        "request_network_host": lambda a, f: join("Asking you to allow", text(a.get("host"), 60) or "a host"),
    }),
}
