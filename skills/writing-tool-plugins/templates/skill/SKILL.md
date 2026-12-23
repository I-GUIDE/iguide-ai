---
name: county-tract-embeddings
description: Use when the user asks for satellite embeddings of the census tracts in a named US county, averaged per tract and drawn on the map.
metadata:
  tags: embeddings, census, tracts
  iguide-format: "1"
---

# Tract embeddings for a county

What worked in the conversation this was saved from, in the order it ran.

1. `admin_boundary(area="<county>", level="county", state="<state>", subdivide="tracts")`. It
   returns the tracts as one GeoJSON with a `GEOID` column, already on the map.
2. `embed_zones(file_id=<the boundary's file_id>, zone_id_field="GEOID", year=<year>)`. A county's
   tracts can need over a thousand image tiles, so the user is asked before it starts. For a few
   tracts, pass their GEOIDs as `zone_ids`.
3. `add_map_layer(file_id=<embed_zones' file_id>, style="choropleth", column="pc1")`.

Check before answering: the layer has one row per tract (48 for Champaign County, Illinois), and
the answer names the embedding model and year the tool reported, not the defaults.
