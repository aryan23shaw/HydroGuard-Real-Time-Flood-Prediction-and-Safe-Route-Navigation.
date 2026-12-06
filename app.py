"""
Urban Flood Nowcasting — SIH26085 prototype (entrypoint)

Run with:  streamlit run app.py

This file only sets page config and wires up navigation between the two
pages. The actual dashboard content lives in home_page.py and
drainage_monitor.py — both must sit in this same folder, right next to
app.py (no subfolder needed).
"""

import os

import streamlit as st

st.set_page_config(page_title="Urban Flood Nowcasting — SIH26085", layout="wide", page_icon="🌧️")

HERE = os.path.dirname(os.path.abspath(__file__))
pages = [st.Page("home_page.py", title="Home", icon="🌧️", default=True)]

drainage_path = os.path.join(HERE, "drainage_monitor.py")
if os.path.exists(drainage_path):
    pages.append(st.Page("drainage_monitor.py", title="Drainage Monitor", icon="🛠️"))
else:
    st.sidebar.error(
        "drainage_monitor.py wasn't found next to app.py, so the Drainage Monitor page is "
        "disabled. Save it into this same folder:\n\n" + HERE
    )

pg = st.navigation(pages)
pg.run()
