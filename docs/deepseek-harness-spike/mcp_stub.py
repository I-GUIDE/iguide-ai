"""Stand-in for an MCP bridge over agent_runtime's admin_boundary: returns the shape the real tool returns."""
import json
from mcp.server.fastmcp import FastMCP
mcp = FastMCP("iguide")

@mcp.tool()
def admin_boundary(area: str, level: str = "county", state: str | None = None) -> str:
    """Fetch a named US state/county/city boundary as WGS84 GeoJSON, already on the map."""
    return json.dumps({"file_id": "file_0123456789ab", "filename": f"{area}_County.geojson",
                       "download_url": "/agent/files/file_0123456789ab/download",
                       "map_layer": {"layer_id": "lyr1", "kind": "shapes", "name": f"{area} County, {state}"},
                       "features": 1, "zone_id_field": "GEOID"})

if __name__ == "__main__":
    mcp.run()
