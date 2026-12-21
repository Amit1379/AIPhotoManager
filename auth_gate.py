"""
auth_gate.py — Streamlit UI for the app lock.

Call `require_auth()` near the top of app.py (after st.set_page_config).
It renders a first-run setup screen or a sign-in screen as needed, and calls
st.stop() until the user is authenticated. Once authenticated it also enforces
an idle auto-lock.

Security note: nothing reachable before authentication may reset, disable or
replace the passphrase — that would turn the lock into a speed bump.
"""

import time
import streamlit as st

import security

# Auto-lock after this many seconds of inactivity (0 disables).
IDLE_LOCK_SECONDS = 15 * 60


def inject_base_css():
    """Typography shared by the lock screen and the app."""
    st.markdown("""
<style>
  /* System fonts only — the app makes no external requests. */
  html, body, .stApp, button, input, textarea, select {
      font-family: 'Segoe UI Variable Text', 'Segoe UI', -apple-system, system-ui, 'Inter', sans-serif; }
  #MainMenu, footer, header [data-testid="stToolbar"] { visibility: hidden; }
  header[data-testid="stHeader"] { background: transparent; }
  .lock-title { font-size: 1.5rem; font-weight: 650; letter-spacing: -0.02em; text-align: center; margin-top: 12vh; }
  .lock-sub { color: #8b90a0; text-align: center; font-size: .92rem; margin: .2rem 0 1.4rem; }
  .lock-icon { display:flex; justify-content:center; margin-bottom:.6rem; }
  .lock-icon div { width:52px; height:52px; border-radius:14px; background:rgba(99,102,241,.16);
                   display:flex; align-items:center; justify-content:center; font-size:1.6rem; color:#818cf8; }
</style>
""", unsafe_allow_html=True)


def _now() -> float:
    return time.time()


def _lock():
    st.session_state["authenticated"] = False
    st.session_state.pop("auth_last_active", None)


def _touch():
    st.session_state["auth_last_active"] = _now()


def lock_enabled() -> bool:
    return security.is_configured()


def lock_now():
    _lock()
    st.rerun()


def require_auth():
    """Block all app content behind the passphrase lock."""
    # "Skip" only applies while no passphrase exists. Once any session sets a
    # passphrase, every session (including ones that skipped) must sign in.
    if st.session_state.get("auth_disabled"):
        if not security.is_configured():
            return
        st.session_state["auth_disabled"] = False
        _lock()

    if st.session_state.get("authenticated"):
        last = st.session_state.get("auth_last_active", _now())
        if IDLE_LOCK_SECONDS and (_now() - last) > IDLE_LOCK_SECONDS:
            _lock()
            st.session_state["auth_idle_msg"] = True
        else:
            _touch()
            return

    _render_gate()
    st.stop()


def _render_gate():
    _, mid, _ = st.columns([1, 1.1, 1])
    with mid:
        st.markdown("<div class='lock-title'><div class='lock-icon'><div>◈</div></div>AI Photo Manager</div>",
                    unsafe_allow_html=True)
        if not security.is_configured():
            _render_setup()
        else:
            _render_login()


def _render_setup():
    st.markdown("<div class='lock-sub'>Set a passphrase so others using this computer can't open the "
                "library in this app. It locks the app only: your photo files and the library index on "
                "disk are not encrypted — use BitLocker or a separate Windows account for that.</div>",
                unsafe_allow_html=True)
    with st.container(border=True):
        with st.form("setup_form", clear_on_submit=False, border=False):
            pw1 = st.text_input("Passphrase", type="password", placeholder="At least 8 characters")
            pw2 = st.text_input("Confirm passphrase", type="password")
            hint = st.text_input("Hint (optional)", placeholder="Shown on the sign-in screen")
            submitted = st.form_submit_button("Set passphrase", type="primary", width="stretch")
        skip = st.button("Continue without a passphrase", type="tertiary", width="stretch")

    if submitted:
        if pw1 != pw2:
            st.error("Passphrases do not match.")
            return
        ok, msg = security.set_passphrase(pw1, hint)
        if ok:
            st.session_state["authenticated"] = True
            _touch()
            st.rerun()
        else:
            st.error(msg)

    if skip:
        st.session_state["auth_disabled"] = True
        st.session_state["authenticated"] = True
        st.rerun()


def _render_login():
    st.markdown("<div class='lock-sub'>Enter your passphrase to open your library.</div>",
                unsafe_allow_html=True)
    if st.session_state.pop("auth_idle_msg", False):
        st.info("Locked after 15 minutes of inactivity.")
    remaining = security.remaining_lockout()
    with st.container(border=True):
        with st.form("login_form", clear_on_submit=True, border=False):
            pw = st.text_input("Passphrase", type="password", disabled=remaining > 0,
                               label_visibility="collapsed", placeholder="Passphrase")
            submitted = st.form_submit_button("Unlock", type="primary", width="stretch",
                                              disabled=remaining > 0)
        hint = security.get_hint()
        if hint:
            st.caption(f"Hint: {hint}")
    if remaining > 0:
        st.error(f"Too many failed attempts. Try again in {remaining}s.")

    with st.expander("Forgot your passphrase?"):
        st.caption(
            "It can't be recovered — it is never stored. To reset the lock, close the app, delete "
            "the file below, then start the app again and choose a new passphrase. Your photos "
            "and library are not affected."
        )
        st.code(security.credential_path(), language=None)

    if submitted and pw:
        ok, msg = security.verify(pw)
        if ok:
            st.session_state["authenticated"] = True
            _touch()
            st.rerun()
        else:
            st.error(msg)


def render_security_settings():
    """Passphrase management for the Settings page (authenticated users only)."""
    if not security.is_configured():
        st.caption("The app lock is **off** — anyone using this computer can open your library.")
        if st.button("Set a passphrase", icon=":material/lock:"):
            st.session_state["auth_disabled"] = False
            st.session_state["authenticated"] = False
            st.rerun()
        return

    st.caption(f"The app lock is on. It locks automatically after {IDLE_LOCK_SECONDS // 60} minutes "
               "of inactivity. It protects the app only — anyone who can sign in to this Windows account "
               "can still open the photo files, the library index and its backups directly.")
    c1, c2 = st.columns(2)
    with c1.popover("Change passphrase", icon=":material/key:", width="stretch"):
        with st.form("change_pw_form", clear_on_submit=True, border=False):
            old = st.text_input("Current passphrase", type="password")
            new1 = st.text_input("New passphrase", type="password")
            new2 = st.text_input("Confirm new passphrase", type="password")
            hint = st.text_input("New hint (optional)")
            if st.form_submit_button("Update", type="primary", width="stretch"):
                if new1 != new2:
                    st.error("New passphrases do not match.")
                else:
                    ok, msg = security.change_passphrase(old, new1, hint)
                    st.success(msg) if ok else st.error(msg)
    with c2.popover("Turn off lock", icon=":material/lock_open:", width="stretch"):
        with st.form("disable_pw_form", clear_on_submit=True, border=False):
            cur = st.text_input("Current passphrase", type="password")
            if st.form_submit_button("Turn off", width="stretch"):
                ok, msg = security.disable(cur)
                if ok:
                    st.session_state["auth_disabled"] = True
                    st.rerun()
                else:
                    st.error(msg)


# Backward compatibility for older callers.
def render_sidebar_controls():
    with st.sidebar.expander("Security"):
        render_security_settings()
