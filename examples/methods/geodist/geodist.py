"""Great-circle distances on a sphere.

A small method module, kept as an example of code that create mode can wrap as a tool
(docs/agent-architecture-changes.md, stage 128).
"""
import math

EARTH_RADIUS_KM = 6371.0

#: Loaded when the module is imported, so `nearest_city` cannot be called on its own.
CITIES = [line.split(",") for line in open("cities.csv").read().splitlines()[1:]]


def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km between two points given in decimal degrees."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((phi2 - phi1) / 2) ** 2
         + math.cos(phi1) * math.cos(phi2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def nearest_city(lat, lon):
    """The name of the city in cities.csv nearest to a point."""
    return min(CITIES, key=lambda c: haversine_km(lat, lon, float(c[1]), float(c[2])))[0]
