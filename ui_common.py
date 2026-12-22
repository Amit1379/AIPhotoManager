"""Shared UI helpers, cached engines and lookups for the Streamlit pages."""
import os
import json
from datetime import datetime

import streamlit as st
from sqlalchemy import extract, func, distinct

import scanner
import catalog_backup
import undo
import faces
from app_logger import get_logger
from config import DATA_DIR
from database import (
    SessionLocal, Media, FaceLink, AuditLog, Album,
)
from semantic import SemanticEngine

log = get_logger(__name__)
_CACHE_DIR = os.path.join(DATA_DIR, ".cache")

# ── Engines (cached per process) ──────────────────────────────────────
@st.cache_resource
def get_semantic_engine():
    try:
        return SemanticEngine()
    except Exception as exc:
        log.error("SemanticEngine failed to initialise: %s", exc)
        return None



def get_sem_engine():
    return get_semantic_engine()



def _backup(reason: str):
    """Snapshot the catalog before a bulk or destructive action."""
    catalog_backup.safe_backup(reason)


# ── Helpers ───────────────────────────────────────────────────────────
def _checkpoint(reason: str, label: str, **undo_kw):
    """Back up the catalog and record an undo point before a change."""
    _backup(reason)
    return undo.record(label, **undo_kw)


def _media_ids_where(*criteria):
    s = SessionLocal()
    try:
        return [i for (i,) in s.query(Media.id).filter(*criteria)]
    finally:
        s.close()


def format_size(b):
    if not b:
        return ""
    for unit, threshold in (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if b >= threshold:
            return f"{b/threshold:.2f} {unit}" if unit == "GB" else f"{b/threshold:.1f} {unit}"
    return f"{b} B"


def _write_audit(operation: str, detail: str):
    s = SessionLocal()
    try:
        s.add(AuditLog(timestamp=datetime.now(), operation=operation, detail=detail))
        s.commit()
    except Exception as exc:
        log.warning("Audit log write failed: %s", exc)
    finally:
        s.close()


def _validate_dir_input(path: str, label: str):
    if not path or not path.strip():
        return None, f"{label} is required."
    resolved = os.path.realpath(os.path.abspath(path.strip().strip('"')))
    if not os.path.isdir(resolved):
        return None, f"{label} is not an existing folder: {resolved}"
    return resolved, None


def _thumb(media_id):
    return os.path.join(_CACHE_DIR, f"thumb_{media_id}.jpg")


def _placeholder():
    st.markdown("<div class='muted' style='aspect-ratio:1/1;display:flex;align-items:center;"
                "justify-content:center;background:#151821;border-radius:10px'>No preview</div>",
                unsafe_allow_html=True)


def _show_image(media):
    tp = _thumb(media.id)
    try:
        if os.path.exists(tp):
            st.image(tp, width="stretch")
        elif media.media_type == 'photo' and os.path.exists(media.filepath):
            st.image(media.filepath, width="stretch")
        else:
            _placeholder()
    except Exception:
        _placeholder()


def _get_tags(media) -> list:
    try:
        tags = json.loads(media.tags) if media.tags else []
        return [str(t) for t in tags if str(t).strip()]
    except (ValueError, TypeError):
        return [t.strip() for t in str(media.tags).split(",") if t.strip()]


def _set_tags(media, tags):
    clean = list(dict.fromkeys(t.strip() for t in tags if t and t.strip()))
    media.tags = json.dumps(clean) if clean else None


def _people_of(media) -> list:
    return list(dict.fromkeys(f.person_label for f in media.faces))


def _set_people(session, media, labels):
    """Make the photo's people exactly `labels`, keeping face embeddings for kept names."""
    wanted = list(dict.fromkeys(l.strip() for l in labels if l.strip()))
    for f in list(media.faces):
        if f.person_label in wanted or f.person_label == faces.UNKNOWN:
            continue
        if f.embedding_json:
            # A detected face: keep it, but as "not this person" rather than deleting it.
            rej = set(json.loads(f.rejected or "[]")) | {f.person_label}
            f.rejected = json.dumps(sorted(rej))
            f.person_label = faces.UNKNOWN
            f.confirmed = 0
        else:
            session.delete(f)
    have = {f.person_label for f in media.faces if f.person_label in wanted}
    for lbl in wanted:
        if lbl not in have:
            # Prefer naming one of the photo's unrecognised faces.
            spare = next((f for f in media.faces if f.person_label == faces.UNKNOWN and f.embedding_json
                          and lbl not in json.loads(f.rejected or "[]")), None)
            if spare and len([f for f in media.faces if f.person_label == faces.UNKNOWN]) == 1:
                spare.person_label, spare.confirmed = lbl, 1
            else:
                session.add(FaceLink(media_id=media.id, person_label=lbl, confirmed=1))


def _write_sidecar(media):
    return scanner.write_xmp_sidecar(
        media.filepath, location=media.location_str, date_taken=media.date_taken,
        description=media.description, rating=media.rating,
        people=[p for p in _people_of(media) if p != "Unknown"], keywords=_get_tags(media),
    )


def _go(page, **state):
    """Navigate to another page, optionally presetting session state."""
    for k, v in state.items():
        st.session_state[k] = v
    st.session_state["nav_target"] = page
    st.rerun()


def _header(title, subtitle=None):
    st.markdown(f"# {title}")
    if subtitle:
        st.markdown(f"<div class='page-sub'>{subtitle}</div>", unsafe_allow_html=True)


def _empty(title, body):
    st.markdown(f"<div class='empty'><h3>{title}</h3><p>{body}</p></div>", unsafe_allow_html=True)


def _progress():
    bar = st.progress(0.0)
    txt = st.empty()

    def upd(p, m):
        bar.progress(min(float(p), 1.0))
        txt.caption(m)
    return bar, txt, upd


def _page_script(js: str):
    """Run a snippet in a hidden same-origin frame; it reaches the page through
    window.parent. (st.iframe replaces the deprecated components.v1.html.)"""
    st.iframe(f"<script>{js}</script>", height=1)


def _scroll_to_top():
    """Scroll the page back to the top (after changing grid page)."""
    _page_script("""
      const d = window.parent.document;
      for (const sel of ['[data-testid="stMain"]', '[data-testid="stAppViewContainer"]', 'section.main']) {
        const el = d.querySelector(sel); if (el) el.scrollTo({top: 0});
      }
      window.parent.scrollTo({top: 0});
    """)


_SHORTCUTS_JS = r"""
(function () {
  const d = document;
  const click = (key) => { const b = d.querySelector('.st-key-' + key + ' button');
                           if (b && !b.disabled) { b.click(); return true; } return false; };
  d.addEventListener('keydown', (e) => {
    const t = e.target, typing = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !typing) {
      if (click('undo_last')) e.preventDefault(); return; }
    if (typing) return;
    if (e.key === 'ArrowLeft' && click('viewer_prev')) e.preventDefault();
    else if (e.key === 'ArrowRight' && click('viewer_next')) e.preventDefault();
    else if (e.key === '/') { const i = d.querySelector('.st-key-lib_search input');
                              if (i) { i.focus(); e.preventDefault(); } }
  });
  // Continuous scrolling: press "Show more" when it comes into view.
  let obs = null;
  window.__aipmWatchMore = function () {
    if (obs) obs.disconnect();
    const more = d.querySelector('.st-key-lib_more button');
    if (!more) return;
    obs = new IntersectionObserver((es) => {
      if (es.some(x => x.isIntersecting) && !more.disabled) { obs.disconnect(); more.click(); }
    }, {rootMargin: '400px'});
    obs.observe(more);
  };
})();
"""


def _keyboard_shortcuts():
    """← / → in the viewer, Ctrl+Z to undo, / to search, continuous scrolling.
    The code is installed into the page itself: Streamlit replaces component
    frames on every rerun, and the browser stops running listeners that
    belong to a removed frame."""
    _page_script("""
      const w = window.parent, d = w.document;
      if (!d.getElementById('aipm-shortcuts')) {
        const sc = d.createElement('script');
        sc.id = 'aipm-shortcuts';
        sc.textContent = """ + json.dumps(_SHORTCUTS_JS) + """;
        d.head.appendChild(sc);
      }
      setTimeout(() => w.__aipmWatchMore && w.__aipmWatchMore(), 300);
    """)


def _invalidate():
    st.cache_data.clear()


# ── Cached lookups ────────────────────────────────────────────────────
@st.cache_data(ttl=60, show_spinner=False)
def _cached_face_labels():
    s = SessionLocal()
    try:
        return sorted(r[0] for r in s.query(FaceLink.person_label).distinct())
    finally:
        s.close()


@st.cache_data(ttl=60, show_spinner=False)
def _cached_locations():
    s = SessionLocal()
    try:
        return sorted(r[0] for r in s.query(Media.location_str).distinct()
                      if r[0] and r[0] != "Unknown_Location")
    finally:
        s.close()


@st.cache_data(ttl=60, show_spinner=False)
def _cached_cameras():
    s = SessionLocal()
    try:
        return sorted(r[0] for r in s.query(Media.camera_model).distinct() if r[0])
    finally:
        s.close()


@st.cache_data(ttl=60, show_spinner=False)
def _cached_albums():
    s = SessionLocal()
    try:
        return [(a.id, a.name) for a in s.query(Album).order_by(Album.name)]
    finally:
        s.close()


@st.cache_data(ttl=60, show_spinner=False)
def _cached_years():
    s = SessionLocal()
    try:
        return sorted((str(int(r[0])) for r in
                       s.query(extract('year', Media.date_taken)).distinct()
                       .filter(Media.date_taken.isnot(None)) if r[0]), reverse=True)
    finally:
        s.close()


@st.cache_data(ttl=15, show_spinner=False)
def _library_stats():
    s = SessionLocal()
    try:
        return {
            "photos": s.query(func.count(Media.id)).filter(Media.media_type == 'photo').scalar() or 0,
            "videos": s.query(func.count(Media.id)).filter(Media.media_type == 'video').scalar() or 0,
            "people": s.query(func.count(distinct(FaceLink.person_label)))
                       .filter(FaceLink.person_label != "Unknown").scalar() or 0,
            "bytes": s.query(func.sum(Media.filesize_bytes)).scalar() or 0,
        }
    except Exception:
        return {"photos": 0, "videos": 0, "people": 0, "bytes": 0}
    finally:
        s.close()


_FILTER_KEYS = ["f_person", "f_place", "f_year", "f_month", "f_rating", "f_camera", "f_text", "lib_album"]


_FILTER_DEFAULTS = {"f_person": None, "f_place": None, "f_year": None, "f_month": None,
                    "f_rating": 0, "f_camera": None, "f_text": ""}


def _clear_filters():
    """Reset filters by assigning defaults (popping widget keys lets the browser restore them).
    Must run as an on_click callback or before the filter widgets are created."""
    for k, v in _FILTER_DEFAULTS.items():
        st.session_state[k] = v
    st.session_state.pop("lib_album", None)


