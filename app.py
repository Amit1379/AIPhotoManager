"""
app.py — AI Photo Manager (Streamlit UI).

Layout: a sidebar with page navigation, one page rendered at a time.
  Library · People · Albums · Places · Import · Insights · Tools · Settings
"""

import os
import json
import shutil
from datetime import datetime, date

import altair as alt
import pandas as pd
import streamlit as st
from sqlalchemy import extract, func, distinct

import scanner
import backfill
import catalog_backup
import library_roots
import watcher as _watcher
import auth_gate
from app_logger import get_logger
from config import SEMANTIC_THRESHOLD, DATA_DIR, WRITE_XMP_ON_IMPORT, WATCHER_DEBOUNCE_SECONDS
from database import (SessionLocal, Media, FaceLink, SemanticEmbedding, AuditLog, Album,
                      AlbumMedia, init_db, reset_database)
from semantic import SemanticEngine, EmbeddingIndex

log = get_logger(__name__)

_CACHE_DIR = os.path.join(DATA_DIR, ".cache")
GRID_COLS = 5
GRID_PAGE = 30
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

init_db()

st.set_page_config(page_title="AI Photo Manager", page_icon=":material/photo_library:",
                   layout="wide", initial_sidebar_state="expanded")

auth_gate.inject_base_css()
auth_gate.require_auth()

st.markdown("""
<style>
  .block-container { padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1500px; }
  h1, h2, h3 { letter-spacing: -0.02em; }
  h1 { font-weight: 650 !important; font-size: 1.75rem !important; margin-bottom: .2rem !important; }
  .page-sub { color: #8b90a0; font-size: .92rem; margin: -0.2rem 0 1.2rem 0; }
  .group-h { font-size: .95rem; font-weight: 600; color: #c9ccd6; margin: 1.2rem 0 .4rem 0; }
  .muted { color: #8b90a0; font-size: .82rem; }
  .card-meta { color: #8b90a0; font-size: .78rem; line-height: 1.25;
               white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .card-title { font-size: .86rem; font-weight: 600; margin: .1rem 0 .1rem 0;
                white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  div[data-testid="stImage"] img { border-radius: 10px; object-fit: cover; aspect-ratio: 1 / 1; }
  div[data-testid="stImage"] { transition: transform .15s ease, opacity .15s ease; }
  div[data-testid="stImage"]:hover { transform: translateY(-2px); opacity: .92; }
  div[role="dialog"] div[data-testid="stImage"] img { aspect-ratio: auto; object-fit: contain; }
  div[role="dialog"] div[data-testid="stImage"]:hover { transform: none; opacity: 1; }
  div[data-testid="stMetricValue"] { font-size: 1.6rem; font-weight: 650; }
  section[data-testid="stSidebar"] div[role="radiogroup"] { gap: 2px; }
  section[data-testid="stSidebar"] div[role="radiogroup"] label {
      padding: .45rem .7rem; border-radius: 8px; width: 100%; }
  section[data-testid="stSidebar"] div[role="radiogroup"] label:hover { background: rgba(255,255,255,.05); }
  section[data-testid="stSidebar"] div[role="radiogroup"] label:has(input:checked) {
      background: rgba(99,102,241,.18); }
  section[data-testid="stSidebar"] div[role="radiogroup"] label > div:first-child { display: none; }
  .brand { font-weight: 700; font-size: 1.05rem; letter-spacing: -0.01em; margin: .2rem 0 1rem .2rem; }
  .brand span { color: #818cf8; }
  .stat-row { display: flex; gap: 1.1rem; color: #8b90a0; font-size: .78rem; margin: .4rem .2rem; }
  .stat-row b { color: #e6e8ee; font-weight: 600; display: block; font-size: .95rem; }
  /* Toolbar labels never wrap letter-by-letter in narrow columns. */
  div[data-testid="stPopover"] button p, div[data-testid="stCheckbox"] label p,
  div[data-testid="stSelectbox"] div[data-baseweb="select"] div { white-space: nowrap; }
  div[data-testid="stCheckbox"] label:has(input[role="switch"]) { justify-content: flex-end; }
  .empty { text-align: center; padding: 4rem 1rem; color: #8b90a0; }
  .empty h3 { color: #e6e8ee; font-weight: 600; }
</style>
""", unsafe_allow_html=True)


# ── Engines (cached per process) ──────────────────────────────────────
@st.cache_resource
def get_semantic_engine():
    try:
        return SemanticEngine()
    except Exception as exc:
        log.error("SemanticEngine failed to initialise: %s", exc)
        return None


sem_engine = get_semantic_engine()


@st.cache_resource
def get_embedding_index():
    return EmbeddingIndex()


@st.cache_data(ttl=600, show_spinner=False, max_entries=64)
def _text_embedding(q: str):
    return sem_engine.get_text_embedding(q) if sem_engine else None


backfill.ensure_started(sem_engine)


@st.cache_resource
def _daily_backup_once():
    """One catalog backup per day, made when the app starts."""
    return catalog_backup.daily_backup()


_daily_backup_once()


def _backup(reason: str):
    """Snapshot the catalog before a bulk or destructive action."""
    catalog_backup.safe_backup(reason)


# ── Helpers ───────────────────────────────────────────────────────────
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
        if f.person_label not in wanted:
            session.delete(f)
    have = {f.person_label for f in media.faces if f.person_label in wanted}
    for lbl in wanted:
        if lbl not in have:
            session.add(FaceLink(media_id=media.id, person_label=lbl))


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


def _scroll_to_top():
    """Scroll the page back to the top (after changing grid page)."""
    import streamlit.components.v1 as components
    components.html("""<script>
      const d = window.parent.document;
      for (const sel of ['[data-testid="stMain"]', '[data-testid="stAppViewContainer"]', 'section.main']) {
        const el = d.querySelector(sel); if (el) el.scrollTo({top: 0});
      }
      window.parent.scrollTo({top: 0});
    </script>""", height=0)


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


# ── Photo dialog: view + edit ─────────────────────────────────────────
@st.dialog("Details", width="large")
def _viewer(media_id: int):
    # Previous/next move through the grid page the photo was opened from.
    media_id = st.session_state.get("viewer_cur", media_id)
    ids = st.session_state.get("viewer_ids") or [media_id]
    pos = ids.index(media_id) if media_id in ids else 0
    s = SessionLocal()
    try:
        m = s.get(Media, media_id)
        if not m:
            st.error("This item no longer exists.")
            return
        if len(ids) > 1:
            n1, n2, n3 = st.columns([1, 6, 1], vertical_alignment="center")
            if n1.button("", icon=":material/chevron_left:", key="viewer_prev", disabled=pos == 0,
                         help="Previous", width="stretch"):
                st.session_state["viewer_cur"] = ids[pos - 1]
                st.rerun(scope="fragment")
            n2.markdown(f"<div class='muted' style='text-align:center'>{pos + 1} of {len(ids)}</div>",
                        unsafe_allow_html=True)
            if n3.button("", icon=":material/chevron_right:", key="viewer_next", disabled=pos >= len(ids) - 1,
                         help="Next", width="stretch"):
                st.session_state["viewer_cur"] = ids[pos + 1]
                st.rerun(scope="fragment")
        left, right = st.columns([3, 2], gap="large")
        original_ok = os.path.exists(m.filepath)
        with left:
            if not original_ok:
                st.caption(":material/link_off: Original file not found — showing the saved preview. "
                           "Edits are kept in the library; re-import the folder to reconnect it.")
            if not original_ok:
                _show_image(m)
            elif m.media_type == 'video':
                st.video(m.filepath)
            else:
                try:
                    from PIL import ImageOps
                    import extractors
                    with extractors.open_image(m.filepath) as im:
                        im.draft('RGB', (2000, 2000))
                        im = ImageOps.exif_transpose(im)
                        im.thumbnail((2000, 2000))
                        st.image(im.convert("RGB"), width="stretch")
                except Exception:
                    _show_image(m)
            facts = [
                ("Taken", m.date_taken.strftime("%d %b %Y, %H:%M") if m.date_taken else "Unknown"),
                ("Camera", " ".join(x for x in (m.camera_make, m.camera_model) if x) or "—"),
                ("Lens", m.lens_model or "—"),
                ("Size", " · ".join(x for x in (f"{m.width} × {m.height}" if m.width else "",
                                               format_size(m.filesize_bytes)) if x) or "—"),
                ("Place", m.location_str.replace("_", ", ")
                 if m.location_str and m.location_str != "Unknown_Location" else "—"),
            ]
            st.markdown("".join(f"<div class='muted'><b style='color:#c9ccd6'>{k}</b> &nbsp;{v}</div>"
                                for k, v in facts), unsafe_allow_html=True)
            st.caption(m.filepath)

        with right:
            st.markdown(f"**{m.filename}**")
            with st.form(f"edit_{m.id}", border=False):
                fav = st.toggle("Favorite", value=bool(m.is_favorite))
                rating = st.select_slider("Rating", options=[0, 1, 2, 3, 4, 5], value=int(m.rating or 0),
                                          format_func=lambda r: "None" if r == 0 else "★" * r)
                people = st.text_input("People", value=", ".join(_people_of(m)),
                                       placeholder="Comma-separated names")
                keywords = st.text_input("Keywords", value=", ".join(_get_tags(m)),
                                         placeholder="holiday, beach, sunset")
                desc = st.text_area("Description", value=m.description or "", height=80)
                loc = st.text_input("Place", value=m.location_str or "", placeholder="City_CC, e.g. Paris_FR")
                orig = m.date_taken
                has_date = st.checkbox("Has a capture date", value=orig is not None)
                c1, c2 = st.columns(2)
                d = c1.date_input("Date", value=(orig or datetime.now()).date(),
                                  min_value=date(1826, 1, 1), max_value=date.today())
                t = c2.time_input("Time", value=(orig or datetime.now().replace(hour=12, minute=0)).time(),
                                  step=60)
                saved = st.form_submit_button("Save", type="primary", width="stretch")
            if saved:
                try:
                    m.is_favorite = 1 if fav else 0
                    m.rating = int(rating)
                    if not has_date:
                        m.date_taken = None
                    else:
                        cand = datetime.combine(d, t)
                        if not (orig and orig.replace(second=0, microsecond=0) == cand):
                            m.date_taken = cand
                    m.location_str = loc.strip() or "Unknown_Location"
                    m.description = desc.strip() or None
                    _set_tags(m, keywords.split(","))
                    _set_people(s, m, people.split(","))
                    s.commit()
                    s.refresh(m)
                    if original_ok:
                        _write_sidecar(m)
                    _write_audit("edit", f"media_id={m.id} file={m.filename}")
                    _invalidate()
                    st.rerun()
                except Exception as exc:
                    s.rollback()
                    log.error("Edit save failed id=%d: %s", m.id, exc)
                    st.error(f"Could not save: {exc}")
            st.caption("Saved to the library and to an XMP sidecar next to the file."
                       if original_ok else "Saved to the library only (the original file is unavailable).")
    finally:
        s.close()


# ── Sidebar ───────────────────────────────────────────────────────────
PAGES = {
    "Library":  ":material/photo_library:",
    "People":   ":material/group:",
    "Albums":   ":material/collections_bookmark:",
    "Places":   ":material/map:",
    "Import":   ":material/add_photo_alternate:",
    "Insights": ":material/insights:",
    "Tools":    ":material/build:",
    "Settings": ":material/settings:",
}

# Programmatic navigation is applied before the radio is created.
if st.session_state.get("nav_target") in PAGES:
    st.session_state["nav"] = st.session_state.pop("nav_target")
if st.session_state.get("nav") not in PAGES:
    st.session_state["nav"] = "Library"

with st.sidebar:
    st.markdown("<div class='brand'>AI Photo <span>Manager</span></div>", unsafe_allow_html=True)
    page = st.radio("Navigation", list(PAGES), key="nav", label_visibility="collapsed",
                    format_func=lambda p: f"{PAGES[p]}\u2003{p}")
    st.divider()
    stats = _library_stats()
    st.markdown(
        f"<div class='stat-row'><div><b>{stats['photos']:,}</b>photos</div>"
        f"<div><b>{stats['videos']:,}</b>videos</div><div><b>{stats['people']:,}</b>people</div></div>"
        f"<div class='stat-row'><div><b>{format_size(stats['bytes']) or '0 B'}</b>library size</div></div>",
        unsafe_allow_html=True)


@st.fragment(run_every=5)
def _sidebar_status():
    bf = backfill.get_state()
    ws = _watcher.get_watcher_status()
    if bf.get("running"):
        done, total = bf["done"], bf["total"]
        st.progress(done / total if total else 0,
                    text=f"Indexing for search · {done:,}/{total:,}" if total else "Preparing search index…")
    elif bf.get("error"):
        st.caption(":material/error: Search indexing failed — see the log.")
    if ws["running"]:
        st.caption(":material/visibility: Auto-import " + ("importing…" if ws["scanning"] else "is watching"))


with st.sidebar:
    _sidebar_status()
    if auth_gate.lock_enabled():
        if st.button("Lock", icon=":material/lock:", width="stretch"):
            auth_gate.lock_now()


# ══════════════════════════════════════════════════════════════════════
# Library
# ══════════════════════════════════════════════════════════════════════
_FILTER_KEYS = ["f_person", "f_place", "f_year", "f_month", "f_rating", "f_camera", "f_text", "lib_album"]


_FILTER_DEFAULTS = {"f_person": None, "f_place": None, "f_year": None, "f_month": None,
                    "f_rating": 0, "f_camera": None, "f_text": ""}


def _clear_filters():
    """Reset filters by assigning defaults (popping widget keys lets the browser restore them).
    Must run as an on_click callback or before the filter widgets are created."""
    for k, v in _FILTER_DEFAULTS.items():
        st.session_state[k] = v
    st.session_state.pop("lib_album", None)


def _library_query(session, f):
    q = session.query(Media)
    if f["kind"] == "Photos":
        q = q.filter(Media.media_type == 'photo')
    elif f["kind"] == "Videos":
        q = q.filter(Media.media_type == 'video')
    elif f["kind"] == "Favorites":
        q = q.filter(Media.is_favorite == 1)
    if f["person"]:
        q = q.filter(Media.id.in_(session.query(FaceLink.media_id).filter(FaceLink.person_label == f["person"])))
    if f["place"]:
        q = q.filter(Media.location_str == f["place"])
    if f["year"]:
        q = q.filter(extract('year', Media.date_taken) == int(f["year"]))
    if f["month"]:
        q = q.filter(extract('month', Media.date_taken) == MONTHS.index(f["month"]) + 1)
    if f["rating"]:
        q = q.filter(Media.rating >= f["rating"])
    if f["camera"]:
        q = q.filter(Media.camera_model == f["camera"])
    if f["album"]:
        q = q.filter(Media.id.in_(session.query(AlbumMedia.media_id).filter(AlbumMedia.album_id == f["album"])))
    if f["text"]:
        like = f"%{f['text']}%"
        q = q.filter(Media.filename.ilike(like) | Media.description.ilike(like) | Media.tags.ilike(like))
    return q


def _filters_ui():
    """Search bar, kind switch and a filter popover. Returns the active filter dict."""
    # Two rows so nothing wraps on narrower windows:
    #   [ search ................................ ] [ Filters ] [ Sort ]
    #   [ All | Photos | Videos | Favorites ]                   [ Select ]
    c_search, c_filter, c_sort = st.columns([6, 1.3, 1.5], vertical_alignment="center")
    c_kind, c_sel = st.columns([6, 1.2], vertical_alignment="center")
    with c_search:
        query = st.text_input("Search", key="lib_search", label_visibility="collapsed",
                              placeholder="Search your photos — try “sunset at the beach”",
                              icon=":material/search:")
    with c_kind:
        kind = st.segmented_control("Show", ["All", "Photos", "Videos", "Favorites"], default="All",
                                    key="lib_kind", label_visibility="collapsed") or "All"
    active = sum(1 for k in _FILTER_KEYS[:-1] if st.session_state.get(k))
    with c_filter:
        with st.popover(f"Filters{f' · {active}' if active else ''}", icon=":material/tune:", width="stretch"):
            st.selectbox("Person", [None] + _cached_face_labels(), key="f_person",
                         format_func=lambda v: "Anyone" if v is None else v)
            st.selectbox("Place", [None] + _cached_locations(), key="f_place",
                         format_func=lambda v: "Anywhere" if v is None else v.replace("_", ", "))
            a, b = st.columns(2)
            a.selectbox("Year", [None] + _cached_years(), key="f_year",
                        format_func=lambda v: "Any year" if v is None else v)
            b.selectbox("Month", [None] + MONTHS, key="f_month",
                        format_func=lambda v: "Any month" if v is None else v)
            st.selectbox("Minimum rating", [0, 1, 2, 3, 4, 5], key="f_rating",
                         format_func=lambda r: "Any" if r == 0 else "★" * r + " & up")
            st.selectbox("Camera", [None] + _cached_cameras(), key="f_camera",
                         format_func=lambda v: "Any camera" if v is None else v)
            st.text_input("Filename, description or keyword", key="f_text")
            if active:
                st.button("Clear filters", icon=":material/filter_alt_off:", width="stretch",
                          on_click=_clear_filters)
    with c_sort:
        sort = st.selectbox("Sort", ["Newest", "Oldest", "Top rated", "Name", "Recently added"],
                            key="lib_sort", label_visibility="collapsed")
    with c_sel:
        select_mode = st.toggle("Select", key="lib_select")

    f = {
        "query": (query or "").strip(), "kind": kind, "sort": sort, "select": select_mode,
        "person": st.session_state.get("f_person"), "place": st.session_state.get("f_place"),
        "year": st.session_state.get("f_year"), "month": st.session_state.get("f_month"),
        "rating": st.session_state.get("f_rating") or 0, "camera": st.session_state.get("f_camera"),
        "text": (st.session_state.get("f_text") or "").strip(), "album": st.session_state.get("lib_album"),
    }
    chips = [v for v in (f["person"], (f["place"] or "").replace("_", ", "), f["year"], f["month"],
                         ("★" * f["rating"] + "+") if f["rating"] else None, f["camera"], f["text"]) if v]
    if f["album"]:
        chips.insert(0, "Album: " + dict(_cached_albums()).get(f["album"], "?").lstrip("📅👤 "))
    if chips:
        c1, c2 = st.columns([8, 1], vertical_alignment="center")
        c1.markdown(f"<div class='muted'>Showing: <b style='color:#e6e8ee'>{' · '.join(chips)}</b></div>",
                    unsafe_allow_html=True)
        c2.button("Clear", key="lib_clear_chips", type="tertiary", icon=":material/close:",
                  on_click=_clear_filters)
    return f


def _sel_prefix():
    return f"sel_{st.session_state.get('sel_gen', 0)}_"


def _after_bulk():
    # New key generation = every checkbox starts unticked (deleting keys isn't enough:
    # the browser would send the old ticked values back).
    st.session_state["sel_gen"] = st.session_state.get("sel_gen", 0) + 1
    _invalidate()
    st.rerun()


def _bulk_apply(ids, keywords=None, person="", place="", rating=None, favorite=None):
    s = SessionLocal()
    try:
        for mid in ids:
            m = s.get(Media, mid)
            if not m:
                continue
            if keywords:
                _set_tags(m, _get_tags(m) + keywords)
            if person and person not in _people_of(m):
                s.add(FaceLink(media_id=mid, person_label=person))
            if place:
                m.location_str = place
            if rating is not None:
                m.rating = int(rating)
            if favorite is not None:
                m.is_favorite = favorite
        s.commit()
    except Exception as exc:
        s.rollback()
        st.error(f"Could not update: {exc}")
        return
    finally:
        s.close()
    _write_audit("bulk_edit", f"{len(ids)} items kw={keywords} person={person!r} place={place!r} "
                              f"rating={rating} fav={favorite}")
    _after_bulk()


def _bulk_album(ids, album_id, new_name):
    s = SessionLocal()
    try:
        if album_id is None:
            if not new_name:
                st.error("Enter a name for the new album.")
                return
            alb = s.query(Album).filter_by(name=new_name).first()
            if not alb:
                alb = Album(name=new_name, album_type='custom', created_at=datetime.now())
                s.add(alb)
                s.flush()
            album_id = alb.id
        have = {r[0] for r in s.query(AlbumMedia.media_id).filter_by(album_id=album_id)}
        s.add_all([AlbumMedia(album_id=album_id, media_id=i) for i in ids if i not in have])
        s.commit()
    finally:
        s.close()
    _write_audit("album_add", f"{len(ids)} items → album {album_id}")
    _after_bulk()


def _bulk_bar(selected_ids, album_id=None):
    n = len(selected_ids)
    with st.container(border=True):
        cols = st.columns([1.8, 1, 1, 1.1, 1.2, 1.2, 1.2], vertical_alignment="center")
        cols[0].markdown(f"**{n} selected**" if n else "<span class='muted'>Tick items to select them</span>",
                         unsafe_allow_html=True)
        with cols[1].popover("Tag", icon=":material/sell:", disabled=not n, width="stretch"):
            kw = st.text_input("Add keywords", placeholder="holiday, beach", key="bulk_kw")
            person = st.text_input("Add person", key="bulk_person")
            place = st.text_input("Set place", placeholder="Paris_FR", key="bulk_place")
            if st.button("Apply", type="primary", key="bulk_tag_go", width="stretch"):
                _bulk_apply(selected_ids, keywords=[k.strip() for k in kw.split(",") if k.strip()],
                            person=person.strip(), place=place.strip())
        with cols[2].popover("Rate", icon=":material/star:", disabled=not n, width="stretch"):
            r = st.select_slider("Rating", [0, 1, 2, 3, 4, 5], value=0, key="bulk_rating",
                                 format_func=lambda v: "None" if v == 0 else "★" * v)
            fav = st.radio("Favorite", ["Unchanged", "Add", "Remove"], horizontal=True, key="bulk_fav")
            if st.button("Apply", type="primary", key="bulk_rate_go", width="stretch"):
                _bulk_apply(selected_ids, rating=r, favorite={"Add": 1, "Remove": 0}.get(fav))
        with cols[3].popover("Album", icon=":material/library_add:", disabled=not n, width="stretch"):
            opts = {name.lstrip("📅👤 "): aid for aid, name in _cached_albums()}
            choice = st.selectbox("Add to album", ["New album…"] + list(opts), key="bulk_album")
            new_name = st.text_input("Album name", key="bulk_album_new") if choice == "New album…" else ""
            if st.button("Add", type="primary", key="bulk_album_go", width="stretch"):
                _bulk_album(selected_ids, opts.get(choice), new_name.strip())
            if album_id and st.button("Remove from this album", key="bulk_album_rm", width="stretch"):
                s = SessionLocal()
                try:
                    s.query(AlbumMedia).filter(AlbumMedia.album_id == album_id,
                                               AlbumMedia.media_id.in_(selected_ids)).delete(synchronize_session=False)
                    s.commit()
                finally:
                    s.close()
                _after_bulk()
        with cols[4].popover("Fix date", icon=":material/schedule:", disabled=not n, width="stretch"):
            st.caption("Shift capture times, e.g. when the camera clock or time zone was wrong.")
            d1, d2, d3 = st.columns(3)
            days = d1.number_input("Days", -3650, 3650, 0, key="bulk_shift_days")
            hours = d2.number_input("Hours", -23, 23, 0, key="bulk_shift_hours")
            mins = d3.number_input("Minutes", -59, 59, 0, key="bulk_shift_mins")
            from datetime import timedelta
            delta = timedelta(days=days, hours=hours, minutes=mins)
            if st.button("Shift dates", type="primary", key="bulk_shift_go", width="stretch", disabled=not delta):
                _backup("before-date-shift")
                k = scanner.shift_dates(selected_ids, delta)
                _write_audit("date_shift", f"{k} items by {delta}")
                _after_bulk()
        with cols[5].popover("Rename", icon=":material/drive_file_rename_outline:", disabled=not n, width="stretch"):
            tpl = st.text_input("Name pattern", value="{date}_{time}_{name}", key="bulk_rename_tpl",
                                help="Tokens: " + scanner.RENAME_TOKENS + ". The extension is kept.")
            preview = scanner.rename_by_template(selected_ids, tpl, apply=False)
            if "error" in preview:
                st.error(preview["error"])
            else:
                for o, nn in preview["plan"][:4]:
                    st.caption(f"{o} → {nn}")
                if preview["skipped"]:
                    st.caption(f"{preview['skipped']} unavailable files will be skipped.")
                if st.button(f"Rename {len(preview['plan'])} files", type="primary", key="bulk_rename_go",
                             width="stretch", disabled=not preview["plan"]):
                    _backup("before-rename")
                    res = scanner.rename_by_template(selected_ids, tpl, apply=True)
                    _write_audit("rename_files", f"{res['renamed']} renamed, {res['failed']} failed")
                    _after_bulk()
        with cols[6].popover("Remove", icon=":material/delete:", disabled=not n, width="stretch"):
            st.caption("Remove from the library only, or also move the files to the Recycle Bin.")
            if st.button("Remove from library", key="bulk_unindex", width="stretch"):
                _backup("before-remove")
                k = sum(scanner.delete_media_record(i, delete_file=False) for i in selected_ids)
                _write_audit("remove_from_library", f"{k} items")
                _after_bulk()
            if st.button("Move files to Recycle Bin", key="bulk_trash", type="primary", width="stretch"):
                _backup("before-trash")
                k = sum(scanner.delete_media_record(i, delete_file=True) for i in selected_ids)
                _write_audit("trash", f"{k} files sent to Recycle Bin")
                _after_bulk()


def _card(m, select_mode):
    _show_image(m)
    when = m.date_taken.strftime("%d %b %Y") if m.date_taken else "No date"
    meta = ("Video · " if m.media_type == 'video' else "") + when
    if m.rating:
        meta += " · " + "★" * int(m.rating)
    if m.is_favorite:
        meta = "♥ " + meta
    c1, c2 = st.columns([5, 1], vertical_alignment="center", gap="small")
    if select_mode:
        c1.checkbox(meta, key=f"{_sel_prefix()}{m.id}")
    else:
        c1.markdown(f"<div class='card-meta'>{meta}</div>", unsafe_allow_html=True)
    if c2.button("", key=f"open_{m.id}", icon=":material/open_in_full:", type="tertiary",
                 help=f"Open {m.filename}"):
        st.session_state["viewer_cur"] = m.id
        _viewer(m.id)


def page_library():
    f = _filters_ui()
    s = SessionLocal()
    try:
        q = _library_query(s, f)
        ordered_ids = None
        if f["query"]:
            if not sem_engine:
                st.warning("Smart search is unavailable — showing all matches instead.")
            else:
                try:
                    with st.spinner("Searching…"):
                        q_emb = _text_embedding(f["query"])
                        allowed = [r[0] for r in q.with_entities(Media.id)]
                        thr = st.session_state.get("sem_threshold", SEMANTIC_THRESHOLD)
                        ordered_ids = [mid for mid, _ in get_embedding_index().search(s, q_emb, thr, allowed)]
                except Exception as exc:
                    log.error("Semantic search failed: %s", exc)
                    st.error("Search failed — see the log. Showing all matches instead.")
                    ordered_ids = None

        total = len(ordered_ids) if ordered_ids is not None else q.count()
        if total == 0:
            stats = _library_stats()
            if not (stats["photos"] or stats["videos"]):
                _empty("Your library is empty", "Add a folder of photos to get started.")
                _, mid, _ = st.columns([2, 1, 2])
                if mid.button("Import photos", type="primary", icon=":material/add_photo_alternate:",
                              width="stretch"):
                    _go("Import")
            elif f["query"]:
                n_emb = s.query(func.count(SemanticEmbedding.id)).scalar() or 0
                _empty("No matches", "Search is still indexing your library — try again shortly."
                       if n_emb == 0 else "Try different words, or raise search sensitivity in Settings.")
            else:
                _empty("Nothing here", "No items match these filters.")
            return

        pages = max(1, (total + GRID_PAGE - 1) // GRID_PAGE)
        sig = json.dumps({k: v for k, v in f.items() if k != "select"}, default=str)
        if st.session_state.get("lib_sig") != sig:      # filters changed → back to page 1
            st.session_state["lib_sig"] = sig
            st.session_state["lib_page"] = 0
        pg = min(st.session_state.get("lib_page", 0), pages - 1)

        if ordered_ids is not None:
            ids = ordered_ids[pg * GRID_PAGE:(pg + 1) * GRID_PAGE]
            by_id = {m.id: m for m in s.query(Media).filter(Media.id.in_(ids))} if ids else {}
            items = [by_id[i] for i in ids if i in by_id]
        else:
            order = {
                "Newest": (Media.date_taken.is_(None), Media.date_taken.desc(), Media.id.desc()),
                "Oldest": (Media.date_taken.is_(None), Media.date_taken.asc(), Media.id.asc()),
                "Top rated": (Media.rating.desc(), Media.date_taken.desc()),
                "Name": (Media.filename.asc(),),
                "Recently added": (Media.id.desc(),),
            }[f["sort"]]
            items = q.order_by(*order).offset(pg * GRID_PAGE).limit(GRID_PAGE).all()

        if st.session_state.pop("lib_scroll_top", False):
            _scroll_to_top()
        noun = "results" if f["query"] else ("items" if total != 1 else "item")
        st.markdown(f"<div class='muted' style='margin:.8rem 0 .2rem'>{total:,} {noun}</div>",
                    unsafe_allow_html=True)

        st.session_state["viewer_ids"] = [m.id for m in items]
        if f["select"]:
            pre = _sel_prefix()
            selected = [int(k[len(pre):]) for k, v in st.session_state.items() if str(k).startswith(pre) and v]
            _bulk_bar(selected, f["album"])

        # Group by month when browsing chronologically, like Photos apps do.
        grouped = ordered_ids is None and f["sort"] in ("Newest", "Oldest")
        groups = []
        for m in items:
            key = (m.date_taken.strftime("%B %Y") if m.date_taken else "Undated") if grouped else ""
            if not groups or groups[-1][0] != key:
                groups.append((key, []))
            groups[-1][1].append(m)
        for key, members in groups:
            if key:
                st.markdown(f"<div class='group-h'>{key}</div>", unsafe_allow_html=True)
            for row in range(0, len(members), GRID_COLS):
                cols = st.columns(GRID_COLS, gap="small")
                for col, m in zip(cols, members[row:row + GRID_COLS]):
                    with col:
                        _card(m, f["select"])

        if pages > 1:
            st.write("")
            _, a, mid, b, _ = st.columns([4, 1, 1.2, 1, 4], vertical_alignment="center")
            if a.button("", icon=":material/chevron_left:", disabled=pg == 0, key="lib_prev", width="stretch"):
                st.session_state["lib_page"] = pg - 1
                st.session_state["lib_scroll_top"] = True
                st.rerun()
            mid.markdown(f"<div class='muted' style='text-align:center'>{pg + 1} of {pages}</div>",
                         unsafe_allow_html=True)
            if b.button("", icon=":material/chevron_right:", disabled=pg >= pages - 1, key="lib_next",
                        width="stretch"):
                st.session_state["lib_page"] = pg + 1
                st.session_state["lib_scroll_top"] = True
                st.rerun()
    finally:
        s.close()


# ══════════════════════════════════════════════════════════════════════
# People
# ══════════════════════════════════════════════════════════════════════
@st.cache_data(ttl=60, show_spinner=False)
def _people_summary():
    s = SessionLocal()
    try:
        rows = (s.query(FaceLink.person_label, func.count(distinct(FaceLink.media_id)), func.max(FaceLink.media_id))
                .filter(FaceLink.person_label != "Unknown")
                .group_by(FaceLink.person_label)
                .order_by(func.count(distinct(FaceLink.media_id)).desc()).all())
        unknown = (s.query(func.count(distinct(FaceLink.media_id)))
                   .filter(FaceLink.person_label == "Unknown").scalar())
        return [(l, int(n), int(cover)) for l, n, cover in rows], int(unknown or 0)
    finally:
        s.close()


def page_people():
    _header("People", "Faces are recognised on this computer. Name someone once and new photos of them "
                      "are labelled automatically.")
    people, unknown = _people_summary()
    if not people:
        _empty("No people yet", "Import photos with face recognition turned on.")
        return

    with st.expander("Rename or merge people", icon=":material/edit:"):
        labels = [p[0] for p in people]
        c1, c2, c3 = st.columns([2, 2, 1], vertical_alignment="bottom")
        old = c1.selectbox("Person", labels, key="ppl_old")
        new = c2.text_input("New name", key="ppl_new", placeholder="e.g. Mom")
        if c3.button("Save", type="primary", width="stretch", disabled=not new.strip(), key="ppl_save"):
            _backup("before-people-rename")
            n = scanner.merge_person_labels(old, new.strip())
            _write_audit("rename", f"{old!r} → {new.strip()!r} ({n} faces)")
            _invalidate()
            st.rerun()
        if new.strip() in labels and new.strip() != old:
            st.caption(f"“{new.strip()}” already exists — saving merges both into one person.")

    unnamed = sum(1 for p in people if p[0].startswith("Person_"))
    st.markdown(f"<div class='muted' style='margin:.4rem 0 1rem'>{len(people)} people"
                f"{f' · {unnamed} unnamed' if unnamed else ''}"
                f"{f' · {unknown} photos with unrecognised faces' if unknown else ''}</div>",
                unsafe_allow_html=True)
    cols_n = 6
    for row in range(0, len(people), cols_n):
        cols = st.columns(cols_n, gap="small")
        for col, (label, n, cover) in zip(cols, people[row:row + cols_n]):
            with col:
                if os.path.exists(_thumb(cover)):
                    st.image(_thumb(cover), width="stretch")
                else:
                    _placeholder()
                st.markdown(f"<div class='card-title'>{label}</div><div class='card-meta'>{n} photos</div>",
                            unsafe_allow_html=True)
                if st.button("View photos", key=f"ppl_{label}", type="tertiary"):
                    _clear_filters()
                    _go("Library", f_person=label)


# ══════════════════════════════════════════════════════════════════════
# Albums
# ══════════════════════════════════════════════════════════════════════
def _create_album(name, desc):
    name = (name or "").strip()
    if not name:
        st.error("Enter a name.")
        return
    s = SessionLocal()
    try:
        if s.query(Album).filter_by(name=name).first():
            st.error("An album with that name already exists.")
            return
        s.add(Album(name=name, album_type='custom', description=(desc or "").strip() or None,
                    created_at=datetime.now()))
        s.commit()
    finally:
        s.close()
    _invalidate()
    st.rerun()


def _album_actions(aid, name):
    st.markdown(f"**{name}**")
    folder = st.text_input("Export to folder", key=f"alb_zip_dir_{aid}", placeholder="C:\\Users\\Name\\Desktop")
    strip = st.checkbox("Remove location & camera data", value=True, key=f"alb_zip_strip_{aid}")
    if st.button("Export as ZIP", key=f"alb_zip_{aid}", icon=":material/archive:", width="stretch"):
        dest, err = _validate_dir_input(folder, "Folder")
        if err:
            st.error(err)
        else:
            s = SessionLocal()
            try:
                ids = [r[0] for r in s.query(AlbumMedia.media_id).filter_by(album_id=aid)]
            finally:
                s.close()
            safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in name).strip() or "album"
            with st.spinner("Writing ZIP…"):
                res = scanner.export_album_zip(ids, scanner.safe_dest_path(dest, f"{safe}.zip"),
                                               strip_metadata=strip)
            st.success(f"Saved {res['added']} files to {res['path']}")
    st.divider()
    if st.button("Delete album", key=f"alb_del_{aid}", icon=":material/delete:", width="stretch",
                 help="Photos stay in your library"):
        _backup("before-album-delete")
        s = SessionLocal()
        try:
            s.query(Album).filter_by(id=aid).delete()
            s.commit()
        finally:
            s.close()
        _invalidate()
        st.rerun()


def page_albums():
    s = SessionLocal()
    try:
        albums = s.query(Album).order_by(Album.name).all()
        counts = dict(s.query(AlbumMedia.album_id, func.count(AlbumMedia.id)).group_by(AlbumMedia.album_id).all())
        firsts = dict(s.query(AlbumMedia.album_id, func.min(AlbumMedia.media_id)).group_by(AlbumMedia.album_id).all())
        album_rows = [(a.id, a.name.lstrip("📅👤 "), a.album_type, a.cover_media_id or firsts.get(a.id),
                       counts.get(a.id, 0)) for a in albums]
    finally:
        s.close()

    c1, c2, c3 = st.columns([6, 1.4, 1.6], vertical_alignment="bottom")
    with c1:
        _header("Albums", "Your own albums, plus events and people grouped for you.")
    with c2.popover("New album", icon=":material/add:", width="stretch"):
        with st.form("new_album", clear_on_submit=True, border=False):
            name = st.text_input("Name")
            desc = st.text_input("Description (optional)")
            if st.form_submit_button("Create", type="primary", width="stretch"):
                _create_album(name, desc)
    with c3:
        if st.button("Auto-create", icon=":material/auto_awesome:", width="stretch",
                     help="Group photos into events (by time and place) and people albums"):
            with st.spinner("Grouping photos…"):
                res = scanner.create_smart_albums()
            if "error" in res:
                st.error(res["error"])
            else:
                _write_audit("albums", json.dumps(res))
                _invalidate()
                st.toast(f"{res['event']} event and {res['person']} people albums ready")
                st.rerun()

    if not album_rows:
        _empty("No albums yet", "Create one, or let the app group your photos with Auto-create.")
        return

    kinds = {"custom": "My albums", "event": "Events", "person": "People"}
    present = [k for k in kinds if any(r[2] == k for r in album_rows)]
    if st.session_state.get("alb_kind") not in present:
        st.session_state["alb_kind"] = present[0]
    kind = st.segmented_control("Type", present, key="alb_kind",
                                format_func=lambda k: kinds[k], label_visibility="collapsed") or present[0]
    rows = [r for r in album_rows if r[2] == kind]
    cols_n = 4
    for i in range(0, len(rows), cols_n):
        cols = st.columns(cols_n, gap="medium")
        for col, (aid, name, _t, cover, n) in zip(cols, rows[i:i + cols_n]):
            with col:
                if cover and os.path.exists(_thumb(cover)):
                    st.image(_thumb(cover), width="stretch")
                else:
                    _placeholder()
                st.markdown(f"<div class='card-title'>{name}</div>"
                            f"<div class='card-meta'>{n} items</div>", unsafe_allow_html=True)
                b1, b2 = st.columns([3, 1])
                if b1.button("Open", key=f"alb_open_{aid}", type="tertiary", icon=":material/arrow_forward:"):
                    _clear_filters()
                    _go("Library", lib_album=aid)
                with b2.popover("", icon=":material/more_horiz:"):
                    _album_actions(aid, name)


# ══════════════════════════════════════════════════════════════════════
# Places
# ══════════════════════════════════════════════════════════════════════
def page_places():
    _header("Places", "Photos with location data, on a map.")
    s = SessionLocal()
    try:
        rows = s.query(Media.id, Media.lat, Media.lon, Media.location_str, Media.date_taken).filter(
            Media.lat.isnot(None), Media.lon.isnot(None)).all()
    finally:
        s.close()
    if not rows:
        _empty("No places yet", "Photos taken with location turned on will appear here.")
        return
    df = pd.DataFrame(rows, columns=["id", "lat", "lon", "location", "date"])
    st.map(df[["lat", "lon"]], zoom=2, height=440, color="#818cf8")
    df["place"] = df["location"].fillna("Unknown_Location")
    top = (df[df["place"] != "Unknown_Location"].groupby("place")
           .agg(photos=("id", "count"), first=("date", "min"))
           .reset_index().sort_values("photos", ascending=False))
    if top.empty:
        return
    st.markdown("<div class='group-h'>Top places</div>", unsafe_allow_html=True)
    cols_n = 4
    for i in range(0, min(len(top), 16), cols_n):
        cols = st.columns(cols_n)
        for col, (_, r) in zip(cols, top.iloc[i:i + cols_n].iterrows()):
            with col.container(border=True):
                year = f" · since {r['first'].year}" if pd.notna(r["first"]) else ""
                st.markdown(f"<div class='card-title'>{r['place'].replace('_', ', ')}</div>"
                            f"<div class='card-meta'>{r['photos']} photos{year}</div>", unsafe_allow_html=True)
                if st.button("View photos", key=f"place_{r['place']}", type="tertiary"):
                    _clear_filters()
                    _go("Library", f_place=r["place"])


# ══════════════════════════════════════════════════════════════════════
# Import
# ══════════════════════════════════════════════════════════════════════
def page_import():
    _header("Import", "Add a folder to your library. Originals are never overwritten.")
    with st.container(border=True):
        src = st.text_input("Folder to import", key="imp_src", placeholder="C:\\Users\\Name\\Pictures",
                            icon=":material/folder_open:")
        organise = st.toggle("Also organise into folders", key="imp_org",
                             help="Off: photos are indexed where they are. On: copies (or moves) them into a "
                                  "tidy folder structure.")
        dest, action, sort_by = "", "copy", []
        if organise:
            dest = st.text_input("Destination folder", key="imp_dest", placeholder="C:\\Users\\Name\\Sorted",
                                 icon=":material/drive_file_move:")
            c1, c2 = st.columns(2)
            with c1:
                sort_by = st.pills("Folder structure", ["Date", "Place", "People"], selection_mode="multi",
                                   default=["Date"], key="imp_sort") or []
            with c2:
                action = st.segmented_control("Files", ["copy", "move"], default="copy", key="imp_action",
                                              format_func=str.title) or "copy"
            if action == "move":
                st.caption(":material/info: Move relocates your originals. Across drives each file is copied, "
                           "verified, then removed.")
        with st.expander("Advanced options"):
            a1, a2 = st.columns(2)
            faces = a1.checkbox("Recognise faces", value=True, key="imp_faces")
            semantic = a1.checkbox("Index for smart search", value=True, key="imp_sem")
            dedupe = a1.checkbox("Skip exact duplicates", value=True, key="imp_dedupe")
            xmp = a2.checkbox("Write XMP sidecars", value=WRITE_XMP_ON_IMPORT, key="imp_xmp")
            deep = a2.checkbox("Detect files with wrong extensions", value=False, key="imp_deep")
            recovery = a2.checkbox("Recovery mode (damaged drives)", value=False, key="imp_rec")

        if st.button("Import", type="primary", icon=":material/upload:", key="imp_go"):
            src_ok, err = _validate_dir_input(src, "Folder to import")
            if err:
                st.error(err)
                return
            dest_ok = ""
            if organise:
                if not dest.strip():
                    st.error("Choose a destination folder, or turn off organising.")
                    return
                if "People" in sort_by and not faces:
                    st.error("Organising by people needs face recognition (Advanced options).")
                    return
                dest_ok = os.path.realpath(os.path.abspath(dest.strip().strip('"')))
            bar, txt, upd = _progress()
            res = scanner.scan_directory(
                src_ok, dest_dir=dest_ok,
                do_date="Date" in sort_by, do_location="Place" in sort_by,
                do_faces=faces, face_folders="People" in sort_by, action=action,
                recovery_mode=recovery, deduplicate=dedupe, process_semantic=semantic,
                semantic_engine=sem_engine, progress_callback=upd, deep_scan=deep, write_xmp=xmp,
            )
            bar.empty()
            txt.empty()
            _write_audit("scan", json.dumps({"source": src_ok, "added": res.get("added", 0),
                                             "skipped": res.get("skipped", 0), "errors": res.get("errors", 0)}))
            _invalidate()
            {"error": st.error, "partial": st.warning}.get(res["status"], st.success)(res["message"])

    st.markdown("<div class='group-h'>Auto-import</div>", unsafe_allow_html=True)
    ws = _watcher.get_watcher_status()
    with st.container(border=True):
        if not ws["running"]:
            st.caption(f"Watch a folder and import new photos automatically, {WATCHER_DEBOUNCE_SECONDS} seconds "
                       "after they stop arriving.")
            c1, c2 = st.columns([5, 1], vertical_alignment="bottom")
            folder = c1.text_input("Folder to watch", key="watch_dir",
                                   placeholder="C:\\Users\\Name\\Pictures\\Inbox")
            if c2.button("Start", icon=":material/play_arrow:", width="stretch", key="watch_start"):
                ok_dir, err = _validate_dir_input(folder, "Folder")
                if err:
                    st.error(err)
                elif _watcher.start_watcher(ok_dir, sem_engine):
                    _write_audit("watcher_start", ok_dir)
                    st.rerun()
                else:
                    st.error("Could not start watching — see the log.")
        else:
            c1, c2 = st.columns([5, 1], vertical_alignment="center")
            c1.markdown(f"Watching **{ws['watch_folder']}** · {ws['total_added']} imported"
                        + (" · importing now…" if ws["scanning"] else ""))
            if c2.button("Stop", icon=":material/stop:", width="stretch", key="watch_stop"):
                _watcher.stop_watcher()
                _write_audit("watcher_stop", ws["watch_folder"])
                st.rerun()
            if ws["error"]:
                st.error(ws["error"])


# ══════════════════════════════════════════════════════════════════════
# Insights
# ══════════════════════════════════════════════════════════════════════
def page_insights():
    _header("Insights", "What's in your library.")
    stats = _library_stats()
    if not (stats["photos"] or stats["videos"]):
        _empty("Nothing to show yet", "Import some photos first.")
        return
    k = st.columns(4)
    k[0].metric("Photos", f"{stats['photos']:,}")
    k[1].metric("Videos", f"{stats['videos']:,}")
    k[2].metric("People", f"{stats['people']:,}")
    k[3].metric("Library size", format_size(stats["bytes"]) or "0 B")

    s = SessionLocal()
    try:
        mon = (s.query(extract('year', Media.date_taken).label('y'), extract('month', Media.date_taken).label('m'),
                       func.count(Media.id)).filter(Media.date_taken.isnot(None)).group_by('y', 'm').all())
        cams = (s.query(Media.camera_model, func.count(Media.id)).filter(Media.camera_model.isnot(None))
                .group_by(Media.camera_model).order_by(func.count(Media.id).desc()).limit(10).all())
        locs = (s.query(Media.location_str, func.count(Media.id))
                .filter(Media.location_str.isnot(None), Media.location_str != "Unknown_Location")
                .group_by(Media.location_str).order_by(func.count(Media.id).desc()).limit(10).all())
        size = (s.query(extract('year', Media.date_taken).label('y'), func.sum(Media.filesize_bytes))
                .filter(Media.date_taken.isnot(None)).group_by('y').all())
    finally:
        s.close()

    accent = "#818cf8"
    with st.container(border=True):
        st.markdown("**Photos over time**")
        if mon:
            df = pd.DataFrame([{"month": f"{int(y):04d}-{int(m):02d}-01", "count": int(n)} for y, m, n in mon])
            df["month"] = pd.to_datetime(df["month"])
            st.altair_chart(alt.Chart(df).mark_bar(color=accent, cornerRadiusTopLeft=2, cornerRadiusTopRight=2)
                            .encode(x=alt.X("month:T", title=None), y=alt.Y("count:Q", title=None),
                                    tooltip=[alt.Tooltip("month:T", format="%b %Y"), "count"])
                            .properties(height=220), width="stretch")
        else:
            st.caption("No dated photos yet.")
    c1, c2 = st.columns(2)
    for col, title, rows, name in ((c1, "Top places", locs, "Place"), (c2, "Cameras", cams, "Camera")):
        with col.container(border=True):
            st.markdown(f"**{title}**")
            if rows:
                df = pd.DataFrame(rows, columns=[name, "Photos"])
                df[name] = df[name].str.replace("_", ", ", regex=False)
                st.altair_chart(alt.Chart(df).mark_bar(color=accent, cornerRadiusEnd=2)
                                .encode(x=alt.X("Photos:Q", title=None), y=alt.Y(f"{name}:N", sort="-x", title=None),
                                        tooltip=[name, "Photos"]).properties(height=240), width="stretch")
            else:
                st.caption("No data yet.")
    if size:
        with st.container(border=True):
            st.markdown("**Storage by year**")
            df = pd.DataFrame([{"Year": str(int(y)), "GB": round((b or 0) / 1024**3, 3)} for y, b in size])
            st.altair_chart(alt.Chart(df).mark_bar(color=accent, opacity=.8)
                            .encode(x=alt.X("Year:O", title=None), y=alt.Y("GB:Q", title=None),
                                    tooltip=["Year", "GB"]).properties(height=180), width="stretch")

    if st.button("Export library as CSV", icon=":material/download:"):
        s = SessionLocal()
        try:
            rows = [{"ID": m.id, "Filename": m.filename, "Type": m.media_type, "Size_Bytes": m.filesize_bytes or 0,
                     "Taken": m.date_taken.isoformat(sep=" ") if m.date_taken else "",
                     "Camera": m.camera_model or "", "Place": m.location_str or "",
                     "People": ", ".join(_people_of(m)), "Keywords": ", ".join(_get_tags(m)),
                     "Rating": m.rating or 0, "Favorite": bool(m.is_favorite),
                     "Description": m.description or "", "Path": m.filepath} for m in s.query(Media)]
        finally:
            s.close()
        st.download_button("Download library.csv", pd.DataFrame(rows).to_csv(index=False).encode("utf-8"),
                           "library.csv", "text/csv", icon=":material/file_download:")


# ══════════════════════════════════════════════════════════════════════
# Tools
# ══════════════════════════════════════════════════════════════════════
def _tool_duplicates():
    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    thr = c2.slider("Similarity", 1, 20, value=8, key="dup_threshold",
                    help="Lower finds only near-identical photos; higher also finds similar shots.")
    if c1.button("Find duplicates", type="primary", icon=":material/search:"):
        with st.spinner("Comparing photos…"):
            st.session_state["dup_groups"] = scanner.find_duplicate_groups(threshold=thr)
            st.session_state["dup_group_idx"] = 0
    groups = st.session_state.get("dup_groups")
    if groups is None:
        st.caption("Exact copies are already skipped on import. This finds photos that look the same — "
                   "resized, re-saved or burst shots.")
        return
    if not groups:
        st.success("No duplicates found.")
        return
    gi = min(st.session_state.get("dup_group_idx", 0), len(groups) - 1)
    group = groups[gi]
    n1, n2, n3 = st.columns([1, 3, 1], vertical_alignment="center")
    if n1.button("Previous", icon=":material/chevron_left:", disabled=gi == 0, width="stretch"):
        st.session_state["dup_group_idx"] = gi - 1
        st.rerun()
    n2.markdown(f"<div class='muted' style='text-align:center'>Group {gi + 1} of {len(groups)} · "
                f"{len(group)} photos</div>", unsafe_allow_html=True)
    if n3.button("Next", icon=":material/chevron_right:", disabled=gi >= len(groups) - 1, width="stretch"):
        st.session_state["dup_group_idx"] = gi + 1
        st.rerun()
    trash = st.toggle("Move removed files to the Recycle Bin", key="dup_trash_files")
    cols = st.columns(min(len(group), 4), gap="medium")
    for ci, item in enumerate(group[:4]):
        with cols[ci].container(border=True):
            tp = _thumb(item["id"])
            if os.path.exists(tp):
                st.image(tp, width="stretch")
            badge = "<span style='color:#34d399'>Best · </span>" if ci == 0 else ""
            when = item["date"].strftime("%d %b %Y %H:%M") if item["date"] else "No date"
            st.markdown(f"<div class='card-title'>{badge}{item['filename']}</div>"
                        f"<div class='card-meta'>{when} · {format_size(item['size'])}"
                        f"{' · identical' if item.get('exact') else ''}</div>", unsafe_allow_html=True)
            st.caption(item["filepath"])
            if st.button("Remove", key=f"dup_del_{item['id']}_{gi}", icon=":material/delete:", width="stretch"):
                _backup("before-duplicate-remove")
                if scanner.delete_media_record(item["id"], delete_file=trash):
                    _write_audit("duplicate_remove", f"{item['filepath']} trashed={trash}")
                    st.session_state["dup_groups"] = scanner.find_duplicate_groups(thr)
                    _invalidate()
                    st.rerun()
                else:
                    st.error("Could not remove — see the log.")
    if len(group) > 4:
        st.caption(f"+ {len(group) - 4} more in this group")


def _library_folders_ui():
    folders = library_roots.summary()
    with st.container(border=True):
        st.markdown("**Library folders**")
        if not folders:
            st.caption("Folders appear here after your first import.")
            return
        st.caption("Your photos are stored relative to these folders. If you move one, or a drive gets a "
                   "different letter, change its location here — everything inside reconnects at once.")
        for f in folders:
            c1, c2, c3 = st.columns([6, 1.6, 1.6], vertical_alignment="center")
            if f["id"] is None:
                c1.markdown(f"<span class='muted'>{f['path']}</span>", unsafe_allow_html=True)
                c2.markdown(f"<span class='muted'>{f['count']:,} items</span>", unsafe_allow_html=True)
                continue
            status = ("<span style='color:#34d399'>● Available</span>" if f["online"]
                      else "<span style='color:#f87171'>● Not found</span>")
            c1.markdown(f"`{f['path']}`", unsafe_allow_html=False)
            c2.markdown(f"{status}<br><span class='muted'>{f['count']:,} items</span>", unsafe_allow_html=True)
            with c3.popover("Change location", icon=":material/drive_file_move:", width="stretch"):
                new = st.text_input("New location", key=f"root_new_{f['id']}", placeholder="D:\\Photos")
                if st.button("Check", key=f"root_check_{f['id']}", width="stretch"):
                    st.session_state[f"root_res_{f['id']}"] = library_roots.relocate(f["id"], new, apply=False)
                res = st.session_state.get(f"root_res_{f['id']}")
                if res:
                    if "error" in res:
                        st.error(res["error"])
                    else:
                        msg = f"{res['found']:,} of {res['total']:,} files are at the new location."
                        (st.success if res["found"] == res["total"] else st.warning)(msg)
                        if res["found"] and st.button("Use this location", type="primary",
                                                      key=f"root_apply_{f['id']}", width="stretch"):
                            _backup("before-relocate")
                            done = library_roots.relocate(f["id"], res["new"], apply=True)
                            if "error" in done:
                                st.error(done["error"])
                            else:
                                _write_audit("relocate", f"{done['old']} → {done['new']}")
                                for k in ("hc_missing", "hc_ran", f"root_res_{f['id']}"):
                                    st.session_state.pop(k, None)
                                _invalidate()
                                st.rerun()


def _tool_health():
    _library_folders_ui()
    st.caption("Check that every item in the library still exists on disk.")
    if st.button("Run check", type="primary", icon=":material/health_and_safety:"):
        bar, txt, upd = _progress()
        st.session_state["hc_missing"] = scanner.check_library_health(upd)
        st.session_state["hc_ran"] = True
        bar.empty()
        txt.empty()
    missing = st.session_state.get("hc_missing")
    if st.session_state.get("hc_ran") and not missing:
        st.success("All files are present.")
    if missing:
        st.warning(f"{len(missing):,} items point to files that no longer exist (moved, renamed or deleted).")
        _relink_ui(missing)
        st.dataframe(pd.DataFrame(missing)[["filename", "filepath"]], hide_index=True, width="stretch", height=260)
        if st.button("Remove these from the library", icon=":material/delete_sweep:"):
            _backup("before-purge")
            n = scanner.purge_missing_records([m["id"] for m in missing])
            _write_audit("purge", f"Removed {n} missing-file records.")
            st.session_state.pop("hc_missing", None)
            _invalidate()
            st.success(f"Removed {n:,} items.")


def _relink_ui(missing):
    with st.container(border=True):
        st.markdown("**Reconnect moved files**")
        st.caption("If you moved or copied your photos to another folder or drive, point to where they are "
                   "now. Files are matched by their position in the folder, or by name and size. Nothing is "
                   "moved or changed on disk.")
        if "relink_old" not in st.session_state:
            st.session_state["relink_old"] = scanner.suggest_missing_root([m["filepath"] for m in missing])
        old = st.text_input("Old folder (where the library expects them)", key="relink_old")
        new = st.text_input("New folder (where they are now)", key="relink_new",
                            placeholder="D:\\Photos", icon=":material/folder_open:")
        c1, c2 = st.columns(2)
        if c1.button("Preview", icon=":material/preview:", key="relink_preview", width="stretch"):
            folder, err = _validate_dir_input(new, "New folder")
            if err:
                st.error(err)
            else:
                bar, txt, upd = _progress()
                st.session_state["relink_res"] = (folder, scanner.relink_missing(old, folder, apply=False,
                                                                                 progress_callback=upd))
                bar.empty()
                txt.empty()
        res = st.session_state.get("relink_res")
        if res:
            folder, r = res
            if "error" in r:
                st.error(r["error"])
            elif not r["matched"]:
                st.info("No missing files were found in that folder.")
            else:
                st.success(f"Found {r['matched']:,} of {r['missing']:,} missing files"
                           + (f" ({r['ambiguous']} have several possible matches and are skipped)"
                              if r["ambiguous"] else "") + ".")
                for o, n in r["samples"]:
                    st.caption(f"{o}  →  {n}")
                if c2.button(f"Reconnect {r['matched']:,} files", type="primary", key="relink_apply",
                             icon=":material/link:", width="stretch"):
                    _backup("before-reconnect")
                    done = scanner.relink_missing(old, folder, apply=True)
                    _write_audit("relink", f"{done['matched']} items → {folder}")
                    for k in ("relink_res", "hc_missing", "hc_ran"):
                        st.session_state.pop(k, None)
                    _invalidate()
                    st.success(f"Reconnected {done['matched']:,} files. Run the check again to see what is left.")


def _tool_privacy():
    st.caption("Export copies with location, camera and time data removed. Originals are untouched; videos "
               "are skipped because their location data can't be removed.")
    scope = st.segmented_control("What", ["Favorites", "All photos"], default="Favorites", key="priv_scope") \
        or "Favorites"
    s = SessionLocal()
    try:
        q = s.query(Media.id).filter(Media.media_type == "photo")
        if scope == "Favorites":
            q = q.filter(Media.is_favorite == 1)
        ids = [r[0] for r in q]
    finally:
        s.close()
    dest = st.text_input(f"Export {len(ids):,} photos to", key="priv_dest",
                         placeholder="C:\\Users\\Name\\SafeToShare")
    if st.button("Export", type="primary", icon=":material/shield:", disabled=not ids):
        folder, err = _validate_dir_input(dest, "Folder")
        if err:
            st.error(err)
            return
        bar, txt, upd = _progress()
        res = scanner.export_privacy_copies(ids, folder, progress_callback=upd)
        bar.empty()
        txt.empty()
        _write_audit("privacy_export", f"{res['stripped']} stripped to {res['dest']}")
        msg = f"Exported {res['stripped']:,} photos without metadata to {res['dest']}."
        (st.warning if res["failed"] else st.success)(
            msg + (f" {res['failed']} could not be processed and were not exported." if res["failed"] else ""))


def _tool_maintenance():
    with st.container(border=True):
        st.markdown("**Previews**")
        st.caption("Regenerate every thumbnail, e.g. after files were edited elsewhere.")
        if st.button("Rebuild previews", icon=":material/refresh:"):
            bar, txt, upd = _progress()
            n = scanner.rebuild_all_thumbnails(upd)
            bar.empty()
            txt.empty()
            _write_audit("maintenance", f"Rebuilt {n} thumbnails.")
            st.success(f"Rebuilt {n:,} previews.")
    with st.container(border=True):
        st.markdown("**Database cleanup**")
        st.caption("Remove leftover search and face records that no longer belong to any item.")
        if st.button("Clean up", icon=":material/cleaning_services:"):
            _backup("before-cleanup")
            e, f = scanner.cleanup_orphaned_records()
            _write_audit("maintenance", f"Orphan cleanup: {e} emb, {f} faces removed.")
            st.success("Nothing to clean." if e + f == 0 else f"Removed {e + f:,} leftover records.")
    with st.container(border=True):
        st.markdown("**Smart search index**")
        bf = backfill.get_state()
        s = SessionLocal()
        try:
            missing = (s.query(func.count(Media.id)).filter(Media.media_type == 'photo')
                       .outerjoin(SemanticEmbedding).filter(SemanticEmbedding.id.is_(None)).scalar() or 0)
        finally:
            s.close()
        if bf.get("running"):
            st.progress(bf["done"] / bf["total"] if bf["total"] else 0,
                        text=f"Indexing {bf['done']}/{bf['total']}…")
        else:
            if missing:
                st.caption(f"{missing:,} photos are not searchable yet. Photos whose original is "
                           "unavailable are indexed from their preview.")
            else:
                st.caption("Every photo is searchable.")
            if bf.get("finished") and bf.get("total"):
                st.caption(f"Last run: {bf['added']:,} indexed ({bf.get('from_preview', 0):,} from previews), "
                           f"{bf['failed']:,} with neither original nor preview.")
            if st.button("Index now", icon=":material/manage_search:", disabled=not missing or sem_engine is None):
                backfill.restart(sem_engine)
                st.rerun()


def page_tools():
    _header("Tools", "Keep your library tidy and share photos safely.")
    tool = st.segmented_control("Tool", ["Duplicates", "Library health", "Share safely", "Maintenance"],
                                default="Duplicates", key="tool_sel", label_visibility="collapsed") or "Duplicates"
    {"Duplicates": _tool_duplicates, "Library health": _tool_health,
     "Share safely": _tool_privacy, "Maintenance": _tool_maintenance}[tool]()


# ══════════════════════════════════════════════════════════════════════
# Settings
# ══════════════════════════════════════════════════════════════════════
def _backups_ui():
    st.caption("The catalog holds your people, keywords, ratings, albums and library folders. It is backed up "
               f"daily and before every bulk change; the newest {catalog_backup.KEEP} backups are kept. "
               "Your photo files are not part of it — keep your own backup of those. Smart-search data "
               "is rebuilt automatically after a restore.")
    backups = catalog_backup.list_backups()
    c1, c2 = st.columns(2)
    if c1.button("Back up now", icon=":material/backup:", key="bk_now", width="stretch"):
        path = catalog_backup.safe_backup("manual")
        (st.success if path else st.error)("Backup saved." if path else "Backup failed — see the log.")
        backups = catalog_backup.list_backups()
    if backups:
        with open(backups[0]["path"], "rb") as fh:
            c2.download_button("Download latest backup", fh.read(), file_name=backups[0]["name"],
                               mime="application/octet-stream", icon=":material/download:",
                               key="bk_download", width="stretch",
                               help="Keep a copy on another drive or cloud folder.")
        st.dataframe(pd.DataFrame([{"When": b["when"].strftime("%d %b %Y %H:%M"), "Reason": b["reason"],
                                    "Size": format_size(b["size"])} for b in backups]),
                     hide_index=True, width="stretch", height=min(36 * (len(backups) + 1), 260))
        with st.expander("Restore a backup", icon=":material/settings_backup_restore:"):
            opts = {f"{b['when']:%d %b %Y %H:%M} — {b['reason']}": b["path"] for b in backups}
            choice = st.selectbox("Backup", list(opts), key="bk_choice")
            st.caption("The library returns to how it was at that moment. Your current state is backed up "
                       "first, so this can be undone. Photo files are not touched.")
            word = st.text_input("Type RESTORE to confirm", key="bk_confirm")
            if st.button("Restore", key="bk_restore", disabled=word != "RESTORE", icon=":material/history:"):
                ok, msg = catalog_backup.restore_backup(opts[choice])
                if ok:
                    _invalidate()
                    get_embedding_index.clear()
                    backfill.restart(sem_engine)     # rebuild smart-search data
                    st.success(msg + " Smart search is being rebuilt in the background.")
                else:
                    st.error(msg)
    else:
        st.caption("No backups yet.")


def page_settings():
    _header("Settings")
    with st.container(border=True):
        st.markdown("**Security**")
        auth_gate.render_security_settings()
    with st.container(border=True):
        st.markdown("**Search**")
        if "sem_threshold" not in st.session_state:
            st.session_state["sem_threshold"] = SEMANTIC_THRESHOLD
        st.slider("Match strictness", 0.10, 0.50, step=0.01, key="sem_threshold",
                  help="Lower shows more (looser) results; higher shows fewer, closer matches.")
    with st.container(border=True):
        st.markdown("**Catalog backups**")
        _backups_ui()
    with st.container(border=True):
        st.markdown("**Recent activity**")
        s = SessionLocal()
        try:
            recent = s.query(AuditLog).order_by(AuditLog.id.desc()).limit(25).all()
            if recent:
                st.dataframe(pd.DataFrame([{"When": e.timestamp.strftime("%d %b %H:%M") if e.timestamp else "",
                                            "Action": e.operation, "Details": (e.detail or "")[:140]}
                                           for e in recent]), hide_index=True, width="stretch", height=240)
            else:
                st.caption("No activity yet.")
        finally:
            s.close()
    with st.container(border=True):
        st.markdown("**Reset library**")
        st.caption("Deletes the library index (tags, ratings, albums, people) and previews. "
                   "Your photo files are not touched. This cannot be undone.")
        word = st.text_input("Type RESET to confirm", key="confirm_reset_word")
        if st.button("Reset library", icon=":material/warning:", disabled=word != "RESET"):
            _backup("before-reset")
            try:
                reset_database()
                if os.path.exists(_CACHE_DIR):
                    shutil.rmtree(_CACHE_DIR)
                _invalidate()
                log.info("Library reset by user.")
                st.success("Library reset.")
            except Exception as exc:
                st.error(f"Reset failed: {exc}")
    st.caption(f"Library data folder: {DATA_DIR}")


# ── Router ────────────────────────────────────────────────────────────
{
    "Library": page_library, "People": page_people, "Albums": page_albums, "Places": page_places,
    "Import": page_import, "Insights": page_insights, "Tools": page_tools, "Settings": page_settings,
}[page]()
