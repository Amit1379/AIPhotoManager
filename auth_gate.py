"""
auth_gate.py — Streamlit UI for the app lock.

Call `require_auth()` near the top of app.py (after st.set_page_config).
It renders a first-run setup screen or a login screen as needed, and calls
st.stop() until the user is authenticated. Once authenticated it also enforces
an idle auto-lock.
"""

import time
import streamlit as st

import security

# Auto-lock after this many seconds of inactivity (0 disables).
IDLE_LOCK_SECONDS = 15 * 60


def _now() -> float:
    return time.time()


def _lock():
    st.session_state["authenticated"] = False
    st.session_state.pop("auth_last_active", None)


def _touch():
    st.session_state["auth_last_active"] = _now()


def require_auth():
    """Block all app content behind the passphrase lock."""
    # "Skip" only applies while no passphrase exists. Once any session sets a
    # passphrase, every session (including ones that skipped) must sign in.
    if st.session_state.get("auth_disabled"):
        if not security.is_configured():
            return
        st.session_state["auth_disabled"] = False
        _lock()

    # Idle auto-lock check
    if st.session_state.get("authenticated"):
        last = st.session_state.get("auth_last_active", _now())
        if IDLE_LOCK_SECONDS and (_now() - last) > IDLE_LOCK_SECONDS:
            _lock()
            st.warning("🔒 Locked due to inactivity. Please sign in again.")
        else:
            _touch()
            return

    # ── Not authenticated → render gate ──
    _render_gate()
    st.stop()


def _render_gate():
    # Centre the lock card
    _, mid, _ = st.columns([1, 1.4, 1])
    with mid:
        st.markdown("<div style='height:6vh'></div>", unsafe_allow_html=True)
        st.markdown("## 🔒 AI Photo Manager")

        if not security.is_configured():
            _render_setup()
        else:
            _render_login()


def _render_setup():
    st.info(
        "Welcome! Secure your library with a passphrase. "
        "This protects your photos from anyone else using this computer."
    )
    with st.form("setup_form", clear_on_submit=False):
        pw1 = st.text_input("Create a passphrase", type="password",
                            placeholder="At least 8 chars, mixed types")
        pw2 = st.text_input("Confirm passphrase", type="password")
        hint = st.text_input("Optional hint (shown on the lock screen)",
                            placeholder="e.g. 'my usual + birth year'")
        col_a, col_b = st.columns([1, 1])
        submitted = col_a.form_submit_button("🔐 Set passphrase", width="stretch")
        skip = col_b.form_submit_button("Skip (not recommended)", width="stretch")

    if submitted:
        if pw1 != pw2:
            st.error("Passphrases do not match.")
            return
        ok, msg = security.set_passphrase(pw1, hint)
        if ok:
            st.session_state["authenticated"] = True
            _touch()
            st.success("Passphrase set. Unlocking…")
            st.rerun()
        else:
            st.error(msg)

    if skip:
        st.session_state["auth_disabled"] = True
        st.session_state["authenticated"] = True
        st.warning("Running without a lock. You can enable it later in the sidebar.")
        st.rerun()


def _render_login():
    remaining = security.remaining_lockout()
    if remaining > 0:
        st.error(f"🚫 Too many failed attempts. Try again in {remaining}s.")

    with st.form("login_form", clear_on_submit=True):
        pw = st.text_input("Enter passphrase", type="password",
                          disabled=remaining > 0)
        submitted = st.form_submit_button("🔓 Unlock", width="stretch",
                                        disabled=remaining > 0)

    hint = security.get_hint()
    if hint:
        st.caption(f"💡 Hint: {hint}")

    with st.expander("Forgot passphrase?"):
        st.caption(
            "The passphrase cannot be recovered — it is never stored. "
            "To reset the lock, close the app and delete this file, then "
            "restart and set a new passphrase. Your photos and library index "
            "are not affected."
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


def render_sidebar_controls():
    """Lock button + passphrase management. Call inside the sidebar."""
    if not security.is_configured():
        with st.sidebar.expander("🔒 Security"):
            st.caption("App lock is currently **off**. Anyone who can reach this "
                       "computer can browse your library.")
            if st.button("Set a passphrase", width="stretch"):
                st.session_state["auth_disabled"] = False
                st.session_state["authenticated"] = False
                st.rerun()
        return

    with st.sidebar.expander("🔒 Security"):
        if st.button("🔒 Lock now", width="stretch"):
            _lock()
            st.rerun()

        st.divider()
        st.caption("Change passphrase")
        with st.form("change_pw_form", clear_on_submit=True):
            old = st.text_input("Current", type="password")
            new1 = st.text_input("New", type="password")
            new2 = st.text_input("Confirm new", type="password")
            hint = st.text_input("New hint (optional)")
            if st.form_submit_button("Update passphrase"):
                if new1 != new2:
                    st.error("New passphrases do not match.")
                else:
                    ok, msg = security.change_passphrase(old, new1, hint)
                    st.success(msg) if ok else st.error(msg)

        st.divider()
        st.caption("Turn the lock off")
        with st.form("disable_pw_form", clear_on_submit=True):
            cur = st.text_input("Current passphrase", type="password")
            if st.form_submit_button("Disable app lock"):
                ok, msg = security.disable(cur)
                if ok:
                    st.session_state["auth_disabled"] = True
                    st.rerun()
                else:
                    st.error(msg)
