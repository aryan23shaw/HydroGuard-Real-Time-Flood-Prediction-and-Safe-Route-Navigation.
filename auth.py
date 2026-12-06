"""
auth.py — minimal prototype login gate.

NOTE: intentionally simple (hardcoded demo credentials, no hashing, no
persistence) so the prototype has a *working* login screen end-to-end. Swap
in a real identity provider (Supabase Auth, Firebase Auth, Auth0, or your own
backend with hashed/salted passwords) before any real deployment — this is
not secure enough for production use.
"""
import streamlit as st

DEMO_USERS = {
    "admin": "flood2026",
    "responder": "kolkata123",
}


def require_login():
    """Call at the very top of every page. Blocks (st.stop()) until logged in."""
    if st.session_state.get("logged_in"):
        return

    st.title("🌧️ Urban Flood Nowcasting")
    st.caption("SIH26085 prototype — Hyperlocal 0–3 Hour Urban Flood Nowcasting")
    st.subheader("Sign in")

    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Log in", use_container_width=True)

    if submitted:
        if DEMO_USERS.get(username) == password:
            st.session_state["logged_in"] = True
            st.session_state["username"] = username
            st.rerun()
        else:
            st.error("Incorrect username or password.")

    st.info(
        "**Demo credentials** — `admin` / `flood2026`  or  `responder` / `kolkata123`\n\n"
        "This is a prototype login screen (not production-secure). Swap in a real "
        "auth provider before any real deployment."
    )
    st.stop()


def logout_button():
    with st.sidebar:
        if st.session_state.get("username"):
            st.caption(f"Signed in as **{st.session_state['username']}**")
        if st.button("Log out", use_container_width=True):
            st.session_state.clear()
            st.rerun()
