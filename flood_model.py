"""
flood_model.py
Core simulation engine for the Urban Flood Nowcasting prototype (SIH26085).

Pipeline implemented:
    rainfall -> surface runoff -> drainage-network capacity -> surcharge/backflow -> street flood depth

All inputs (terrain, drainage network, land use) are SYNTHETIC and clearly
labelled as such. This is a prototype, not a calibrated hydraulic model.
"""

import numpy as np
import pandas as pd
import networkx as nx

OUTFALL = "OUTFALL"

# Default map anchor: Gariahat crossing, South Kolkata (22.5197 N, 88.3653 E).
# The synthetic grid is centered on this real-world point purely so the
# prototype renders on an actual street map; the terrain/drainage under it
# remain synthetic.
DEFAULT_ANCHOR_LAT = 22.5197
DEFAULT_ANCHOR_LON = 88.3653

# Real, well-known localities around the anchor (South Kolkata), used only to
# generate human-readable "area names" for synthetic zones — not real ward
# boundaries. Coordinates are each locality's actual center point.
NEARBY_LOCALITIES = [
    ("Gariahat", 22.5197, 88.3653),
    ("Ballygunge", 22.5290, 88.3620),
    ("Deshapriya Park", 22.5183, 88.3537),
    ("Kalighat", 22.5167, 88.3460),
    ("Dhakuria", 22.5104, 88.3711),
]

# ---------------------------------------------------------------------------
# Risk thresholds (synthetic street-flood depth in mm of standing water)
# ---------------------------------------------------------------------------
RISK_THRESHOLDS = [
    (15, "Safe"),
    (50, "Watch"),
    (150, "Flood risk"),
    (float("inf"), "Severe flood"),
]
RISK_COLORS = {
    "Safe": "#2E7D32",
    "Watch": "#F9A825",
    "Flood risk": "#EF6C00",
    "Severe flood": "#C62828",
}


def classify_risk(depth_mm: float) -> str:
    for threshold, label in RISK_THRESHOLDS:
        if depth_mm < threshold:
            return label
    return "Severe flood"


# ---------------------------------------------------------------------------
# 1. Synthetic city: terrain (DEM-like), slope, imperviousness
# ---------------------------------------------------------------------------
def generate_city(grid_size: int = 12, seed: int = 42, cell_size_m: float = 100.0,
                   anchor_lat: float = DEFAULT_ANCHOR_LAT, anchor_lon: float = DEFAULT_ANCHOR_LON) -> pd.DataFrame:
    """Build a synthetic city grid with elevation, imperviousness and land use.

    Elevation slopes generally toward the bottom-right corner (the low point
    of the map, where the drainage network outfalls), with smoothed random
    noise layered on top so the terrain isn't a perfect ramp.

    The grid is also georeferenced: its center is placed at (anchor_lat,
    anchor_lon) and each block gets a real lat/lon so it can be drawn on an
    actual street map. Only the *placement* is real — elevation, drainage and
    rainfall stay synthetic.
    """
    rng = np.random.RandomState(seed)

    xs, ys = np.meshgrid(np.arange(grid_size), np.arange(grid_size), indexing="ij")

    # Overall downhill gradient toward (grid_size-1, grid_size-1)
    gradient = (grid_size - 1 - xs).astype(float) + (grid_size - 1 - ys).astype(float)

    # Smoothed noise so the terrain has local dips/rises, not just a ramp
    noise = rng.uniform(-1.0, 1.0, size=(grid_size, grid_size))
    padded = np.pad(noise, 1, mode="edge")
    smoothed = np.zeros_like(noise)
    for i in range(grid_size):
        for j in range(grid_size):
            smoothed[i, j] = padded[i:i + 3, j:j + 3].mean()

    elevation = gradient + smoothed * 2.5  # meters, arbitrary synthetic datum

    land_use_choices = np.array(["residential", "commercial", "park"])
    land_use_probs = [0.55, 0.25, 0.20]
    imperv_ranges = {
        "residential": (0.40, 0.60),
        "commercial": (0.70, 0.90),
        "park": (0.10, 0.30),
    }

    # meters -> degrees, correcting longitude for latitude (South Kolkata ~22.5N)
    m_per_deg_lat = 111_320.0
    m_per_deg_lon = 111_320.0 * np.cos(np.radians(anchor_lat))
    grid_center = (grid_size - 1) / 2.0

    rows = []
    for x in range(grid_size):
        for y in range(grid_size):
            lu = rng.choice(land_use_choices, p=land_use_probs)
            lo, hi = imperv_ranges[lu]
            imperv = float(rng.uniform(lo, hi))
            dx_m = (x - grid_center) * cell_size_m
            dy_m = (y - grid_center) * cell_size_m
            lat = anchor_lat + dy_m / m_per_deg_lat
            lon = anchor_lon + dx_m / m_per_deg_lon
            rows.append({
                "node_id": (x, y),
                "x": x,
                "y": y,
                "lat": lat,
                "lon": lon,
                "elevation_m": float(elevation[x, y]),
                "land_use": lu,
                "imperviousness": imperv,
                "catchment_area_m2": cell_size_m ** 2,      # area contributing runoff
                "street_area_m2": cell_size_m * 10.0,        # road footprint that can pond
            })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Human-readable "area names" for zones of blocks, grounded in real nearby
# localities + compass direction (e.g. "Ballygunge North, Block B2").
# This is an illustrative hyperlocal label, not an official ward boundary.
# ---------------------------------------------------------------------------
def _bearing_label(dy_m: float, dx_m: float) -> str:
    if abs(dy_m) < 120 and abs(dx_m) < 120:
        return ""
    angle = np.degrees(np.arctan2(dx_m, dy_m)) % 360  # 0=N, 90=E, clockwise
    dirs = ["North", "Northeast", "East", "Southeast", "South", "Southwest", "West", "Northwest"]
    return dirs[int((angle + 22.5) // 45) % 8]


def assign_area_names(city_df: pd.DataFrame, grid_size: int, zone_size: int = 4) -> pd.DataFrame:
    """Add 'zone_name' and 'area_name' columns. Groups blocks into zone_size x
    zone_size clusters, names each cluster after the nearest real locality +
    compass direction, and gives each block within it a short grid reference
    (e.g. 'Ballygunge North, Block B2') so the UI never has to show raw
    coordinates."""
    city_df = city_df.copy()
    m_per_deg_lat = 111_320.0
    lat0 = float(city_df.lat.mean())
    m_per_deg_lon = 111_320.0 * np.cos(np.radians(lat0))

    zone_names = {}
    for row in city_df.itertuples():
        zone_key = (row.x // zone_size, row.y // zone_size)
        if zone_key not in zone_names:
            zx0, zy0 = zone_key
            members = city_df[(city_df.x // zone_size == zx0) & (city_df.y // zone_size == zy0)]
            zlat, zlon = members.lat.mean(), members.lon.mean()
            best_name, best_dist, best_anchor = None, float("inf"), (zlat, zlon)
            for name, nlat, nlon in NEARBY_LOCALITIES:
                d = np.hypot((zlat - nlat) * m_per_deg_lat, (zlon - nlon) * m_per_deg_lon)
                if d < best_dist:
                    best_dist, best_name, best_anchor = d, name, (nlat, nlon)
            nlat0, nlon0 = best_anchor
            dy_m = (zlat - nlat0) * m_per_deg_lat
            dx_m = (zlon - nlon0) * m_per_deg_lon
            compass = _bearing_label(dy_m, dx_m)
            zone_names[zone_key] = f"{best_name} {compass}".strip() if compass else best_name

    zone_col, area_col = [], []
    for row in city_df.itertuples():
        zone_key = (row.x // zone_size, row.y // zone_size)
        zname = zone_names[zone_key]
        local_x, local_y = row.x % zone_size, row.y % zone_size
        block_ref = f"{chr(65 + local_y)}{local_x + 1}"
        zone_col.append(zname)
        area_col.append(f"{zname}, Block {block_ref}")

    city_df["zone_name"] = zone_col
    city_df["area_name"] = area_col
    return city_df


# ---------------------------------------------------------------------------
# 2. Drainage network graph (steepest-descent flow direction, D8-style)
# ---------------------------------------------------------------------------
def build_drainage_graph(city_df: pd.DataFrame, grid_size: int, seed: int = 7,
                          cell_size_m: float = 100.0) -> nx.DiGraph:
    """Each node drains to its steepest-descent neighbour (or, if it is a local
    low point, straight to a virtual OUTFALL node with very high capacity —
    representing a trunk drain / river outfall at the edge of the model)."""
    rng = np.random.RandomState(seed)
    elev = {row.node_id: row.elevation_m for row in city_df.itertuples()}

    G = nx.DiGraph()
    for row in city_df.itertuples():
        G.add_node(row.node_id, elevation_m=row.elevation_m)
    G.add_node(OUTFALL, elevation_m=-1e9)

    neighbor_offsets = [(-1, -1), (-1, 0), (-1, 1), (0, -1),
                         (0, 1), (1, -1), (1, 0), (1, 1)]

    for row in city_df.itertuples():
        x, y = row.node_id
        best, best_drop_per_dist = None, 0.0
        for dx, dy in neighbor_offsets:
            nx_, ny_ = x + dx, y + dy
            if 0 <= nx_ < grid_size and 0 <= ny_ < grid_size:
                nb = (nx_, ny_)
                drop = elev[row.node_id] - elev[nb]
                if drop > 0:
                    dist = cell_size_m * (2 ** 0.5 if dx and dy else 1.0)
                    drop_per_dist = drop / dist
                    if drop_per_dist > best_drop_per_dist:
                        best_drop_per_dist = drop_per_dist
                        best = nb
        if best is None:
            downstream, length_m = OUTFALL, cell_size_m
        else:
            downstream = best
            dx, dy = best[0] - x, best[1] - y
            length_m = cell_size_m * (2 ** 0.5 if dx and dy else 1.0)
        G.add_edge(row.node_id, downstream, length_m=length_m)

    # Upstream contributing-node count per node (how many blocks drain through
    # this point) -> used so pipes get realistically bigger closer to outfall.
    upstream_count = {}
    for n in nx.topological_sort(G):
        upstream_count[n] = 1 + sum(upstream_count[p] for p in G.predecessors(n))

    # Capacity is sized roughly to the number of blocks draining through this
    # pipe (bigger pipes downstream), but deliberately under peak design
    # capacity (~65-100% of a representative peak per-block flow) so that
    # heavy synthetic storms produce realistic, localized surcharging instead
    # of either "never floods" or runaway, physically implausible depths.
    per_unit_capacity = rng.uniform(0.075, 0.115, size=G.number_of_edges())
    for (n, ds), per_unit in zip(G.edges(), per_unit_capacity):
        if ds == OUTFALL:
            capacity = 50.0  # effectively unconstrained trunk/river outfall
        else:
            capacity = per_unit * upstream_count[n]
        G.edges[n, ds]["capacity_m3s"] = float(capacity)

    return G


def build_street_graph(city_df: pd.DataFrame, grid_size: int, cell_size_m: float = 100.0) -> nx.Graph:
    """Undirected street network (4-connected) used for routing, separate from
    the directed drainage-flow graph."""
    G = nx.Graph()
    for row in city_df.itertuples():
        G.add_node(row.node_id)
    for row in city_df.itertuples():
        x, y = row.node_id
        for dx, dy in [(1, 0), (0, 1)]:
            nx_, ny_ = x + dx, y + dy
            if 0 <= nx_ < grid_size and 0 <= ny_ < grid_size:
                G.add_edge((x, y), (nx_, ny_), length_m=cell_size_m)
    return G


# ---------------------------------------------------------------------------
# 3. Rainfall (0-3 hour nowcast hyetograph)
# ---------------------------------------------------------------------------
def generate_rainfall(storm_type: str, peak_intensity_mm_hr: float,
                       duration_min: int = 180, timestep_min: int = 15):
    n = duration_min // timestep_min
    times = [(i + 1) * timestep_min for i in range(n)]

    if storm_type == "Constant":
        intensities = [peak_intensity_mm_hr] * n
    else:
        peak_idx = {"Front-loaded": 1, "Center-peaked": n // 2, "Back-loaded": n - 2}[storm_type]
        intensities = []
        for i in range(n):
            dist = abs(i - peak_idx)
            factor = max(0.0, 1 - dist / max(n / 2, 1))
            intensities.append(peak_intensity_mm_hr * factor)
    return times, intensities


# ---------------------------------------------------------------------------
# 4. Coupled runoff -> drainage -> surcharge simulation
# ---------------------------------------------------------------------------
def simulate_flood(city_df: pd.DataFrame, graph: nx.DiGraph, times, intensities,
                    timestep_min: int):
    """Runs the coupled simulation. Returns (node_result, edge_result):
      node_result: time_min, node_id, x, y, lat, lon, depth_mm, risk
      edge_result: time_min, u, v, inflow_m3s, capacity_m3s, utilization,
                   surcharging (bool) — i.e. which pipes are "blocked" (at or
                   over capacity) at each nowcast time step.
    """
    node_order = list(nx.topological_sort(graph))  # upstream before downstream
    node_order = sorted(node_order, key=lambda n: -graph.nodes[n]["elevation_m"])

    timestep_s = timestep_min * 60
    storage = {n: 0.0 for n in graph.nodes}
    node_records = []
    edge_records = []

    catchment = {row.node_id: (row.imperviousness, row.catchment_area_m2, row.street_area_m2)
                 for row in city_df.itertuples()}

    for t, i_mm_hr in zip(times, intensities):
        available = dict(storage)  # carry-over ponded water tries to drain again
        i_m_s = i_mm_hr / 1000.0 / 3600.0
        for node_id, (C, area, _street_area) in catchment.items():
            vol = C * i_m_s * area * timestep_s
            available[node_id] += vol

        new_storage = {n: 0.0 for n in graph.nodes}
        for n in node_order:
            avail = available[n]
            successors = list(graph.successors(n))
            if not successors:
                continue  # OUTFALL: water leaves the system
            ds = successors[0]
            capacity_m3s = graph.edges[n, ds]["capacity_m3s"]
            capacity_vol = capacity_m3s * timestep_s
            outflow = min(avail, capacity_vol)
            surcharge = avail - outflow
            available[ds] += outflow
            new_storage[n] = surcharge

            inflow_m3s = avail / timestep_s
            utilization = min(inflow_m3s / capacity_m3s, 5.0) if capacity_m3s > 0 else 0.0
            if ds != OUTFALL:
                edge_records.append({
                    "time_min": t, "u": n, "v": ds,
                    "inflow_m3s": inflow_m3s, "capacity_m3s": capacity_m3s,
                    "utilization": utilization, "surcharging": bool(surcharge > 0.01),
                })
        storage = new_storage

        for node_id, (_C, _area, street_area) in catchment.items():
            vol = storage[node_id]
            depth_mm = vol / street_area * 1000.0
            node_records.append({
                "time_min": t,
                "node_id": node_id,
                "depth_mm": depth_mm,
                "risk": classify_risk(depth_mm),
            })

    node_result = pd.DataFrame(node_records)
    node_result = node_result.merge(
        city_df[["node_id", "x", "y", "lat", "lon"] + (["area_name"] if "area_name" in city_df.columns else [])],
        on="node_id", how="left",
    )
    edge_result = pd.DataFrame(edge_records)
    return node_result, edge_result


# ---------------------------------------------------------------------------
# 5. Flood-safe routing
# ---------------------------------------------------------------------------
def find_route(street_graph: nx.Graph, depth_lookup: dict, start, end,
                flood_threshold_mm: float = 50, severe_threshold_mm: float = 150):
    """Returns (safe_path, safe_length_m, naive_path, naive_length_m, blocked)."""
    naive_path = nx.shortest_path(street_graph, start, end, weight="length_m")
    naive_length = nx.shortest_path_length(street_graph, start, end, weight="length_m")

    G2 = street_graph.copy()
    for u, v, d in G2.edges(data=True):
        depth_u = depth_lookup.get(u, 0.0)
        depth_v = depth_lookup.get(v, 0.0)
        worst = max(depth_u, depth_v)
        if worst >= severe_threshold_mm:
            penalty = 500.0
        elif worst >= flood_threshold_mm:
            penalty = 15.0
        else:
            penalty = 1.0
        d["weight"] = d["length_m"] * penalty

    try:
        safe_path = nx.shortest_path(G2, start, end, weight="weight")
        safe_length = sum(
            street_graph.edges[a, b]["length_m"]
            for a, b in zip(safe_path[:-1], safe_path[1:])
        )
        blocked = any(depth_lookup.get(n, 0.0) >= severe_threshold_mm for n in safe_path)
    except nx.NetworkXNoPath:
        safe_path, safe_length, blocked = None, None, True

    return safe_path, safe_length, naive_path, naive_length, blocked


# ---------------------------------------------------------------------------
# 6. Peak-over-episode summary (which areas peak worst, and when)
# ---------------------------------------------------------------------------
def summarize_peaks(node_result: pd.DataFrame, city_df: pd.DataFrame) -> pd.DataFrame:
    idx = node_result.groupby("node_id")["depth_mm"].idxmax()
    peaks = node_result.loc[idx, ["node_id", "time_min", "depth_mm", "risk"]].rename(
        columns={"time_min": "peak_time_min", "depth_mm": "peak_depth_mm", "risk": "peak_risk"}
    )
    area_cols = ["node_id"] + (["area_name"] if "area_name" in city_df.columns else ["x", "y"])
    peaks = peaks.merge(city_df[area_cols], on="node_id", how="left")
    return peaks.sort_values("peak_depth_mm", ascending=False)


# ---------------------------------------------------------------------------
# 7. Optional real-time rainfall (Open-Meteo — free, no API key required)
# ---------------------------------------------------------------------------
def fetch_live_rainfall(lat: float = DEFAULT_ANCHOR_LAT, lon: float = DEFAULT_ANCHOR_LON,
                         duration_min: int = 180, timestep_min: int = 15, timeout: float = 6.0):
    """Fetches a real short-range precipitation forecast from Open-Meteo for
    the given point and resamples it onto our 15-min nowcast steps. Returns
    (times, intensities_mm_hr, meta) on success, or raises on failure — callers
    should catch and fall back to the synthetic storm generator.

    This is real forecast data (not radar nowcasting / IMD data, which need a
    paid feed), so treat it as illustrative "what's actually forecast right
    now" rather than a calibrated flash-flood nowcast.
    """
    import requests  # local import: keeps this an optional dependency

    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        "&minutely_15=precipitation"
        "&forecast_minutely_15=32&timezone=auto"
    )
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()

    times_raw = data["minutely_15"]["time"]
    precip_mm_per_15min = data["minutely_15"]["precipitation"]  # mm accumulated per 15-min slot

    n_steps = duration_min // timestep_min
    intensities = []
    for i in range(n_steps):
        mm_15min = precip_mm_per_15min[i] if i < len(precip_mm_per_15min) else 0.0
        intensities.append(float(mm_15min) * 4.0)  # -> mm/hr equivalent intensity
    times = [(i + 1) * timestep_min for i in range(n_steps)]
    meta = {"source": "Open-Meteo", "fetched_for": f"{lat:.4f},{lon:.4f}",
            "start_time": times_raw[0] if times_raw else None}
    return times, intensities, meta
