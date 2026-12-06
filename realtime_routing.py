"""
realtime_routing.py
Real street-following routing via the public OSRM demo routing service
(https://router.project-osrm.org) — free, no API key required. It's a shared
public demo server: fine for a prototype/demo, not for production traffic
volumes. Distance and duration come straight from OSRM (free-flow driving
time, not live traffic).

If the request fails for any reason (offline, server unavailable, blocked
network, etc.) callers should catch the exception and fall back to the
synthetic grid router in flood_model.find_route.
"""
import numpy as np

OSRM_BASE = "https://router.project-osrm.org/route/v1/driving"


def get_street_routes(start_latlon, end_latlon, n_alternatives=3, timeout=8.0):
    """Returns a list of route dicts with real OSM street geometry:
      {distance_m, duration_s, geometry: [(lat, lon), ...]}
    Raises on failure — caller should catch and fall back."""
    import requests

    lat1, lon1 = start_latlon
    lat2, lon2 = end_latlon
    url = f"{OSRM_BASE}/{lon1},{lat1};{lon2},{lat2}"
    params = {
        "alternatives": "true" if n_alternatives > 1 else "false",
        "overview": "full",
        "geometries": "geojson",
    }
    resp = requests.get(url, params=params, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != "Ok":
        raise RuntimeError(f"OSRM returned: {data.get('code')}")

    routes = []
    for r in data["routes"][:n_alternatives]:
        coords = r["geometry"]["coordinates"]  # GeoJSON is [lon, lat]
        geometry = [(c[1], c[0]) for c in coords]
        routes.append({
            "distance_m": float(r["distance"]),
            "duration_s": float(r["duration"]),
            "geometry": geometry,
        })
    return routes


def score_route_flood_exposure(geometry, depth_lookup, node_latlon,
                                flood_threshold_mm: float = 50, severe_threshold_mm: float = 150):
    """For each sampled point on a real-street route, find the nearest
    synthetic flood-grid node and read its depth, then summarize exposure
    along the whole route."""
    if not node_latlon or not geometry:
        return {"max_depth_mm": 0.0, "n_flooded_points": 0, "n_severe_points": 0, "blocked": False}

    grid_ids = list(node_latlon.keys())
    grid_lats = np.array([v[0] for v in node_latlon.values()])
    grid_lons = np.array([v[1] for v in node_latlon.values()])

    sample = geometry[::max(1, len(geometry) // 60)]
    max_depth = 0.0
    n_flooded = n_severe = 0
    for lat, lon in sample:
        d2 = (grid_lats - lat) ** 2 + (grid_lons - lon) ** 2
        nearest = grid_ids[int(np.argmin(d2))]
        depth = depth_lookup.get(nearest, 0.0)
        max_depth = max(max_depth, depth)
        if depth >= flood_threshold_mm:
            n_flooded += 1
        if depth >= severe_threshold_mm:
            n_severe += 1

    return {
        "max_depth_mm": max_depth,
        "n_flooded_points": n_flooded,
        "n_severe_points": n_severe,
        "blocked": n_severe > 0,
    }


def synthetic_fallback_route(street_graph, depth_lookup, node_latlon, start, end):
    """Builds a route dict (same shape as get_street_routes' output) from the
    synthetic grid-line router, used when real-street routing is unavailable."""
    import flood_model as fm

    safe_path, safe_len, naive_path, naive_len, blocked = fm.find_route(street_graph, depth_lookup, start, end)
    if safe_path is None:
        return []
    geometry = [node_latlon[n] for n in safe_path]
    # ~20 km/h assumed effective urban speed for a rough duration estimate
    duration_s = (safe_len / 1000) / 20 * 3600
    exposure = score_route_flood_exposure(geometry, depth_lookup, node_latlon)
    return [{
        "distance_m": safe_len, "duration_s": duration_s, "geometry": geometry,
        "exposure": exposure, "label": "Synthetic grid route (real-street routing unavailable)",
    }]
