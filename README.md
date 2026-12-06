# Urban Flood Nowcasting — SIH26085 prototype

Hyperlocal 0–3 hour urban flood nowcasting via rainfall/drainage coupling:

```
rainfall → surface runoff → drainage-network capacity → surcharge/backflow → street flooding
```

## Run it

```bash
pip install -r requirements.txt
streamlit run app.py
```

Opens at `[🚀 Launch HydroGuard](https://hydroguard-real-time-flood-prediction-and-safe-route-navigatio.streamlit.app/)`. Log in with a demo account (shown on the login screen:
`admin` / `flood2026` or `responder` / `kolkata123`) — this is a prototype login gate, **not**
production-grade auth (see `auth.py`).

## Pages

- **Home (`app.py`)** — the main nowcasting dashboard:
  - **🗺️ Live Map & Alerts** — risk map on real OpenStreetMap tiles, an animated 0–3h playback
    button, an active-alerts panel, and a one-click CSV export of the current snapshot.
  - **📈 Trends** — city-wide ponded-volume and flood-segment-count evolution, plus a table of
    which areas peak worst and when.
  - **🚑 Safe Routing** — pick a start/end area (real area names, not coordinates) and get
    **multiple ranked route alternatives that follow real streets** (via the free OSRM demo
    routing service), each with real distance/time and a flood-exposure score. When a route is
    shown, the ordinary risk dots are hidden so the route itself is easy to read — only severely
    flooded points and the route(s) remain, with a warning badge if a route crosses one.
- **🛠️ Drainage Monitor (`pages/1_Drainage_Monitor.py`)** — linked from the Home sidebar. Shows
  the underlying pipe network colored by capacity utilization, a live count of pipes currently
  "blocked" (surcharging), and a table of exactly where that backs up onto the street.

## What's real vs. synthetic

| Real | Synthetic |
|---|---|
| Anchor location: Gariahat, South Kolkata | Terrain / elevation |
| Area names grounded in real nearby localities (Ballygunge, Kalighat, Deshapriya Park, Dhakuria) + compass direction | Drainage network layout & pipe capacities |
| OpenStreetMap tiles | Rainfall (unless "🔴 Use live rainfall" is enabled, which pulls a real Open-Meteo forecast) |
| Route street geometry, distance & time (OSRM demo server) | Flood depths (illustrative, not calibrated) |

Two features gracefully fall back if the internet/service is unavailable: live rainfall falls
back to the synthetic storm controls, and real-street routing falls back to a straight
grid-line route — both tell you in the UI when this happens.

## What's inside

- **`flood_model.py`** — the model, no UI dependency: city/terrain generation, area naming,
  drainage-graph construction (D8-style flow + capacity sizing), rainfall (synthetic + live
  Open-Meteo), the coupled node+edge simulation, flood-safe grid routing, and peak-time summary.
- **`realtime_routing.py`** — real-street routing via the public OSRM demo server, flood-exposure
  scoring of a route against the simulated hazard layer, and the synthetic-route fallback.
- **`auth.py`** — the login gate (prototype-only, hardcoded demo users).
- **`app.py`** — thin entrypoint: sets page config once and wires up navigation via
  `st.navigation`/`st.Page` (the explicit API — required by newer Streamlit versions, which
  don't reliably auto-surface the older `pages/`-folder convention in the sidebar).
- **`home_page.py`** — the Home page content (see above), registered as a page by `app.py`.
- **`drainage_monitor.py`** — Drainage Monitor page content (see above), also registered by
  `app.py`. It sits flat next to `app.py` (no subfolder) to keep the file layout foolproof.

## What I'd extend first

1. **Real terrain & drainage data.** Swap `generate_city`'s synthetic DEM and
   `build_drainage_graph`'s D8 heuristic for a real DEM (rasterio) and the municipal
   stormwater GIS layer (GeoPandas) — every block already carries a real lat/lon.
2. **Real production auth.** Replace `auth.py` with a real identity provider (Supabase Auth,
   Firebase Auth, Auth0, or your own backend with hashed/salted passwords) before any real use.
3. **Calibration.** Depths are illustrative. Validate against documented waterlogging events and
   show confidence bands instead of a single number.
4. **Real reverse-geocoded addresses.** Area names are currently "nearest real locality +
   direction". For literal street addresses, add an opt-in Nominatim (OpenStreetMap) reverse
   geocode per zone, cached, respecting its 1 req/sec usage policy.
5. **Own routing/OSM infrastructure.** The OSRM demo server is free but shared and not for
   production traffic — for real deployment, self-host OSRM (or use OSMnx with your own
   municipal street/drainage-node graph) and a paid rainfall-radar/IMD nowcast feed instead of
   Open-Meteo's forecast.
6. **Sub-15-min resolution & smarter storage.** The reservoir-style "surcharge carries over,
   tries to drain next step" logic is a simplification — EPA SWMM would give proper unsteady
   flow routing if/when hydraulic fidelity matters more than nowcasting speed.
7. **Persistence & replay.** Cache/store each nowcast run so you can replay "what did the model
   say 2 hours before the street flooded" — useful for both demos and the validation step above.
