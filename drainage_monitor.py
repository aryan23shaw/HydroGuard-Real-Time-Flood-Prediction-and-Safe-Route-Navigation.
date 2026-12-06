"""
Drainage Network Monitor — SIH26085 prototype (page 2)

Shows the underlying drainage network (pipes between blocks) and highlights
which pipes are over capacity ("blocked"/surcharging) at the selected
nowcast time, plus the resulting street-level flood depth at each blocked
point. Uses the same scenario currently configured on the Home page.
"""

import numpy as np
import plotly.graph_objects as go
import streamlit as st

import flood_model as fm
from auth import require_login, logout_button

if hasattr(go, "Scattermap"):
    MapScatter = go.Scattermap
    MAP_LAYOUT_KEY = "map"
else:
    MapScatter = go.Scattermapbox
    MAP_LAYOUT_KEY = "mapbox"

require_login()
logout_button()

st.title("🛠️ Drainage Network Monitor")
st.caption(
    "Which pipes are currently over capacity (surcharging / \"blocked\") and the street flooding "
    "that results downstream of them. **SIH26085 prototype — synthetic drainage network.**"
)

scenario = st.session_state.get("scenario")
if not scenario:
    st.warning("No scenario loaded yet. Click **Home** in the sidebar navigation above to "
               "configure a scenario first, then come back here.")
    st.stop()

city = scenario["city"]
edge_result = scenario["edge_result"]
node_result = scenario["node_result"]
times = scenario["times"]
grid_size = scenario["grid_size"]

node_latlon = {row.node_id: (row.lat, row.lon) for row in city.itertuples()}
area_name_lookup = {row.node_id: row.area_name for row in city.itertuples()}

time_min = st.select_slider("Nowcast time (minutes from now)", options=times, value=times[len(times) // 2])

edges_now = edge_result[edge_result.time_min == time_min].copy()
edges_now = edges_now[edges_now.v != fm.OUTFALL]  # outfall trunk connections assumed unconstrained
depth_now = dict(zip(node_result[node_result.time_min == time_min].node_id,
                      node_result[node_result.time_min == time_min].depth_mm))

n_pipes = len(edges_now)
n_blocked = int(edges_now.surcharging.sum())

c1, c2, c3 = st.columns(3)
c1.metric("Pipes monitored", n_pipes)
c2.metric("Pipes at/over capacity", n_blocked, f"{n_blocked / n_pipes * 100:.0f}% of network" if n_pipes else "")
c3.metric("Nowcast time", f"{time_min} / {times[-1]} min")

if n_blocked > 0:
    st.error(f"⚠️ {n_blocked} pipe(s) are at or over capacity right now — surcharging back onto the street.")

map_col, list_col = st.columns([2, 1])

with map_col:
    st.subheader("Drainage network status")
    fig = go.Figure()

    def edge_color(row):
        if row.surcharging:
            return "#C62828"
        if row.utilization >= 0.7:
            return "#F9A825"
        return "#2E7D32"

    # draw each edge individually so it can carry its own color/hover text
    for row in edges_now.itertuples():
        if row.u not in node_latlon or row.v not in node_latlon:
            continue
        lat1, lon1 = node_latlon[row.u]
        lat2, lon2 = node_latlon[row.v]
        status = "🔴 Surcharging (blocked)" if row.surcharging else ("🟠 Near capacity" if row.utilization >= 0.7 else "🟢 Flowing normally")
        fig.add_trace(MapScatter(
            lat=[lat1, lat2], lon=[lon1, lon2], mode="lines",
            line=dict(color=edge_color(row), width=3 if row.surcharging else 2),
            hoverinfo="text",
            text=f"{area_name_lookup.get(row.u, row.u)} → {area_name_lookup.get(row.v, row.v)}<br>"
                 f"{status}<br>utilization: {row.utilization * 100:.0f}%",
            showlegend=False,
        ))

    # legend proxies
    for label, color in [("Flowing normally", "#2E7D32"), ("Near capacity", "#F9A825"), ("Surcharging / blocked", "#C62828")]:
        fig.add_trace(MapScatter(lat=[None], lon=[None], mode="lines", line=dict(color=color, width=3), name=label))

    zoom = float(np.clip(15 - np.log2(grid_size / 12), 11, 16))
    fig.update_layout(
        height=560,
        **{MAP_LAYOUT_KEY: dict(style="open-street-map",
                                 center=dict(lat=fm.DEFAULT_ANCHOR_LAT, lon=fm.DEFAULT_ANCHOR_LON), zoom=zoom)},
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
        margin=dict(l=0, r=0, t=30, b=0),
    )
    st.plotly_chart(fig, use_container_width=True)

with list_col:
    st.subheader("Blocked pipes right now")
    blocked = edges_now[edges_now.surcharging].copy()
    if blocked.empty:
        st.success("No pipes are currently surcharging.")
    else:
        blocked["From"] = blocked.u.map(area_name_lookup)
        blocked["To"] = blocked.v.map(lambda n: area_name_lookup.get(n, "OUTFALL"))
        blocked["Flood depth here (mm)"] = blocked.u.map(depth_now).round(0)
        blocked["Utilization"] = (blocked.utilization * 100).round(0).astype(int).astype(str) + "%"
        blocked = blocked.sort_values("Flood depth here (mm)", ascending=False)
        st.dataframe(
            blocked[["From", "To", "Utilization", "Flood depth here (mm)"]],
            hide_index=True, use_container_width=True, height=480,
        )

st.caption(
    "A pipe is flagged \"surcharging\" when the water arriving at it this timestep exceeds its "
    "modeled capacity — the excess backs up and appears as street flooding at the upstream block. "
    "Capacities and the network layout are synthetic (see the Home page for details)."
)
