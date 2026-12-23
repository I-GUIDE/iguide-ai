"""The agent's own process opens a geodata file and nothing that the file names (architecture stage 373).

A GDAL virtual raster is a small text that names other files or addresses, and opening it made the agent's process read
them: 17 requests for one raster of four by four pixels. An ordinary GeoJSON makes a request too, when it gives its
coordinate system as an address. ``agent_runtime/gdal_formats.py`` leaves such formats out and turns GDAL's web access off.

GDAL reads that list while it is loaded. So most of this runs in processes of its own, each with what the agent has."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from agent_runtime import file_store, gdal_formats
from agent_runtime import langchain_geo_tools as geo

ROOT = Path(__file__).resolve().parents[2]

#: The formats that stay: each is a file whose data is in the file itself, or beside it under the same name. A format that
#: the libraries bring and that is on neither list goes on one of them: here, or on ``gdal_formats.LEFT_OUT``.
KEPT = {name.strip() for name in """
    GTiff, COG, SNAP_TIFF, PNG, JPEG, JP2OpenJPEG, GIF, BIGGIF, WEBP, BMP, TGA, PNM, XPM, SGI, PDF, CALS, MEM, Memory,
    GRIB, AAIGrid, GRASSASCIIGrid, AIG, ACE2, SRTMHGT, USGSDEM, DTED, JDEM, SIGDEM, Terragen, Leveller, BT, BYN, HF2, GXF, GSAG,
    GSBG, GS7BG, GSC, XYZ, ZMap, HFA, LAN, ENVI, EHdr, GenBin, ISCE, ROI_PAC, PCRaster, SAGA, RST, RRASTER, RMF, RIK, R, NWT_GRC,
    NWT_GRD, NITF, LCP, DOQ1, DOQ2, CTG, SDTS, BSB, BLX, KRO, ELAS, AirSAR, CEOS, SAR_CEOS, COSAR, CPG, ESAT, GFF, L1B, MSGN,
    NSIDCbin, IRIS, DIPEx, FIT, NOAA_B, NTv2, GTX, CTable2, LOSLAS, ISG, NGSGEOID,
    GeoJSON, GeoJSONSeq, ESRIJSON, TopoJSON, JSONFG, ESRI Shapefile, MapInfo File, GPKG, SQLite, MBTiles, PMTiles, MVT, FlatGeobuf,
    OpenFileGDB, KML, LIBKML, GPX, GML, GeoRSS, CSV, XLSX, ODS, DXF, DGN, OSM, GTFS, TIGER, AVCE00, AVCBin, S57, Idrisi, OGR_GMT,
    WAsP, Selafin, JML, PGDUMP, SVG, VDV, VFK, LVBAG, SXF, UK .NTF, Geoconcept, MiraMonVector""".split(",")}

FORMATS = """
import json, sys
{first}
import fiona, pyogrio, rasterio
with rasterio.Env() as env: names = set(env.drivers())
with fiona.Env() as env: names |= set(env.drivers())
print(json.dumps(sorted(names | set(pyogrio.list_drivers()))))
"""


def child(code, *args, **env):
    """What ``code`` prints in a process of its own, which no proxy of this machine stands in front of."""
    kept = {name: value for name, value in os.environ.items() if name not in gdal_formats.SETTINGS and "proxy" not in name.lower()}
    ran = subprocess.run([sys.executable, "-c", code, *map(str, args)], env={**kept, "PYTHONPATH": str(ROOT), "AGENT_MODE": "", **env},
                         cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert ran.returncode == 0, ran.stderr[-2000:]
    return json.loads(ran.stdout.splitlines()[-1])


def test_every_format_of_the_libraries_is_kept_or_left_out():
    """In the agent's server as it starts, so nothing there loads GDAL before the list is set."""
    left_out = set(gdal_formats.LEFT_OUT)
    assert not KEPT & left_out
    all_of_them = set(child(FORMATS.format(first="")))
    here = set(child(FORMATS.format(first="import api.server")))
    assert here - KEPT == set(), "on neither list"
    assert all_of_them - here == all_of_them & left_out
    if sys.platform == "linux":                          # GDAL only warns about a name that it does not know
        assert left_out - all_of_them == set(), "no library has it"


@pytest.mark.parametrize("package", ["agent_runtime", "extractors"])
def test_a_package_that_opens_geodata_sets_the_list_as_it_is_imported(package):
    said = child(f"import {package}, json, os, sys; print(json.dumps([os.environ['GDAL_SKIP'], sorted(sys.modules)]))")
    assert set(gdal_formats.LEFT_OUT) <= set(said[0].split(","))
    assert not {"rasterio", "geopandas", "pyogrio", "fiona"} & set(said[1])


OPEN = """
import json, sys, warnings
warnings.filterwarnings("ignore")
if "{as_the_agent}" == "True": import agent_runtime
import geopandas, rasterio
said = {{}}
for name in sys.argv[1:]:
    try:
        if name.endswith(".tif"):
            with rasterio.open(name) as raster: said[name] = int(raster.read(1, out_shape=(2, 2)).max())
        else:
            said[name] = len(geopandas.read_file(name))
    except Exception as exc:
        said[name] = type(exc).__name__
print(json.dumps(said))
"""


@pytest.fixture
def site(tmp_path):
    """A web server for the files of a folder, and what was asked of it."""
    asked = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            asked.append(self.path.split("?")[0])

    folder = tmp_path / "site"
    folder.mkdir()
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(folder)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield folder, f"http://127.0.0.1:{server.server_address[1]}", asked
    server.shutdown()
    server.server_close()


def layer(**more):
    return json.dumps({"type": "FeatureCollection", **more, "features": [
        {"type": "Feature", "properties": {"n": 1}, "geometry": {"type": "Point", "coordinates": [-88.2, 40.1]}}]})


def raster(path, size, value, **tags):
    import numpy as np
    import rasterio

    with rasterio.open(path, "w", driver="GTiff", width=size, height=size, count=1, dtype="uint8", crs="EPSG:4326",
                       transform=rasterio.transform.from_origin(-88, 41, 1 / size, 1 / size)) as made:
        made.write(np.full((1, size, size), value, "uint8"))
        if tags:
            made.update_tags(ns="OVERVIEWS", **tags)


def virtual_raster(source):
    return ('<VRTDataset rasterXSize="4" rasterYSize="4"><VRTRasterBand dataType="Byte" band="1"><SimpleSource>'
            f'<SourceFilename relativeToVRT="0">{source}</SourceFilename><SourceBand>1</SourceBand>'
            "</SimpleSource></VRTRasterBand></VRTDataset>")


def virtual_layer(source):
    return f'<OGRVRTDataSource><OGRVRTLayer name="real"><SrcDataSource>{source}</SrcDataSource></OGRVRTLayer></OGRVRTDataSource>'


def gml(schema):
    return ('<?xml version="1.0"?><wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs" xmlns:gml="http://www.opengis.net/gml" '
            'xmlns:t="http://example.org/t" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            f'xsi:schemaLocation="http://example.org/t {schema}?SERVICE=WFS&amp;VERSION=1.0.0&amp;REQUEST=DescribeFeatureType&amp;TYPENAME=a">'
            '<gml:featureMember><t:a fid="a.1"><t:at><gml:Point srsName="EPSG:4326"><gml:coordinates>1,2</gml:coordinates></gml:Point></t:at>'
            "</t:a></gml:featureMember></wfs:FeatureCollection>")


def test_a_file_is_opened_and_nothing_that_it_names(site, tmp_path):
    import rasterio

    folder, address, asked = site
    raster(folder / "real.tif", 4, 7)
    raster(folder / "small.tif", 2, 9)
    (folder / "real.geojson").write_text(layer())
    (folder / "crs.wkt").write_text(rasterio.crs.CRS.from_epsg(4326).to_wkt())
    #: What each file is read as where every format is followed, and what the agent makes of it.
    not_raster, not_layer = "RasterioIOError", "DataSourceError"
    files = {
        "raster_elsewhere.tif": (virtual_raster(folder / "real.tif"), 7, not_raster),
        "raster_on_the_web.tif": (virtual_raster(f"/vsicurl/{address}/real.tif"), 7, not_raster),
        "layer_elsewhere.geojson": (virtual_layer(folder / "real.geojson"), 1, not_layer),
        "layer_on_the_web.geojson": (virtual_layer(f"/vsicurl/{address}/real.geojson"), 1, not_layer),
        "layer_at_an_address.geojson": (virtual_layer(f"{address}/real.geojson"), 1, not_layer),
        "linked_schema.gml": (gml(f"{address}/schema.xsd"), 1, 1),
        "linked_crs.geojson": (layer(crs={"type": "link", "properties": {"href": f"{address}/crs.wkt", "type": "ogcwkt"}}), 1, 1),
    }
    for name, (text, _, _) in files.items():
        (tmp_path / name).write_text(text)
    raster(tmp_path / "linked_overview.tif", 4, 7, OVERVIEW_FILE=f"/vsicurl/{address}/small.tif")
    raster(tmp_path / "plain.tif", 4, 7)
    (tmp_path / "plain.geojson").write_text(layer())
    expected = {**{name: (followed, opened) for name, (_, followed, opened) in files.items()},
                "linked_overview.tif": (9, 7), "plain.tif": (7, 7), "plain.geojson": (1, 1)}

    def opened(as_the_agent, **env):
        asked.clear()
        said = child(OPEN.format(as_the_agent=as_the_agent), *(tmp_path / name for name in expected), **env)
        return {name: said[str(tmp_path / name)] for name in expected}, set(asked)

    followed = {name: values[0] for name, values in expected.items()}
    alone = {name: values[1] for name, values in expected.items()}
    said, requests = opened(False)
    assert said == followed and requests >= {"/real.tif", "/small.tif", "/real.geojson", "/schema.xsd", "/crs.wkt"}
    assert opened(True) == (alone, set())
    # No proxy is used for this host, so that setting does not hold there. The others do.
    assert opened(True, NO_PROXY="127.0.0.1") == (alone, {"/crs.wkt"})


DRAWN = """
import json, sys
import numpy as np, rasterio
from rasterio.transform import array_bounds, from_bounds
from rasterio.warp import calculate_default_transform
rasterio.Env().__enter__()                       # loaded with every format, before the agent leaves any out
from agent_runtime import terrain_tools
said = []
for crs, cols, rows, *box in json.loads(sys.argv[1]):
    here = from_bounds(*box, cols, rows)
    there, width, height = calculate_default_transform(crs, "EPSG:4326", cols, rows, *box)
    frame = terrain_tools._grid_frame((rows, cols), here, box, rasterio.crs.CRS.from_string(crs))
    drawn, bounds = terrain_tools._to_lonlat_grid(np.ones((rows, cols)), frame)
    off = np.abs(np.subtract(bounds, array_bounds(height, width, there))).max() / there.a
    said.append([[height, width], list(drawn.shape), float(off), float(np.isfinite(drawn).mean())])
print(json.dumps(said))
"""


def test_a_projected_raster_is_drawn_on_the_grid_that_rasterio_chooses():
    """rasterio opens a virtual raster of its own to choose it, so the terrain tools compute it (``_to_lonlat_grid``)."""
    rasters = [["EPSG:32616", 300, 200, 390000, 4394000, 399000, 4400000], ["EPSG:32719", 100, 400, 250000, 6200000, 253000, 6212000],
               ["EPSG:5070", 250, 250, 500000, 1900000, 562500, 1962500], ["EPSG:3435", 80, 120, 1000000, 1900000, 1008000, 1912000],
               ["EPSG:32601", 200, 200, 160000, 5782000, 178000, 5800000], ["EPSG:3413", 600, 600, -300000, 246000, -246000, 300000]]
    for (crs, *_), (chosen, drawn, off, filled) in zip(rasters, child(DRAWN, json.dumps(rasters))):
        assert drawn == chosen and off < 1.01 and filled > 0, (crs, chosen, drawn, off, filled)


def test_what_the_machines_owner_left_out_stays_left_out():
    for theirs, names in (("", []), ("ECW JP2ECW", ["ECW", "JP2ECW"]), ("ESRI Shapefile, ECW,VRT", ["ESRI Shapefile", "ECW", "VRT"])):
        env = {"GDAL_SKIP": theirs, "OTHER": "as it was"}
        gdal_formats.apply(env)
        found = env["GDAL_SKIP"].split(",")
        assert found[:len(names)] == names and set(found) == {*names, *gdal_formats.LEFT_OUT} and len(found) == len(set(found))
        before = dict(env)
        gdal_formats.apply(env)
        assert env == before and env["OTHER"] == "as it was"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FILE_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("AGENT_PUBLIC_BASE_URL", "")
    return tmp_path


NOT_OPENED = {
    "mosaic.vrt": (virtual_raster("a.tif"), "it holds no data"),
    "mosaic.tif": ('<?xml version="1.0"?>\n<!-- made by gdalbuildvrt -->\n' + virtual_raster("a.tif"), "it holds no data"),
    "roads.geojson": (virtual_layer("roads.shp"), "it holds no data"),
    "tiles.gti": ("<GDALTileIndexDataset></GDALTileIndexDataset>", "it holds no data"),
    "service.xml": ("<GDAL_WMS><Service/></GDAL_WMS>", "it holds no data"),
    "slope.gdalg.json": ('{"type": "gdal_streamed_alg", "command_line": "gdal raster slope a.tif"}', "it holds no data"),
    "depth.nc": ("CDF\x01 and so on", "a NetCDF or HDF file"),
    "linked.geojson": (layer(crs={"type": "link", "properties": {"href": "http://example.org/crs"}}), "given as a web address"),
}


@pytest.mark.parametrize("name", NOT_OPENED)
def test_the_answer_says_why_a_file_is_not_opened_and_what_to_do(store, name):
    body, reason = NOT_OPENED[name]
    file_id = file_store.create_output_file(name, body)["file_id"]
    with pytest.raises(ValueError) as said:
        geo._resolve(file_id)
    assert str(said.value).startswith(f"{name} is not opened here, because ") and reason in str(said.value)
    assert "Open it in code" in str(said.value)


def test_a_picture_is_made_from_the_raster_itself_and_not_from_a_smaller_copy_that_it_names(store, monkeypatch):
    """GDAL takes the copy when it is asked for fewer pixels (stage 375), and the copy may be anybody's file."""
    import rasterio

    from agent_runtime import terrain_tools

    raster(store / "small.tif", 4, 9)
    raster(store / "own.tif", 8, 7, OVERVIEW_FILE=str(store / "small.tif"))
    with rasterio.open(store / "own.tif") as src:
        assert (src.read(1, out_shape=(4, 4)) == 9).all()
    monkeypatch.setattr(terrain_tools, "_PICTURE", 4)
    drawn = terrain_tools.drapable_geotiff(store / "own.tif")["values"]
    assert drawn.shape == (4, 4) and (drawn == 7).all()


def test_every_tool_for_layers_and_rasters_passes_the_reason_on(store):
    from agent_runtime.rs_embed_tools import make_rs_embed_tools, make_rs_embed_zonal_tools
    from agent_runtime.terrain_tools import make_terrain_tools

    name = "depth_of_the_lake_in_spring.nc"
    file_id = file_store.create_output_file(name, "CDF\x01 and so on")["file_id"]
    tools = {tool.name: tool for tool in (*geo.make_langchain_geo_tools(), *make_terrain_tools(), *make_rs_embed_tools(),
                                          *make_rs_embed_zonal_tools())}
    for tool, args in {
        "inspect_vector": {"file_id": file_id}, "add_map_layer": {"file_id": file_id}, "add_raster_layer": {"file_id": file_id},
        "terrain_derivative": {"raster_file_id": file_id}, "embed_region": {"file_id": file_id}, "embed_zones": {"file_id": file_id},
        "dem_for_region": {"file_id": file_id},
    }.items():
        said = json.loads(tools[tool].func(**args))
        assert not said["ok"] and f"{name} is not opened here" in said["error"] and "features as a GeoPackage" in said["error"], (tool, said)


def test_a_layer_that_is_nowhere_is_said_to_have_no_geometry(store):
    import geopandas
    from shapely import Point

    from agent_runtime.rs_embed_tools import _resolve_bbox

    geopandas.GeoDataFrame({"n": [1]}, geometry=[Point()], crs="EPSG:4326").to_file(store / "nowhere.gpkg")
    file_id = file_store.create_output_file_from_path(store / "nowhere.gpkg")["file_id"]
    assert "it has no geometry" in _resolve_bbox(None, None, None, file_id, 0)["error"]


@pytest.mark.parametrize("name, body", [
    ("plain.geojson", layer()), ("named_crs.geojson", layer(crs={"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::4326"}})),
    ("table.csv", "lat,lon\n1,2\n"), ("empty.csv", "")])
def test_an_ordinary_file_is_opened(store, name, body):
    file_id = file_store.create_output_file(name, body)["file_id"]
    assert geo._resolve(file_id)[1]["file_id"] == file_id


def test_an_hdf5_file_is_known_by_its_first_bytes(tmp_path):
    (tmp_path / "a.h5").write_bytes(b"\x89HDF\r\n\x1a\n" + bytes(64))
    (tmp_path / "b.csv").write_bytes(b"name\nCDF\x01\n")              # not where a NetCDF file has them
    assert "NetCDF or HDF" in gdal_formats.why_not(tmp_path / "a.h5") and gdal_formats.why_not(tmp_path / "b.csv") == ""
