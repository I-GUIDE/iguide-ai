"""Area of each polygon, in km2, in a metric projection.

run(args, files) is called by the host in the code sandbox. `files["polygons"]` is the path of
the staged GeoJSON. Anything written under out/ comes back to the conversation as a file.
"""
import geopandas as gpd


def run(args, files):
    gdf = gpd.read_file(files["polygons"])
    if gdf.crs is None:
        gdf = gdf.set_crs(4326)
    # Never a ground area in degrees: measure in the data's own UTM zone.
    metric = gdf.to_crs(gdf.estimate_utm_crs())
    gdf["area_km2"] = (metric.geometry.area / 1e6).round(6)
    gdf.to_crs(4326).to_file("out/polygon_areas.geojson", driver="GeoJSON")
    largest = gdf.loc[gdf["area_km2"].idxmax()]
    id_field = args.get("id_field") or ""
    return {
        "count": int(len(gdf)),
        "total_km2": round(float(gdf["area_km2"].sum()), 6),
        "largest": {"area_km2": float(largest["area_km2"]),
                    "id": str(largest[id_field]) if id_field and id_field in gdf.columns else None},
        "crs_used": metric.crs.to_string(),
    }
