"""
Urban Flood Nowcasting — SIH26085 prototype (Home page content)

This file is registered as a page by app.py via st.navigation — run the app
with `streamlit run app.py`, not this file directly.

Pipeline: rainfall -> surface runoff -> drainage-network capacity ->
surcharge/backflow -> street flood depth -> flood-aware routing.

All terrain, drainage-network and (unless "live rainfall" is enabled)
rainfall inputs are SYNTHETIC, clearly labelled as such. The city grid is
georeferenced onto a real place (Gariahat, South Kolkata) and area names are
grounded in real nearby localities, but this is still a prototype, not a
calibrated hydraulic model.
"""

import time

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import flood_model as fm
import realtime_routing as rr
from auth import require_login, logout_button

# Plotly 6.x renamed the Mapbox-GL traces to MapLibre-based ones
# (Scattermapbox -> Scattermap, layout key "mapbox" -> "map"). Detect which
# this install has so the app works on both old and new plotly versions.
if hasattr(go, "Scattermap"):
    MapScatter = go.Scattermap
    MAP_LAYOUT_KEY = "map"
else:
    MapScatter = go.Scattermapbox
    MAP_LAYOUT_KEY = "mapbox"

require_login()
logout_button()

WARN_RISKS = ["Flood risk", "Severe flood"]


# ---------------------------------------------------------------------------
# Cached model builders
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def load_city(grid_size: int, seed: int, zone_size: int):
    city = fm.generate_city(grid_size=grid_size, seed=seed)
    city = fm.assign_area_names(city, grid_size=grid_size, zone_size=zone_size)
    return city


@st.cache_data(show_spinner=False)
def load_graphs(grid_size: int, drainage_seed: int, terrain_seed: int, zone_size: int):
    city = load_city(grid_size, terrain_seed, zone_size)
    drainage = fm.build_drainage_graph(city, grid_size=grid_size, seed=drainage_seed)
    street = fm.build_street_graph(city, grid_size=grid_size)
    return drainage, street


@st.cache_data(show_spinner=False)
def run_simulation(grid_size: int, terrain_seed: int, drainage_seed: int, zone_size: int,
                    times_tuple: tuple, intens_tuple: tuple):
    city = load_city(grid_size, terrain_seed, zone_size)
    drainage, street = load_graphs(grid_size, drainage_seed, terrain_seed, zone_size)
    node_result, edge_result = fm.simulate_flood(city, drainage, list(times_tuple), list(intens_tuple),
                                                  timestep_min=15)
    return city, drainage, street, node_result, edge_result


@st.cache_data(show_spinner=False, ttl=300)
def cached_live_rainfall(lat: float, lon: float):
    return fm.fetch_live_rainfall(lat, lon)


# ---------------------------------------------------------------------------
# Sidebar controls
# ---------------------------------------------------------------------------
st.sidebar.header("Synthetic city + storm")
grid_size = st.sidebar.slider("City grid size (blocks per side)", 8, 18, 12)
zone_size = st.sidebar.slider("Blocks per named area", 2, 6, 4,
                               help="Controls how finely blocks are grouped into named areas.")
terrain_seed = st.sidebar.number_input("Terrain seed", value=42, step=1)
drainage_seed = st.sidebar.number_input("Drainage network seed", value=7, step=1)

st.sidebar.header("Rainfall scenario")
use_live_rainfall = st.sidebar.checkbox(
    "🔴 Use live rainfall forecast (Open-Meteo)",
    help="Fetches a real short-range precipitation forecast for this location instead of "
         "the synthetic storm below. Real forecast data, not radar/IMD nowcasting.",
)
storm_type = st.sidebar.selectbox(
    "Storm profile", ["Center-peaked", "Front-loaded", "Back-loaded", "Constant"],
    disabled=use_live_rainfall,
    help="Shape of rainfall intensity over the 0-3h nowcast window. Ignored while live rainfall is on.",
)
peak_intensity = st.sidebar.slider("Peak rainfall intensity (mm/hr)", 10, 150, 80, step=5,
                                    disabled=use_live_rainfall)

st.sidebar.divider()
st.sidebar.caption(
    "⚠️ Terrain, drainage network, and (unless live rainfall is on) rainfall are synthetic "
    "prototype inputs. Area names are grounded in real South Kolkata localities but are "
    "illustrative groupings, not official ward boundaries."
)

live_meta = None
if use_live_rainfall:
    try:
        times, intens, live_meta = cached_live_rainfall(fm.DEFAULT_ANCHOR_LAT, fm.DEFAULT_ANCHOR_LON)
        st.sidebar.success(f"Live rainfall loaded from {live_meta['source']}")
    except Exception as exc:
        st.sidebar.warning(f"Live rainfall unavailable right now ({exc}); using synthetic storm instead.")
        times, intens = fm.generate_rainfall(storm_type, peak_intensity)
else:
    times, intens = fm.generate_rainfall(storm_type, peak_intensity)

city, drainage, street, node_result, edge_result = run_simulation(
    grid_size, terrain_seed, drainage_seed, zone_size, tuple(times), tuple(intens)
)
node_latlon = {row.node_id: (row.lat, row.lon) for row in city.itertuples()}
area_name_lookup = {row.node_id: row.area_name for row in city.itertuples()}
street_area = dict(zip(city.node_id, city.street_area_m2))

# stash for the Drainage Monitor page
st.session_state["scenario"] = dict(
    grid_size=grid_size, terrain_seed=terrain_seed, drainage_seed=drainage_seed, zone_size=zone_size,
    times=times, city=city, edge_result=edge_result, node_result=node_result,
)

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
st.title("🌧️ Hyperlocal 0–3 Hour Urban Flood Nowcasting")
st.caption(
    "Rainfall → surface runoff → drainage-network capacity → surcharge/backflow → "
    "street-level flood depth and risk-aware routing. **SIH26085 prototype.**"
)

# ---------------------------------------------------------------------------
# Time selector
# ---------------------------------------------------------------------------
time_min = st.select_slider("Nowcast time (minutes from now)", options=times, value=times[len(times) // 2])
snapshot = node_result[node_result.time_min == time_min].copy()
depth_lookup = dict(zip(snapshot.node_id, snapshot.depth_mm))

idx = times.index(time_min)
rainfall_caption = f"Rainfall intensity at t={time_min} min: **{intens[idx]:.1f} mm/hr**"
rainfall_caption += f" (live forecast)" if use_live_rainfall and live_meta else f" ({storm_type} storm, peak {peak_intensity} mm/hr)"
st.write(rainfall_caption)

# ---------------------------------------------------------------------------
# Severe-flood warning banner
# ---------------------------------------------------------------------------
severe_now = snapshot[snapshot.risk == "Severe flood"]
if not severe_now.empty:
    areas = ", ".join(sorted(severe_now.area_name.unique())[:6])
    more = f" and {severe_now.area_name.nunique() - 6} more" if severe_now.area_name.nunique() > 6 else ""
    st.error(f"⚠️ **SEVERE FLOOD WARNING** — {severe_now.area_name.nunique()} area(s) currently severely "
             f"flooded: {areas}{more}. Avoid travel through these areas.")

# ---------------------------------------------------------------------------
# Headline metrics
# ---------------------------------------------------------------------------
total_volume_m3 = sum(depth_lookup.get(n, 0) / 1000 * a for n, a in street_area.items())
n_flooded = int(snapshot.risk.isin(WARN_RISKS).sum())
worst = snapshot.loc[snapshot.depth_mm.idxmax()] if not snapshot.empty else None

c1, c2, c3, c4 = st.columns(4)
c1.metric("Street segments at flood risk", f"{n_flooded} / {len(snapshot)}")
c2.metric("City-wide ponded volume", f"{total_volume_m3:,.0f} m³")
c3.metric("Worst-hit area", worst.area_name if worst is not None else "—",
          f"{worst.depth_mm:,.0f} mm" if worst is not None else "")
c4.metric("Forecast horizon shown", f"{time_min} / {times[-1]} min")

# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------
tab_map, tab_trends, tab_route = st.tabs(["🗺️ Live Map & Alerts", "📈 Trends", "🚑 Safe Routing"])


def build_risk_map(snapshot_df, route_geometries=None, dim_dots=False):
    """Builds the risk map figure. If route_geometries is given, draws those
    routes; dim_dots hides ordinary risk dots so a suggested route stands out."""
    fig = go.Figure()

    if not dim_dots:
        edge_lat, edge_lon = [], []
        for u, v in street.edges():
            edge_lat += [node_latlon[u][0], node_latlon[v][0], None]
            edge_lon += [node_latlon[u][1], node_latlon[v][1], None]
        fig.add_trace(MapScatter(lat=edge_lat, lon=edge_lon, mode="lines",
                                  line=dict(color="rgba(80,80,80,0.5)", width=1.5),
                                  hoverinfo="skip", showlegend=False))
        for risk_label, color in fm.RISK_COLORS.items():
            sub = snapshot_df[snapshot_df.risk == risk_label]
            if sub.empty:
                continue
            fig.add_trace(MapScatter(
                lat=sub.lat, lon=sub.lon, mode="markers", name=risk_label,
                marker=dict(size=11, color=color),
                text=[f"{r.area_name}<br>{r.depth_mm:,.0f} mm" for r in sub.itertuples()],
                hovertemplate="%{text}<extra>%{fullData.name}</extra>",
            ))
    else:
        # only show severely flooded points for context near the route
        sub = snapshot_df[snapshot_df.risk == "Severe flood"]
        if not sub.empty:
            fig.add_trace(MapScatter(
                lat=sub.lat, lon=sub.lon, mode="markers", name="Severe flood",
                marker=dict(size=9, color=fm.RISK_COLORS["Severe flood"]),
                text=[f"{r.area_name}<br>{r.depth_mm:,.0f} mm" for r in sub.itertuples()],
                hovertemplate="%{text}<extra>Severe flood</extra>",
            ))

    route_colors = ["#1565C0", "#00897B", "#8E24AA"]
    if route_geometries:
        for i, (label, geometry) in enumerate(route_geometries):
            lats = [p[0] for p in geometry]
            lons = [p[1] for p in geometry]
            fig.add_trace(MapScatter(
                lat=lats, lon=lons, mode="lines", name=label,
                line=dict(color=route_colors[i % len(route_colors)], width=5),
            ))
            fig.add_trace(MapScatter(
                lat=[lats[0], lats[-1]], lon=[lons[0], lons[-1]], mode="markers",
                marker=dict(size=13, color=route_colors[i % len(route_colors)]),
                showlegend=False,
            ))

    zoom = float(np.clip(15 - np.log2(grid_size / 12), 11, 16))
    fig.update_layout(
        height=560,
        **{MAP_LAYOUT_KEY: dict(style="open-street-map",
                                 center=dict(lat=fm.DEFAULT_ANCHOR_LAT, lon=fm.DEFAULT_ANCHOR_LON), zoom=zoom)},
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
        margin=dict(l=0, r=0, t=30, b=0),
    )
    return fig


# --- Tab 1: Live Map & Alerts ---
with tab_map:
    map_col, alert_col = st.columns([2.2, 1])

    with map_col:
        st.subheader("Street-level flood risk map — South Kolkata (Gariahat)")
        play_col, _ = st.columns([1, 3])
        animate = play_col.button("▶ Animate 0–3h nowcast")
        map_placeholder = st.empty()

        if animate:
            for t in times:
                frame_snapshot = node_result[node_result.time_min == t]
                fig = build_risk_map(frame_snapshot)
                fig.update_layout(title=f"t = {t} min")
                map_placeholder.plotly_chart(fig, use_container_width=True, key=f"anim_{t}")
                time.sleep(0.5)
        else:
            fig = build_risk_map(snapshot)
            map_placeholder.plotly_chart(fig, use_container_width=True, key="static_map")

    with alert_col:
        st.subheader("🚨 Active alerts")
        alerts = snapshot[snapshot.risk.isin(WARN_RISKS)].sort_values("depth_mm", ascending=False)
        if alerts.empty:
            st.success("No areas currently at flood risk.")
        else:
            st.dataframe(
                alerts[["area_name", "depth_mm", "risk"]].rename(columns={"depth_mm": "depth (mm)"}),
                hide_index=True, use_container_width=True, height=380,
            )
            csv = snapshot[["area_name", "lat", "lon", "depth_mm", "risk"]].sort_values(
                "depth_mm", ascending=False).to_csv(index=False)
            st.download_button("⬇️ Download this snapshot (CSV)", data=csv,
                                file_name=f"flood_snapshot_t{time_min}min.csv", mime="text/csv",
                                use_container_width=True)

# --- Tab 2: Trends ---
with tab_trends:
    st.subheader("City-wide flood evolution across the 0–3 hour nowcast")
    vol_by_time = (
        node_result.assign(street_area=node_result.node_id.map(street_area))
        .assign(volume_m3=lambda d: d.depth_mm / 1000 * d.street_area)
        .groupby("time_min")["volume_m3"].sum()
    )
    flooded_mask = node_result.risk.isin(WARN_RISKS)
    flooded_by_time = node_result[flooded_mask].groupby("time_min").size().reindex(times, fill_value=0)

    evo_col1, evo_col2 = st.columns(2)
    with evo_col1:
        fig_vol = go.Figure(go.Scatter(x=vol_by_time.index, y=vol_by_time.values, mode="lines+markers",
                                        line=dict(color="#1565C0")))
        fig_vol.add_vline(x=time_min, line_dash="dash", line_color="gray")
        fig_vol.update_layout(height=280, title="City-wide ponded volume (m³)",
                               xaxis_title="minutes", margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig_vol, use_container_width=True)
    with evo_col2:
        fig_cnt = go.Figure(go.Bar(x=flooded_by_time.index, y=flooded_by_time.values, marker_color="#EF6C00"))
        fig_cnt.add_vline(x=time_min, line_dash="dash", line_color="gray")
        fig_cnt.update_layout(height=280, title="Street segments at flood risk / severe",
                               xaxis_title="minutes", margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig_cnt, use_container_width=True)

    st.subheader("Which areas peak worst, and when")
    peaks = fm.summarize_peaks(node_result, city)
    st.dataframe(
        peaks[["area_name", "peak_time_min", "peak_depth_mm", "peak_risk"]].head(15).rename(
            columns={"peak_time_min": "peak time (min)", "peak_depth_mm": "peak depth (mm)"}),
        hide_index=True, use_container_width=True,
    )

# --- Tab 3: Safe Routing ---
with tab_route:
    st.subheader("🚑 Flood-safe route suggestion — real streets")
    node_options = sorted(area_name_lookup.values())
    label_to_id = {v: k for k, v in area_name_lookup.items()}

    r1, r2, r3 = st.columns([1, 1, 1])
    start_str = r1.selectbox("Start area", node_options, index=0)
    end_str = r2.selectbox("End area", node_options, index=len(node_options) - 1)
    find_clicked = r3.button("Find safest routes now", use_container_width=True)
    clear_clicked = st.button("✖ Clear route / show full risk map")

    if clear_clicked:
        st.session_state["routes"] = None
        st.session_state["route_active"] = False

    if find_clicked:
        start = label_to_id[start_str]
        end = label_to_id[end_str]
        start_latlon, end_latlon = node_latlon[start], node_latlon[end]

        with st.spinner("Looking up real street routes..."):
            try:
                raw_routes = rr.get_street_routes(start_latlon, end_latlon, n_alternatives=3)
                for rte in raw_routes:
                    rte["exposure"] = rr.score_route_flood_exposure(rte["geometry"], depth_lookup, node_latlon)
                    rte["label"] = "Real-street route"
                source_note = "Real street geometry (OSRM)."
            except Exception as exc:
                raw_routes = rr.synthetic_fallback_route(street, depth_lookup, node_latlon, start, end)
                source_note = f"Real-street routing unavailable ({exc}) — showing synthetic grid route instead."

        if not raw_routes:
            st.error("No route could be found between these two areas.")
        else:
            raw_routes.sort(key=lambda r: (r["exposure"]["n_severe_points"], r["exposure"]["max_depth_mm"],
                                            r["duration_s"]))
            st.session_state["routes"] = raw_routes
            st.session_state["route_active"] = True
            st.session_state["route_source_note"] = source_note
        st.rerun()

    routes = st.session_state.get("routes")
    if st.session_state.get("route_active") and routes:
        st.caption(st.session_state.get("route_source_note", ""))
        route_geoms = []
        for i, rte in enumerate(routes):
            tag = "🟢 Safest" if i == 0 else f"Route {i + 1}"
            dist_km = rte["distance_m"] / 1000
            dur_min = rte["duration_s"] / 60
            exp = rte["exposure"]
            with st.container(border=True):
                cols = st.columns([1, 1, 1, 2])
                cols[0].metric(tag, f"{dist_km:.2f} km")
                cols[1].metric("Approx. time", f"{dur_min:.0f} min")
                cols[2].metric("Max depth on route", f"{exp['max_depth_mm']:.0f} mm")
                if exp["blocked"]:
                    cols[3].error(f"⚠️ Passes through {exp['n_severe_points']} severely flooded point(s) — not recommended.")
                elif exp["n_flooded_points"] > 0:
                    cols[3].warning(f"Passes near {exp['n_flooded_points']} flood-risk point(s).")
                else:
                    cols[3].success("Avoids all known flood-risk points.")
            route_geoms.append((f"{tag} · {dist_km:.1f} km, {dur_min:.0f} min", rte["geometry"]))

        fig = build_risk_map(snapshot, route_geometries=route_geoms, dim_dots=True)
        st.plotly_chart(fig, use_container_width=True, key="route_map")
    else:
        st.info("Pick a start and end area, then click **Find safest routes now**.")

st.caption(
    "Prototype note: synthetic terrain/drainage/rainfall (unless live rainfall is enabled) are "
    "used where real datasets are unavailable — production deployment would connect documented "
    "rainfall/radar, terrain (DEM) and municipal drainage-network data. Real-street routing uses "
    "the public OSRM demo server (free-flow times, not live traffic). Login is a prototype gate, "
    "not production-grade auth. Depths shown are illustrative, not survey-grade predictions."
)
