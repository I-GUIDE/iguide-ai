---
name: polygon-area
description: How to measure polygon areas correctly with the polygon_area_km2 tool.
---
Use `polygon_area_km2` on a GeoJSON file of polygons when the user asks how large areas are.
It measures in the polygons' UTM zone, so its km2 are ground areas, never degrees squared.
Then put the file it writes (`polygon_areas.geojson`) on the map with add_map_layer, coloured
by `area_km2`, if the user wants to see them.

The test's expected total: at the equator a degree of longitude is 111.320 km and a degree of
latitude 110.574 km, so the 0.01 degree square is 1.2309 km2 and the 0.02 degree one 4.9236 km2,
6.1545 km2 together, times the UTM zone's area scale (0.9996 squared) = 6.150 km2.
