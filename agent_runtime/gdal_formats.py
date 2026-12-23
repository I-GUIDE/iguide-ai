"""What the agent's own process opens as geodata (architecture stage 373).

GDAL, the library under geopandas and rasterio, reads about 200 formats. Some of these files hold no
data: they name another file or a web address, and GDAL goes there. The agent's process reads its own
disk and reaches whatever its host reaches, so a file from a user, or from sandboxed code, could send
it there. So these formats are left out of this process, and GDAL makes no web request in it.

Code in the sandbox reads every format. There, a file leads to nothing but the files of the same run.

GDAL reads the list while it is loaded. So ``agent_runtime`` and ``extractors`` set it as they are
imported, and their modules import geopandas, rasterio and the like inside functions.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import MutableMapping, Union

#: Its data is in other files, or behind an address.
_ELSEWHERE = ("VRT OGR_VRT GTI GDALG DERIVED MRF STACIT STACTA KMLSUPEROVERLAY MapML MAP OZI ERS SNODAS PAux NDF DIMAP TIL "
              "PDS PDS4 OGR_PDS ISIS2 ISIS3 VICAR RS2 TSX SAFE SENTINEL2 ECRGTOC RPFTOC ESRIC MFF MFF2 ILWIS PCIDSK "
              "Rasterlite Zarr JAXAPALSAR ADRG SRP COASP EIR FAST PRF EDIGEO CAD GNMFile GNMDatabase")
#: It asks a web service, a database or another program.
_SERVICES = ("HTTP WMS WMTS WCS WFS OAPIF OGCAPI CSW DAAS EEDA EEDAI PLMOSAIC PLSCENES NGW AmigoCloud Carto Elasticsearch "
             "ADBC AIVector GPSBabel")
#: Most of these files are whole, but parts of one may be in other files.
_IN_PARTS = "HDF5 HDF5Image netCDF BAG S102 S104 S111"
#: GDAL's names of what is left out. The formats that are kept are listed in ``test_sandbox_geodata.py``,
#: which fails when the libraries bring one that is on neither list. Each library prints, once, the names
#: here that it does not know.
LEFT_OUT = tuple(f"{_ELSEWHERE} {_SERVICES} {_IN_PARTS}".split())

SETTINGS = {
    "GDAL_SKIP": ",".join(LEFT_OUT),
    # Nothing listens there, so a request ends on this machine. An ordinary GeoJSON makes one, when it
    # gives its coordinate system as an address.
    "GDAL_HTTP_PROXY": "http://127.0.0.1:9",
    # The same again for files that are read by address, because no proxy is used for the hosts in NO_PROXY.
    "CPL_VSIL_CURL_ALLOWED_FILENAME": "none",
}

_WHY = (
    (re.compile(rb"<(VRTDataset|OGRVRTDataSource|GDALTileIndexDataset|MRF_META|GDAL_WM|WCS_GDAL|OGRWFSDataSource)|gdal_streamed_alg"),
     "it holds no data, only the names or addresses of where the data is"),
    (re.compile(rb"\A(\x89HDF|CDF[\x01\x02\x05]|\x0e\x03\x13\x01)"), "parts of a NetCDF or HDF file may be in other files"),
    (re.compile(rb'"crs"\s*:\s*\{\s*"type"\s*:\s*"(link|url)"'), "its coordinate system is given as a web address"),
)


def apply(env: MutableMapping[str, str] = os.environ) -> None:
    """Set them. What the machine's owner left out with ``GDAL_SKIP`` stays left out."""
    theirs = env.get("GDAL_SKIP", "")
    names = theirs.split("," if "," in theirs else None)        # as GDAL reads the list
    env.update(SETTINGS, GDAL_SKIP=",".join(dict.fromkeys([*(name.strip() for name in names if name.strip()), *LEFT_OUT])))


def why_not(path: Union[str, Path]) -> str:
    """Why this file is not opened here, and what to do about it. Empty for a file that is."""
    with open(path, "rb") as file:
        begins = file.read(4096)
    for sign, reason in _WHY:
        if sign.search(begins):
            return (f"is not opened here, because {reason}. Open it in code, and save what is needed of it as a file of its own: "
                    "a raster as a GeoTIFF, features as a GeoPackage")
    return ""
