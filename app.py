import os
import json
import shutil
from datetime import datetime, date

import altair as alt
import pandas as pd
import streamlit as st
from sqlalchemy import extract, func, distinct, text

import scanner
import backfill
import watcher as _watcher
import auth_gate
from app_logger import get_logger
from config import PAGE_SIZE, SEMANTIC_THRESHOLD, DATA_DIR, WRITE_XMP_ON_IMPORT
from database import (SessionLocal, Media, FaceLink, SemanticEmbedding, AuditLog, Album,
                      AlbumMedia, init_db, reset_database)
from semantic import SemanticEngine, EmbeddingIndex

log = get_logger(__name__)

_CACHE_DIR = os.path.join(DATA_DIR, ".cache")

init_db()

st.set_page_config(page_title="AI Photo Manager", page_icon="🗄️", layout="wide")

# ── App lock ──────────────────────────────────────────────────────────
# Blocks all content behind a passphrase until the user authenticates.
auth_gate.require_auth()

st.markdown("""
<style>
    .stApp { font-family: 'Inter', 'Segoe UI', sans-serif; }
    div[data-testid="stMetricValue"] { font-size: 1.8rem; font-weight: 700; }
    div[data-testid="stImage"] { border-radius: 8px; overflow: hidden; transition: transform 0.2s; }
    div[data-testid="stImage"]:hover { transform: scale(1.02); }
    .stCaption { font-size: 0.78rem !important; line-height: 1.3 !important; }
    section[data-testid="stSidebar"] { background: linear-gradient(180deg, #1a1a2e 0%, #16213e 100%); }
    section[data-testid="stSidebar"] * { color: #e0e0e0 !important; }
    section[data-testid="stSidebar"] .stButton button { background: #0f3460; border: 1px solid #1a4080; }
    section[data-testid="stSidebar"] .stButton button:hover { background: #1a508b; }
    .health-ok { color: #4caf50; font-weight: 600; }
    .health-warn { color: #ff9800; font-weight: 600; }
</style>
""", unsafe_allow_html=True)


# ── Semantic engine ───────────────────────────────────────────────────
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

# Kick off background CLIP backfill once per process (no-op if already done)
backfill.ensure_started(sem_engine)


# ── Utility ───────────────────────────────────────────────────────────
def format_size(b):
    if not b:
        return ""
    for unit, threshold in (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if b >= threshold:
            return f"{b/threshold:.2f} {unit}" if unit == "GB" else f"{b/threshold:.1f} {unit}"
    return f"{b} B"


def _write_audit(session, operation: str, detail: str):
    try:
        session.add(AuditLog(timestamp=datetime.now(), operation=operation, detail=detail))
        session.commit()
    except Exception as exc:
        log.warning("Audit log write failed: %s", exc)


def _validate_dir_input(path: str, label: str):
    if not path or not path.strip():
        return None, f"{label} is required."
    resolved = os.path.realpath(os.path.abspath(path.strip().strip('"')))
    if not os.path.isdir(resolved):
        return None, f"{label} is not an existing folder: {resolved!r}"
    return resolved, None


def _thumb(media_id):
    return os.path.join(_CACHE_DIR, f"thumb_{media_id}.jpg")


def _show_image(media, **kw):
    """Thumbnail if cached, else the original; never raises."""
    tp = _thumb(media.id)
    try:
        if os.path.exists(tp):
            st.image(tp, width="stretch", **kw)
        elif media.media_type == 'photo' and os.path.exists(media.filepath):
            st.image(media.filepath, width="stretch", **kw)
        else:
            st.caption("🖼️ preview unavailable")
    except Exception:
        st.caption("🖼️ preview unavailable")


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
    """
    Make the photo's people exactly `labels` while keeping face embeddings:
    rows for kept names stay untouched, removed names are deleted, new names
    are added as manual tags.
    """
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


@st.dialog("Photo details", width="large")
def _viewer(media_id: int):
    s = SessionLocal()
    try:
        m = s.get(Media, media_id)
        if not m:
            st.error("Item no longer exists.")
            return
        if m.media_type == 'video':
            if os.path.exists(m.filepath):
                st.video(m.filepath)
        else:
            try:
                from PIL import ImageOps
                import extractors
                with extractors.open_image(m.filepath) as im:
                    im.draft('RGB', (2400, 2400))
                    im = ImageOps.exif_transpose(im)
                    im.thumbnail((2400, 2400))
                    st.image(im.convert("RGB"), width="stretch")
            except Exception:
                _show_image(m)
        info = {
            "File": m.filename,
            "Path": m.filepath,
            "Taken": m.date_taken.strftime("%Y-%m-%d %H:%M:%S") if m.date_taken else "—",
            "Camera": " ".join(x for x in (m.camera_make, m.camera_model) if x) or "—",
            "Lens": m.lens_model or "—",
            "Dimensions": f"{m.width} × {m.height}" if m.width else "—",
            "Size": format_size(m.filesize_bytes) or "—",
            "Location": (m.location_str or "—").replace("_", ", "),
            "GPS": f"{m.lat:.5f}, {m.lon:.5f}" if m.lat is not None else "—",
            "People": ", ".join(_people_of(m)) or "—",
            "Keywords": ", ".join(_get_tags(m)) or "—",
            "Rating": "⭐" * int(m.rating or 0) or "—",
        }
        st.table(pd.DataFrame(info.items(), columns=["Field", "Value"]).set_index("Field"))
    finally:
        s.close()


# ── Sidebar ───────────────────────────────────────────────────────────
st.sidebar.title("🗄️ AI Photo Manager")

auth_gate.render_sidebar_controls()

_ss = SessionLocal()
try:
    total_media   = _ss.query(func.count(Media.id)).scalar() or 0
    total_photos  = _ss.query(func.count(Media.id)).filter(Media.media_type == 'photo').scalar() or 0
    total_videos  = _ss.query(func.count(Media.id)).filter(Media.media_type == 'video').scalar() or 0
    total_people  = _ss.query(func.count(distinct(FaceLink.person_label))).scalar() or 0
    total_bytes   = _ss.query(func.sum(Media.filesize_bytes)).scalar() or 0
except Exception:
    total_media = total_photos = total_videos = total_people = total_bytes = 0

if total_media > 0:
    c1, c2, c3, c4 = st.sidebar.columns(4)
    c1.metric("📸", total_photos)
    c2.metric("🎥", total_videos)
    c3.metric("👤", total_people)
    c4.metric("💾", format_size(total_bytes))

# ── Backfill progress (auto-refreshes every 4 s while running) ────────
@st.fragment(run_every=4)
def _sidebar_backfill():
    bf = backfill.get_state()
    if bf["total"] == 0 and bf["finished"]:
        return   # nothing to show — all embeddings already exist
    if not bf["started"]:
        return   # backfill not launched yet

    with st.sidebar.expander("🧠 Embedding Backfill", expanded=bf["running"]):
        if bf["running"]:
            done, total = bf["done"], bf["total"]
            pct = done / total if total else 0
            st.progress(pct, text=f"CLIP: {done}/{total} photos indexed…")
        elif bf["finished"]:
            msg = f"✅ {bf.get('added', 0)} embeddings added — semantic search is live."
            if bf.get("failed"):
                msg += f" ({bf['failed']} files unreadable or missing.)"
            st.success(msg)
        elif bf["error"]:
            st.error(f"Backfill error: {bf['error']}")

_sidebar_backfill()


# ── Watcher status (auto-refreshes every 5 s while active) ────────────
@st.fragment(run_every=5)
def _sidebar_watcher_status():
    ws = _watcher.get_watcher_status()
    if not ws["running"]:
        return
    with st.sidebar.expander("👁 Auto-Import Active", expanded=True):
        folder = ws["watch_folder"]
        st.caption(f"📂 `{folder}`")
        if ws["scanning"]:
            st.info("⚙️ Scanning new files…")
        if ws["last_scan"]:
            ts  = ws["last_scan"].strftime("%H:%M:%S")
            msg = ws["last_result"].get("message", "") if ws["last_result"] else ""
            st.caption(f"Last scan: `{ts}` — {msg}")
        c1, c2 = st.columns(2)
        c1.metric("Added",   ws["total_added"])
        c2.metric("Skipped", ws["total_skipped"])
        if ws["error"]:
            st.error(f"Error: {ws['error']}")

_sidebar_watcher_status()


# ── Person rename ─────────────────────────────────────────────────────
with st.sidebar.expander("✏️ Rename Person"):
    label_list = sorted([r[0] for r in _ss.query(FaceLink.person_label).distinct().all()])
    if label_list:
        old_name = st.selectbox("Current label:", label_list, key="rename_old")
        new_name = st.text_input("New name:", key="rename_new", placeholder="Mom, Dad, Alex…")
        if new_name.strip() in label_list and new_name.strip() != old_name:
            st.caption(f"'{new_name.strip()}' exists — renaming will merge both people.")
        if st.button("Rename", key="rename_btn"):
            if new_name.strip():
                n = scanner.merge_person_labels(old_name, new_name.strip())
                _write_audit(_ss, "rename", f"{old_name!r} → {new_name.strip()!r} ({n} faces)")
                st.cache_data.clear()
                st.success(f"Renamed '{old_name}' → '{new_name.strip()}'")
                st.rerun()
            else:
                st.error("Enter a name.")
    else:
        st.caption("No people detected yet.")

# ── Search settings ───────────────────────────────────────────────────
with st.sidebar.expander("🧠 Search Settings"):
    sem_threshold = st.slider(
        "Semantic similarity threshold",
        min_value=0.10, max_value=0.50,
        value=float(st.session_state.get("sem_threshold", SEMANTIC_THRESHOLD)),
        step=0.01,
        help="Lower = more results. Higher = more precise.",
        key="sem_threshold",
    )

# ── Recent activity ───────────────────────────────────────────────────
with st.sidebar.expander("📋 Recent Activity"):
    try:
        recent = _ss.query(AuditLog).order_by(AuditLog.id.desc()).limit(20).all()
        if recent:
            for entry in recent:
                ts = entry.timestamp.strftime("%m-%d %H:%M") if entry.timestamp else ""
                st.caption(f"`{ts}` **{entry.operation}** — {entry.detail or ''}")
        else:
            st.caption("No activity yet.")
    except Exception:
        st.caption("Audit log unavailable.")

# ── Danger zone ───────────────────────────────────────────────────────
with st.sidebar.expander("⚠️ Danger Zone"):
    st.warning("Permanently deletes the library index (tags, ratings, albums, "
               "people) and all thumbnails. Your photo files are not touched.")
    confirm_reset = st.checkbox("I understand this cannot be undone", key="confirm_reset")
    confirm_word = st.text_input("Type RESET to confirm", key="confirm_reset_word")
    if st.button("🗑️ Reset Library", disabled=not (confirm_reset and confirm_word == "RESET")):
        try:
            reset_database()
            if os.path.exists(_CACHE_DIR):
                shutil.rmtree(_CACHE_DIR)
            st.cache_data.clear()
            log.info("Library reset by user.")
            st.success("Library reset. Refresh the page.")
            st.rerun()
        except Exception as exc:
            st.error(f"Reset error: {exc}")

_ss.close()


# ── Cached filter helpers ─────────────────────────────────────────────
@st.cache_data(ttl=60, show_spinner=False)
def _cached_face_labels():
    s = SessionLocal()
    try:
        return sorted([r[0] for r in s.query(FaceLink.person_label).distinct().all()])
    finally:
        s.close()


@st.cache_data(ttl=60, show_spinner=False)
def _cached_locations():
    s = SessionLocal()
    try:
        return sorted([
            r[0] for r in
            s.query(Media.location_str).distinct().filter(Media.location_str.isnot(None)).all()
            if r[0] and r[0] != "Unknown_Location"
        ])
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
        return sorted([
            str(int(r[0])) for r in
            s.query(extract('year', Media.date_taken)).distinct().filter(Media.date_taken.isnot(None)).all()
            if r[0]
        ], reverse=True)
    finally:
        s.close()


# ── Gallery ───────────────────────────────────────────────────────────
def render_gallery(prefix, fixed_media_type, session):
    # ── Filters ──────────────────────────────────────────────────────
    row1 = st.columns([3, 2, 1, 1, 1, 1])
    with row1[0]:
        search_q = st.text_input(
            "🔍 Semantic Search:", placeholder="e.g. 'Dog in snow', 'Birthday party'",
            key=f"{prefix}_search"
        )
    with row1[1]:
        text_filter = st.text_input(
            "🔤 Filename / Description / Keyword:", placeholder="partial match…",
            key=f"{prefix}_text"
        )
    with row1[2]:
        face_filter = st.selectbox("Person", ["All"] + _cached_face_labels(), key=f"{prefix}_face")
    with row1[3]:
        location_filter = st.selectbox("Location", ["All"] + _cached_locations(), key=f"{prefix}_loc")
    with row1[4]:
        year_filter = st.selectbox("Year", ["All"] + _cached_years(), key=f"{prefix}_year")
    with row1[5]:
        month_names = ["All","Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
        month_filter = st.selectbox("Month", month_names, key=f"{prefix}_month")

    row2 = st.columns([1, 1, 1, 1, 2])
    with row2[0]:
        favorites_only = st.toggle("⭐ Favorites only", key=f"{prefix}_favonly")
    with row2[1]:
        min_rating = st.selectbox("Min rating", [0, 1, 2, 3, 4, 5], key=f"{prefix}_minrate",
                                  format_func=lambda r: "Any" if r == 0 else "⭐" * r + "+")
    with row2[2]:
        camera_filter = st.selectbox("Camera", ["All"] + _cached_cameras(), key=f"{prefix}_cam")
    with row2[3]:
        sort_by = st.selectbox("Sort", ["Newest", "Oldest", "Top rated", "Name", "Recently added"],
                               key=f"{prefix}_sort")

    # ── Build DB query ────────────────────────────────────────────────
    query = session.query(Media).filter(Media.media_type == fixed_media_type)

    if favorites_only:
        query = query.filter(Media.is_favorite == 1)
    if min_rating:
        query = query.filter(Media.rating >= min_rating)
    if camera_filter != "All":
        query = query.filter(Media.camera_model == camera_filter)
    if face_filter != "All":
        query = query.filter(Media.id.in_(
            session.query(FaceLink.media_id).filter(FaceLink.person_label == face_filter)))
    if location_filter != "All":
        query = query.filter(Media.location_str == location_filter)
    if year_filter != "All":
        query = query.filter(extract('year', Media.date_taken) == int(year_filter))
    if month_filter != "All":
        query = query.filter(extract('month', Media.date_taken) == month_names.index(month_filter))
    if text_filter.strip():
        like = f"%{text_filter.strip()}%"
        query = query.filter(
            Media.filename.ilike(like) | Media.description.ilike(like) | Media.tags.ilike(like)
        )

    order = {
        "Newest": (Media.date_taken.is_(None), Media.date_taken.desc(), Media.id.desc()),
        "Oldest": (Media.date_taken.is_(None), Media.date_taken.asc(), Media.id.asc()),
        "Top rated": (Media.rating.desc(), Media.date_taken.desc()),
        "Name": (Media.filename.asc(),),
        "Recently added": (Media.id.desc(),),
    }[sort_by]

    threshold = st.session_state.get("sem_threshold", SEMANTIC_THRESHOLD)

    # ── Semantic search or standard listing ───────────────────────────
    results = None
    if search_q.strip() and sem_engine:
        try:
            with st.spinner("Searching…"):
                q_emb = _text_embedding(search_q.strip())
                allowed = [r[0] for r in query.with_entities(Media.id)]
                hits = get_embedding_index().search(session, q_emb, threshold, allowed)
            results = [mid for mid, _ in hits]
            total_results = len(results)
            if not total_results and allowed:
                n_emb = session.query(func.count(SemanticEmbedding.id)).scalar() or 0
                if n_emb == 0:
                    st.info("Search index is still being built — check the sidebar for progress.")
        except Exception as exc:
            log.error("Semantic search failed: %s", exc)
            st.error("Semantic search failed — see the log. Showing filtered results instead.")
            results, total_results = None, query.count()
    elif search_q.strip() and not sem_engine:
        st.warning("Semantic engine unavailable — showing unranked results.")
        total_results = query.count()
    else:
        total_results = query.count()

    # ── Pagination ────────────────────────────────────────────────────
    page_key = f"{prefix}_page"
    if page_key not in st.session_state:
        st.session_state[page_key] = 0
    total_pages = max(1, (total_results + PAGE_SIZE - 1) // PAGE_SIZE)
    st.session_state[page_key] = max(0, min(st.session_state[page_key], total_pages - 1))

    hcol, _, prev_col, pg_col, next_col = st.columns([4, 1, 1, 1, 1])
    with hcol:
        st.subheader(f"{total_results} items found")
    with prev_col:
        if st.button("◀", disabled=st.session_state[page_key] == 0,
                     width="stretch", key=f"{prefix}_prev"):
            st.session_state[page_key] -= 1
            st.rerun()
    with pg_col:
        st.markdown(
            f"<div style='text-align:center;padding-top:8px;'>"
            f"<b>{st.session_state[page_key]+1}</b> / {total_pages}</div>",
            unsafe_allow_html=True,
        )
    with next_col:
        if st.button("▶", disabled=st.session_state[page_key] >= total_pages - 1,
                     width="stretch", key=f"{prefix}_next"):
            st.session_state[page_key] += 1
            st.rerun()

    offset = st.session_state[page_key] * PAGE_SIZE
    if results is not None:
        page_ids = results[offset:offset + PAGE_SIZE]
        by_id = {m.id: m for m in session.query(Media).filter(Media.id.in_(page_ids))} if page_ids else {}
        page_results = [by_id[i] for i in page_ids if i in by_id]
    else:
        page_results = query.order_by(*order).offset(offset).limit(PAGE_SIZE).all()

    if not page_results:
        st.info("No media found. Try adjusting filters.")
        return

    # ── Grid ──────────────────────────────────────────────────────────
    cols = st.columns(4)
    for idx, media in enumerate(page_results):
        col = cols[idx % 4]
        with col:
            try:
                _show_image(media)
                date_str   = media.date_taken.strftime("%d %b %Y") if media.date_taken else "No date"
                people     = [p for p in _people_of(media) if p != "Unknown"]
                caption    = f"**{media.filename}**\n📅 {date_str}"
                if media.rating:
                    caption += f" · {'⭐' * int(media.rating)}"
                if media.location_str and media.location_str != "Unknown_Location":
                    caption += f" · 📍 {media.location_str.replace('_', ', ')}"
                if people:
                    caption += f"\n👤 {', '.join(people)}"
                if media.filesize_bytes:
                    caption += f" · 💾 {format_size(media.filesize_bytes)}"
                tags = _get_tags(media)
                if tags:
                    caption += f"\n🏷️ {', '.join(tags[:5])}"
                if media.description:
                    caption += f"\n📝 {media.description[:80]}{'…' if len(media.description) > 80 else ''}"
                st.caption(caption)

                b1, b2 = st.columns(2)
                is_fav = bool(media.is_favorite)
                if b1.button("⭐" if is_fav else "☆", key=f"{prefix}_fav_{media.id}",
                             width="stretch", help="Toggle favorite"):
                    media.is_favorite = 0 if is_fav else 1
                    try:
                        session.commit()
                    except Exception:
                        session.rollback()
                    st.rerun()
                if b2.button("🔍", key=f"{prefix}_view_{media.id}", width="stretch",
                             help="View full size and details"):
                    _viewer(media.id)
            except Exception as exc:
                log.debug("Grid render failed for %s: %s", media.id, exc)
                st.write(f"⚠️ {media.filename}")

    # ── Bulk actions ──────────────────────────────────────────────────
    st.markdown("---")
    with st.expander("☑️ Bulk actions — tag, rate, add to album, or remove files"):
        file_map = {f"{m.filename} (ID:{m.id})": m.id for m in page_results}
        sel_all = st.checkbox("Select every item on this page", key=f"{prefix}_bulk_all")
        selected_labels = list(file_map) if sel_all else st.multiselect(
            "Select files:", list(file_map.keys()), key=f"{prefix}_bulk_sel")
        bc1, bc2, bc3 = st.columns(3)
        with bc1:
            bulk_person = st.text_input("👤 Add person:", key=f"{prefix}_bulk_person", placeholder="e.g. Mom")
            bulk_kw = st.text_input("🏷️ Add keywords (comma-separated):", key=f"{prefix}_bulk_kw",
                                    placeholder="holiday, beach")
        with bc2:
            bulk_loc = st.text_input("📍 Set location:", key=f"{prefix}_bulk_loc", placeholder="e.g. Paris_FR")
            bulk_rating = st.selectbox("⭐ Set rating:", ["(unchanged)", 0, 1, 2, 3, 4, 5],
                                       key=f"{prefix}_bulk_rate")
        with bc3:
            bulk_desc = st.text_input("📝 Set description:", key=f"{prefix}_bulk_desc", placeholder="e.g. Summer trip")
            albums = _cached_albums()
            album_opts = {"(none)": None, **{name: aid for aid, name in albums}, "➕ New album…": "new"}
            bulk_album = st.selectbox("📚 Add to album:", list(album_opts), key=f"{prefix}_bulk_album")
            new_album_name = ""
            if album_opts[bulk_album] == "new":
                new_album_name = st.text_input("New album name:", key=f"{prefix}_bulk_newalbum")

        if st.button("Apply to Selected", type="primary", key=f"{prefix}_bulk_apply"):
            ids = [file_map[lbl] for lbl in selected_labels]
            keywords = [k.strip() for k in bulk_kw.split(",") if k.strip()]
            any_change = any([bulk_person.strip(), bulk_loc.strip(), bulk_desc.strip(), keywords,
                              bulk_rating != "(unchanged)", album_opts[bulk_album] is not None])
            if not ids:
                st.warning("Select at least one file.")
            elif not any_change:
                st.warning("Enter at least one value to apply.")
            else:
                try:
                    album_id = album_opts[bulk_album]
                    if album_id == "new":
                        if not new_album_name.strip():
                            raise ValueError("Enter a name for the new album.")
                        existing = session.query(Album).filter_by(name=new_album_name.strip()).first()
                        if existing:
                            album_id = existing.id
                        else:
                            alb = Album(name=new_album_name.strip(), album_type='custom', created_at=datetime.now())
                            session.add(alb)
                            session.flush()
                            album_id = alb.id
                    in_album = set()
                    if album_id:
                        in_album = {r[0] for r in session.query(AlbumMedia.media_id).filter_by(album_id=album_id)}
                    for mid in ids:
                        m = session.get(Media, mid)
                        if not m:
                            continue
                        if bulk_loc.strip():
                            m.location_str = bulk_loc.strip()
                        if bulk_desc.strip():
                            m.description = bulk_desc.strip()
                        if bulk_rating != "(unchanged)":
                            m.rating = int(bulk_rating)
                        if keywords:
                            _set_tags(m, _get_tags(m) + keywords)
                        if bulk_person.strip() and bulk_person.strip() not in _people_of(m):
                            session.add(FaceLink(media_id=mid, person_label=bulk_person.strip()))
                        if album_id and mid not in in_album:
                            session.add(AlbumMedia(album_id=album_id, media_id=mid))
                    session.commit()
                    _write_audit(session, "bulk_edit",
                                 f"{len(ids)} files | person={bulk_person!r} loc={bulk_loc!r} "
                                 f"kw={keywords} rating={bulk_rating} album={album_id}")
                    st.cache_data.clear()
                    st.success(f"✅ Updated {len(ids)} files.")
                    st.rerun()
                except Exception as exc:
                    session.rollback()
                    st.error(f"Bulk update failed: {exc}")

        st.divider()
        rc1, rc2 = st.columns(2)
        with rc1:
            if st.button("Remove selected from library", key=f"{prefix}_bulk_unindex",
                         help="Forget these items. Files on disk are not touched."):
                n = sum(scanner.delete_media_record(file_map[l], delete_file=False) for l in selected_labels)
                _write_audit(session, "remove_from_library", f"{n} items")
                st.cache_data.clear()
                st.rerun()
        with rc2:
            confirm_trash = st.checkbox("Also send the files to the Recycle Bin",
                                        key=f"{prefix}_bulk_trash_ok")
            if st.button("🗑️ Move selected to Recycle Bin", key=f"{prefix}_bulk_trash",
                         disabled=not (confirm_trash and selected_labels)):
                n = sum(scanner.delete_media_record(file_map[l], delete_file=True) for l in selected_labels)
                _write_audit(session, "trash", f"{n} files sent to Recycle Bin")
                st.cache_data.clear()
                st.success(f"Moved {n} file(s) to the Recycle Bin.")
                st.rerun()

    # ── Detail editor ─────────────────────────────────────────────────
    st.markdown("---")
    st.subheader("✏️ Edit File Details")
    st.caption("Saved to the library and written to an XMP sidecar (Lightroom/digiKam compatible).")

    file_options = {f"{m.filename} (ID:{m.id})": m.id for m in page_results}
    selected_label = st.selectbox("Select file:", list(file_options.keys()), key=f"{prefix}_edit_sel")
    selected_id = file_options[selected_label]
    edit_media = session.get(Media, selected_id)

    if not edit_media:
        st.warning("Could not load selected file.")
        return

    ecol1, ecol2 = st.columns([1, 2])
    with ecol1:
        _show_image(edit_media)
        st.caption(f"📄 `{edit_media.filepath}`")
        if not os.path.exists(edit_media.filepath):
            st.error("⚠️ File not found on disk.")

    with ecol2:
        current_faces = _people_of(edit_media)
        new_people = st.text_input(
            "👤 People (comma-separated):",
            value=", ".join(current_faces),
            key=f"{prefix}_ep_{selected_id}",
            placeholder="Mom, Dad, Alex",
        )
        new_keywords = st.text_input(
            "🏷️ Keywords (comma-separated):",
            value=", ".join(_get_tags(edit_media)),
            key=f"{prefix}_ekw_{selected_id}",
            placeholder="holiday, beach, sunset",
        )
        new_location = st.text_input(
            "📍 Location:",
            value=edit_media.location_str or "",
            key=f"{prefix}_el_{selected_id}",
            placeholder="Paris_FR",
        )
        dcol, tcol = st.columns(2)
        orig_dt = edit_media.date_taken
        has_date = dcol.checkbox("Has a date", value=orig_dt is not None, key=f"{prefix}_ehd_{selected_id}")
        new_date = dcol.date_input("📅 Date Taken:", value=(orig_dt or datetime.now()).date(),
                                   key=f"{prefix}_ed_{selected_id}", disabled=not has_date,
                                   min_value=date(1826, 1, 1), max_value=date.today())
        new_time = tcol.time_input("🕒 Time:", value=(orig_dt or datetime.now().replace(hour=12, minute=0)).time(),
                                   key=f"{prefix}_et_{selected_id}", disabled=not has_date, step=60)
        new_desc = st.text_area(
            "📝 Description / Notes:",
            value=edit_media.description or "",
            key=f"{prefix}_edesc_{selected_id}",
            placeholder="Birthday party at the beach…",
            height=80,
        )
        rcol, fcol = st.columns(2)
        with rcol:
            new_rating = st.slider("⭐ Rating", 0, 5,
                                   value=int(edit_media.rating or 0),
                                   key=f"{prefix}_erate_{selected_id}")
        with fcol:
            new_fav = st.checkbox("❤️ Favorite",
                                  value=bool(edit_media.is_favorite),
                                  key=f"{prefix}_efav_{selected_id}")

        if st.button("💾 Save Changes & Update XMP", key=f"{prefix}_save_{selected_id}", type="primary"):
            try:
                if not has_date:
                    edit_media.date_taken = None
                else:
                    candidate = datetime.combine(new_date, new_time)
                    # Keep seconds of the original timestamp when nothing changed.
                    if not (orig_dt and orig_dt.replace(second=0, microsecond=0) == candidate):
                        edit_media.date_taken = candidate
                edit_media.location_str = new_location.strip() or "Unknown_Location"
                edit_media.description  = new_desc.strip() or None
                edit_media.rating       = int(new_rating)
                edit_media.is_favorite  = 1 if new_fav else 0
                _set_tags(edit_media, new_keywords.split(","))
                _set_people(session, edit_media, new_people.split(","))
                session.commit()
                session.refresh(edit_media)

                xmp = _write_sidecar(edit_media) if os.path.exists(edit_media.filepath) else None
                _write_audit(session, "edit", f"media_id={edit_media.id} file={edit_media.filename}")
                st.cache_data.clear()
                st.success(f"✅ Saved!{f' XMP written to `{xmp}`' if xmp else ''}")
                st.rerun()
            except Exception as exc:
                session.rollback()
                log.error("Edit save failed id=%d: %s", edit_media.id, exc)
                st.error(f"Save failed: {exc}")


# ── Import form ───────────────────────────────────────────────────────
def render_import_form(prefix, target_media_type_filter):
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Locations")
        source_dir_raw = st.text_input(
            "Source Directory:", placeholder="C:\\Users\\Name\\Pictures", key=f"{prefix}_src"
        )
        dest_dir_raw = st.text_input(
            "Destination Directory:", placeholder="C:\\Users\\Name\\Sorted (leave blank to index in-place)",
            key=f"{prefix}_dest"
        )
        st.subheader("Processing")
        dedupe      = st.checkbox("🔍 Skip exact duplicates (content hash)", value=True, key=f"{prefix}_dedupe",
                                  help="Files byte-identical to one already in the library are not imported again. "
                                       "Near-duplicates are reviewed in Maintenance → Duplicate Review.")
        do_semantic = st.checkbox("🧠 Semantic Analysis (CLIP)", value=True, key=f"{prefix}_sem")
        write_xmp   = st.checkbox("🗂️ Write XMP sidecars next to files", value=WRITE_XMP_ON_IMPORT,
                                  key=f"{prefix}_xmp",
                                  help="Creates <file>.xmp alongside each imported file (Lightroom-compatible).")
    with col2:
        st.subheader("Sorting Rules")
        do_date     = st.checkbox("📅 Date Folders",     value=True, key=f"{prefix}_date")
        do_location = st.checkbox("📍 Location Folders", value=True, key=f"{prefix}_loc")
        do_faces    = st.checkbox("👤 Face Folders",     value=True, key=f"{prefix}_face")
        st.subheader("Recovery")
        recovery_mode = st.checkbox("🐛 Recovery Mode (chunk-read corrupted drives)", value=False, key=f"{prefix}_rec")
        deep_scan     = st.checkbox("🕵️ Deep Scan (magic-byte type detection)",       value=False, key=f"{prefix}_deep")
        action = st.radio("File Action:", ['copy', 'move'], index=0,
                          disabled=recovery_mode or not dest_dir_raw.strip(),
                          horizontal=True, key=f"{prefix}_act",
                          help="Only used when a destination is set. 'move' renames on the same drive, "
                               "or copies → verifies → deletes across drives.")
        if action == 'move' and dest_dir_raw.strip() and not recovery_mode:
            st.warning("Move mode relocates your originals into the destination folder.")

    if st.button("🚀 Run Scan & Sort", type="primary", key=f"{prefix}_btn"):
        actual_action = 'copy' if recovery_mode else action
        src, err = _validate_dir_input(source_dir_raw, "Source directory")
        if err:
            st.error(err)
            return

        dest = os.path.realpath(os.path.abspath(dest_dir_raw.strip())) if dest_dir_raw.strip() else ""

        st.info("Scanning…")
        pbar  = st.progress(0.0)
        stext = st.empty()

        def _upd(p, m):
            pbar.progress(min(float(p), 1.0))
            stext.text(m)

        res = scanner.scan_directory(
            src, dest_dir=dest,
            do_date=do_date, do_location=do_location, do_faces=do_faces,
            action=actual_action, recovery_mode=recovery_mode,
            deduplicate=dedupe, process_semantic=do_semantic,
            semantic_engine=sem_engine, progress_callback=_upd,
            deep_scan=deep_scan, target_media_type=target_media_type_filter,
            write_xmp=write_xmp,
        )
        st.cache_data.clear()

        _s = SessionLocal()
        _write_audit(_s, "scan", json.dumps({
            "source": src, "added": res.get("added", 0),
            "skipped": res.get("skipped", 0), "errors": res.get("errors", 0),
        }))
        _s.close()

        if res["status"] == "error":
            st.error(res["message"])
        elif res["status"] == "partial":
            st.warning(res["message"])
        else:
            st.success(res["message"])


# ── Analytics ─────────────────────────────────────────────────────────
def render_analytics():
    st.title("📊 Analytics")

    if total_media == 0:
        st.info("Import some media to see analytics.")
        return

    s = SessionLocal()
    try:
        # ── Row 1: top-level KPIs ─────────────────────────────────────
        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Total Files",   total_media)
        k2.metric("Photos",        total_photos)
        k3.metric("Videos",        total_videos)
        k4.metric("People",        total_people)
        k5.metric("Library Size",  format_size(total_bytes))

        st.markdown("---")

        # ── Row 2: media by year + location breakdown ─────────────────
        left, right = st.columns(2)

        with left:
            st.subheader("📅 Media by Year")
            year_rows = (
                s.query(extract('year', Media.date_taken).label('yr'), func.count(Media.id).label('cnt'))
                 .filter(Media.date_taken.isnot(None))
                 .group_by('yr').order_by('yr').all()
            )
            if year_rows:
                df_yr = pd.DataFrame(year_rows, columns=["Year", "Count"])
                df_yr["Year"] = df_yr["Year"].astype(int).astype(str)
                chart = (
                    alt.Chart(df_yr)
                    .mark_bar(color="#1a508b")
                    .encode(
                        x=alt.X("Year:O", sort=None, axis=alt.Axis(labelAngle=-45)),
                        y=alt.Y("Count:Q"),
                        tooltip=["Year", "Count"],
                    )
                    .properties(height=280)
                )
                st.altair_chart(chart, width="stretch")
            else:
                st.caption("No date data available.")

        with right:
            st.subheader("📍 Top 15 Locations")
            loc_rows = (
                s.query(Media.location_str, func.count(Media.id).label('cnt'))
                 .filter(Media.location_str.isnot(None), Media.location_str != "Unknown_Location")
                 .group_by(Media.location_str)
                 .order_by(func.count(Media.id).desc())
                 .limit(15).all()
            )
            if loc_rows:
                df_loc = pd.DataFrame(loc_rows, columns=["Location", "Count"])
                chart = (
                    alt.Chart(df_loc)
                    .mark_bar(color="#0f3460")
                    .encode(
                        x=alt.X("Count:Q"),
                        y=alt.Y("Location:N", sort="-x"),
                        tooltip=["Location", "Count"],
                    )
                    .properties(height=280)
                )
                st.altair_chart(chart, width="stretch")
            else:
                st.caption("No location data available.")

        # ── Row 3: people + monthly heatmap ──────────────────────────
        left2, right2 = st.columns(2)

        with left2:
            st.subheader("👤 Top 20 People")
            ppl_rows = (
                s.query(FaceLink.person_label, func.count(FaceLink.id).label('cnt'))
                 .group_by(FaceLink.person_label)
                 .order_by(func.count(FaceLink.id).desc())
                 .limit(20).all()
            )
            if ppl_rows:
                df_ppl = pd.DataFrame(ppl_rows, columns=["Person", "Appearances"])
                chart = (
                    alt.Chart(df_ppl)
                    .mark_bar(color="#1a4080")
                    .encode(
                        x=alt.X("Appearances:Q"),
                        y=alt.Y("Person:N", sort="-x"),
                        tooltip=["Person", "Appearances"],
                    )
                    .properties(height=340)
                )
                st.altair_chart(chart, width="stretch")
            else:
                st.caption("No face data available.")

        with right2:
            st.subheader("📆 Photos per Month (all years)")
            mon_rows = (
                s.query(
                    extract('year',  Media.date_taken).label('yr'),
                    extract('month', Media.date_taken).label('mo'),
                    func.count(Media.id).label('cnt'),
                )
                .filter(Media.date_taken.isnot(None))
                .group_by('yr', 'mo').all()
            )
            if mon_rows:
                month_abbr = ["", "Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
                df_mon = pd.DataFrame(mon_rows, columns=["Year","Month","Count"])
                df_mon["Year"]  = df_mon["Year"].astype(int).astype(str)
                df_mon["Month"] = df_mon["Month"].astype(int).apply(lambda x: month_abbr[x])
                chart = (
                    alt.Chart(df_mon)
                    .mark_rect()
                    .encode(
                        x=alt.X("Month:O", sort=month_abbr[1:]),
                        y=alt.Y("Year:O",  sort="descending"),
                        color=alt.Color("Count:Q", scale=alt.Scale(scheme="blues")),
                        tooltip=["Year", "Month", "Count"],
                    )
                    .properties(height=340)
                )
                st.altair_chart(chart, width="stretch")
            else:
                st.caption("No date data available.")

        # ── Row 4: storage by year ────────────────────────────────────
        st.subheader("💾 Storage by Year (GB)")
        size_rows = (
            s.query(
                extract('year', Media.date_taken).label('yr'),
                func.sum(Media.filesize_bytes).label('total_bytes'),
            )
            .filter(Media.date_taken.isnot(None), Media.filesize_bytes.isnot(None))
            .group_by('yr').order_by('yr').all()
        )
        if size_rows:
            df_size = pd.DataFrame(size_rows, columns=["Year", "Bytes"])
            df_size["Year"] = df_size["Year"].astype(int).astype(str)
            df_size["GB"]   = (df_size["Bytes"] / 1024**3).round(2)
            chart = (
                alt.Chart(df_size)
                .mark_area(line={"color": "#1a508b"}, color=alt.Gradient(
                    gradient="linear",
                    stops=[alt.GradientStop(color="#1a508b", offset=0),
                           alt.GradientStop(color="#0a1628", offset=1)],
                    x1=1, x2=1, y1=1, y2=0,
                ))
                .encode(
                    x=alt.X("Year:O", sort=None, axis=alt.Axis(labelAngle=-45)),
                    y=alt.Y("GB:Q"),
                    tooltip=["Year", alt.Tooltip("GB:Q", format=".2f")],
                )
                .properties(height=220)
            )
            st.altair_chart(chart, width="stretch")

        # ── Raw export ────────────────────────────────────────────────
        st.markdown("---")
        col_a, col_b = st.columns(2)
        with col_a:
            if st.button("📋 Load Full Table"):
                all_m = s.query(Media).all()
                rows  = [{
                    "ID": m.id, "Filename": m.filename, "Type": m.media_type,
                    "Size": format_size(m.filesize_bytes),
                    "Date": m.date_taken.strftime("%Y-%m-%d") if m.date_taken else "",
                    "Location": m.location_str or "",
                    "People": ", ".join(f.person_label for f in m.faces),
                    "Description": m.description or "",
                    "Filepath": m.filepath,
                } for m in all_m]
                st.dataframe(pd.DataFrame(rows), width="stretch")
        with col_b:
            if st.button("⬇️ Export CSV"):
                all_m = s.query(Media).all()
                rows  = [{
                    "ID": m.id, "Filename": m.filename, "Type": m.media_type,
                    "Size_Bytes": m.filesize_bytes or 0,
                    "Date": m.date_taken.strftime("%Y-%m-%d") if m.date_taken else "",
                    "Location": m.location_str or "",
                    "People": ", ".join(f.person_label for f in m.faces),
                    "Description": m.description or "",
                    "Filepath": m.filepath,
                } for m in all_m]
                csv = pd.DataFrame(rows).to_csv(index=False).encode("utf-8")
                st.download_button("📥 Download library.csv", csv, "library.csv", "text/csv")

    finally:
        s.close()


# ── Maintenance ───────────────────────────────────────────────────────
def render_maintenance():
    st.title("🔧 Maintenance")

    # ── Privacy Export (strip EXIF/GPS) ───────────────────────────────
    with st.expander("🛡️ Privacy Export — strip EXIF/GPS before sharing"):
        st.caption(
            "Export copies with all location, camera, and timestamp metadata "
            "removed. Originals are never modified. Photos are re-encoded "
            "(HEIC/RAW become JPEG); videos are skipped because their embedded "
            "GPS can't be removed here."
        )
        s = SessionLocal()
        try:
            scope = st.radio("What to export:",
                             ["⭐ Favorites only", "📸 All photos"],
                             key="priv_scope", horizontal=True)
            q = s.query(Media.id).filter(Media.media_type == "photo")
            if scope.startswith("⭐"):
                q = q.filter(Media.is_favorite == 1)
            ids = [r[0] for r in q.all()]
            st.caption(f"{len(ids)} file(s) match.")
            dest = st.text_input("📂 Export destination folder:",
                                 placeholder="C:\\Users\\Name\\SafeToShare",
                                 key="priv_dest")
            if st.button("🛡️ Export stripped copies", type="primary",
                         key="priv_go", disabled=not ids):
                resolved, err = _validate_dir_input(dest, "Destination")
                if err:
                    st.error(err)
                else:
                    bar = st.progress(0.0, text="Starting…")
                    res = scanner.export_privacy_copies(
                        ids, resolved,
                        progress_callback=lambda p, m: bar.progress(min(p, 1.0), text=m),
                    )
                    bar.empty()
                    msg = (f"✅ {res['stripped']} photo(s) exported without metadata → {res['dest']}")
                    (st.warning if res['failed'] else st.success)(
                        msg + (f" · {res['failed']} could not be processed and were NOT exported."
                               if res['failed'] else ""))
                    _write_audit(s, "privacy_export",
                                 f"{res['stripped']} stripped to {res['dest']}")
        finally:
            s.close()

    # ── 0. Auto-Import Watcher ────────────────────────────────────────
    with st.expander("👁 Auto-Import Watcher", expanded=True):
        st.markdown(
            "Watch a folder for new photos/videos. "
            "Any file dropped there is automatically scanned, embedded, and indexed — "
            f"no manual import needed. Triggers **{__import__('config').WATCHER_DEBOUNCE_SECONDS}s** "
            "after the last file appears (lets burst copies finish)."
        )
        ws = _watcher.get_watcher_status()

        if not ws["running"]:
            watch_input = st.text_input(
                "📂 Folder to watch:",
                placeholder="C:\\Users\\Name\\Pictures\\Inbox",
                key="watcher_folder_input",
            )
            if st.button("▶ Start Watcher", type="primary", key="watcher_start"):
                folder, err = _validate_dir_input(watch_input, "Watch folder")
                if err:
                    st.error(err)
                else:
                    ok = _watcher.start_watcher(folder, sem_engine)
                    if ok:
                        st.success(f"✅ Watching `{folder}` — drop files there to auto-import.")
                        _s = SessionLocal()
                        _write_audit(_s, "watcher_start", folder)
                        _s.close()
                        st.rerun()
                    else:
                        st.error("Could not start watcher — check the log.")
        else:
            st.success(f"**Active** — watching `{ws['watch_folder']}`")
            if ws["scanning"]:
                st.info("⚙️ Scan in progress…")
            if ws["last_scan"]:
                res = ws["last_result"] or {}
                st.caption(
                    f"Last scan: `{ws['last_scan'].strftime('%Y-%m-%d %H:%M:%S')}` — "
                    f"{res.get('message', '')}"
                )
            c1, c2, c3 = st.columns(3)
            c1.metric("Files Added",   ws["total_added"])
            c2.metric("Duplicates",    ws["total_skipped"])
            c3.metric("Errors", (ws["last_result"] or {}).get("errors", 0))
            if ws["error"]:
                st.error(f"Last error: {ws['error']}")
            if st.button("⏹ Stop Watcher", key="watcher_stop"):
                _watcher.stop_watcher()
                _s = SessionLocal()
                _write_audit(_s, "watcher_stop", ws["watch_folder"])
                _s.close()
                st.rerun()

    # ── 1. Duplicate Review ───────────────────────────────────────────
    with st.expander("🔍 Duplicate Photo Review"):
        st.markdown(
            "Finds near-duplicate photos using **perceptual hash** similarity. "
            "Side-by-side viewer lets you keep one and remove the other."
        )
        dup_col1, dup_col2 = st.columns([2, 1])
        with dup_col2:
            dup_threshold = st.slider("pHash distance threshold", 1, 20,
                                      value=8, key="dup_threshold",
                                      help="Lower = only near-identical. Higher = more matches.")
        with dup_col1:
            if st.button("🔎 Scan for Duplicates", key="dup_scan"):
                with st.spinner("Comparing perceptual hashes…"):
                    groups = scanner.find_duplicate_groups(threshold=dup_threshold)
                st.session_state["dup_groups"]  = groups
                st.session_state["dup_group_idx"] = 0

        groups = st.session_state.get("dup_groups")
        if groups is not None:
            if not groups:
                st.success("✅ No duplicates found at this threshold.")
            else:
                gidx  = st.session_state.get("dup_group_idx", 0)
                total_groups = len(groups)
                st.info(f"Found **{total_groups} duplicate groups**.")

                nav1, nav2, nav3 = st.columns([1, 2, 1])
                with nav1:
                    if st.button("◀ Prev group", key="dup_prev", disabled=gidx == 0):
                        st.session_state["dup_group_idx"] -= 1
                        st.rerun()
                with nav2:
                    st.markdown(f"<div style='text-align:center;padding-top:8px;'>"
                                f"Group <b>{gidx+1}</b> of {total_groups}</div>",
                                unsafe_allow_html=True)
                with nav3:
                    if st.button("Next group ▶", key="dup_next", disabled=gidx >= total_groups - 1):
                        st.session_state["dup_group_idx"] += 1
                        st.rerun()

                group = groups[gidx]
                trash_files = st.toggle("Removing also sends the file to the Recycle Bin",
                                        value=False, key="dup_trash_files")
                dcols = st.columns(min(len(group), 4))
                for ci, item in enumerate(group[:4]):
                    with dcols[ci]:
                        thumb = _thumb(item["id"])
                        try:
                            st.image(thumb if os.path.exists(thumb) else item["filepath"],
                                     width="stretch")
                        except Exception:
                            st.write("⚠️ Preview unavailable")
                        size_str = format_size(item["size"])
                        date_str = item["date"].strftime("%Y-%m-%d %H:%M") if item["date"] else "No date"
                        badge = "🏆 Suggested keep · " if ci == 0 else ""
                        exact = " · identical bytes" if item.get("exact") else ""
                        st.caption(f"{badge}**{item['filename']}**\n{date_str} · {size_str}{exact}\n`{item['filepath']}`")
                        if st.button("🗑️ Remove", key=f"dup_del_{item['id']}_{gidx}"):
                            ok = scanner.delete_media_record(item["id"], delete_file=trash_files)
                            if ok:
                                _s = SessionLocal()
                                _write_audit(_s, "duplicate_remove",
                                             f"{item['filepath']} trashed={trash_files}")
                                _s.close()
                                st.session_state["dup_groups"] = scanner.find_duplicate_groups(dup_threshold)
                                st.session_state["dup_group_idx"] = max(0, min(
                                    gidx, len(st.session_state["dup_groups"]) - 1))
                                st.rerun()
                            else:
                                st.error("Remove failed — see log.")
                if len(group) > 4:
                    st.caption(f"+ {len(group) - 4} more in this group")

    # ── 2. Library health check ───────────────────────────────────────
    with st.expander("🩺 Library Health Check", expanded=True):
        st.markdown("Verify every indexed file still exists on disk.")
        if st.button("Run Health Check", key="hc_run"):
            pbar  = st.progress(0.0)
            stext = st.empty()
            missing = scanner.check_library_health(
                lambda p, m: (pbar.progress(min(float(p), 1.0)), stext.text(m))
            )
            pbar.progress(1.0)
            stext.empty()
            if not missing:
                st.success(f"✅ All {total_media} files are present on disk.")
            else:
                st.error(f"⚠️ {len(missing)} missing files found.")
                df_miss = pd.DataFrame(missing)
                st.dataframe(df_miss[["id", "filename", "filepath"]], width="stretch")
                st.session_state["hc_missing"] = missing

        if "hc_missing" in st.session_state and st.session_state["hc_missing"]:
            missing = st.session_state["hc_missing"]
            st.warning(f"{len(missing)} records in DB point to missing files.")
            if st.button("🗑️ Purge Missing Records from DB", type="primary", key="hc_purge"):
                ids = [m["id"] for m in missing]
                removed = scanner.purge_missing_records(ids)
                _s = SessionLocal()
                _write_audit(_s, "purge", f"Removed {removed} missing-file records.")
                _s.close()
                del st.session_state["hc_missing"]
                st.success(f"Removed {removed} records from the database.")
                st.rerun()

    # ── 2. Rebuild thumbnails ─────────────────────────────────────────
    with st.expander("🖼️ Rebuild All Thumbnails"):
        st.markdown("Clears and regenerates every thumbnail. Useful after moving files.")
        if st.button("Rebuild Thumbnails", key="thumb_rebuild"):
            pbar  = st.progress(0.0)
            stext = st.empty()
            n = scanner.rebuild_all_thumbnails(
                lambda p, m: (pbar.progress(min(float(p), 1.0)), stext.text(m))
            )
            pbar.progress(1.0)
            stext.empty()
            st.success(f"✅ Rebuilt thumbnails for {n} files.")
            _s = SessionLocal()
            _write_audit(_s, "maintenance", f"Rebuilt {n} thumbnails.")
            _s.close()

    # ── 3. Orphan cleanup ─────────────────────────────────────────────
    with st.expander("🧹 Orphan Record Cleanup"):
        st.markdown(
            "Removes `SemanticEmbedding` and `FaceLink` rows that have no matching "
            "Media record — usually left over after manual DB edits."
        )
        if st.button("Run Orphan Cleanup", key="orphan_clean"):
            emb_del, face_del = scanner.cleanup_orphaned_records()
            if emb_del + face_del == 0:
                st.success("✅ No orphaned records found.")
            else:
                st.success(
                    f"Removed {emb_del} orphaned embeddings and {face_del} orphaned face links."
                )
            _s = SessionLocal()
            _write_audit(_s, "maintenance", f"Orphan cleanup: {emb_del} emb, {face_del} faces removed.")
            _s.close()

    # ── 4. Face merge ─────────────────────────────────────────────────
    with st.expander("🤝 Merge Face Labels"):
        st.markdown(
            "If the same person was detected under two different labels "
            "(e.g. *Person_0* and *Person_3*), merge them into one name here."
        )
        all_labels = _cached_face_labels()
        if len(all_labels) >= 2:
            mc1, mc2 = st.columns(2)
            with mc1:
                src_lbl = st.selectbox("Merge FROM (will be removed):", all_labels, key="merge_src")
            with mc2:
                tgt_opts = [l for l in all_labels if l != src_lbl]
                tgt_lbl  = st.selectbox("Merge INTO (kept):", tgt_opts, key="merge_tgt")
            if st.button("Merge", type="primary", key="merge_btn"):
                n = scanner.merge_person_labels(src_lbl, tgt_lbl)
                _s = SessionLocal()
                _write_audit(_s, "merge", f"{src_lbl!r} → {tgt_lbl!r}: {n} links updated.")
                _s.close()
                st.cache_data.clear()
                st.success(f"Merged {n} face links: '{src_lbl}' → '{tgt_lbl}'")
                st.rerun()
        else:
            st.caption("Need at least 2 person labels to merge.")

    # ── 5. Re-index missing semantics ─────────────────────────────────
    with st.expander("🔁 Backfill Missing Semantic Embeddings"):
        st.markdown(
            "Run CLIP on photos that were imported without semantic embeddings "
            "(e.g. imported before CLIP was enabled)."
        )
        s = SessionLocal()
        try:
            no_emb = (
                s.query(func.count(Media.id))
                 .filter(Media.media_type == 'photo')
                 .outerjoin(SemanticEmbedding)
                 .filter(SemanticEmbedding.id.is_(None))
                 .scalar() or 0
            )
        finally:
            s.close()

        st.info(f"{no_emb} photos are missing semantic embeddings.")
        if no_emb > 0 and sem_engine:
            if st.button("Backfill Embeddings", key="backfill_emb"):
                s2 = SessionLocal()
                try:
                    photos = (
                        s2.query(Media)
                          .filter(Media.media_type == 'photo')
                          .outerjoin(SemanticEmbedding)
                          .filter(SemanticEmbedding.id.is_(None))
                          .all()
                    )
                    total = len(photos)
                    pbar  = st.progress(0.0)
                    stext = st.empty()
                    from config import CLIP_BATCH_SIZE
                    for i in range(0, total, CLIP_BATCH_SIZE):
                        batch = photos[i:i + CLIP_BATCH_SIZE]
                        paths = [m.filepath for m in batch]
                        results = sem_engine.extract_batch_embeddings(paths, batch_size=CLIP_BATCH_SIZE)
                        for m in batch:
                            emb = results.get(m.filepath)
                            if emb:
                                s2.add(SemanticEmbedding(media_id=m.id, embedding_json=emb))
                        s2.commit()
                        done = min(i + CLIP_BATCH_SIZE, total)
                        pbar.progress(done / total)
                        stext.text(f"Processed {done}/{total}…")
                    pbar.progress(1.0)
                    stext.empty()
                    st.success(f"✅ Backfilled embeddings for {total} photos.")
                    _write_audit(s2, "backfill", f"{total} semantic embeddings added.")
                except Exception as exc:
                    s2.rollback()
                    st.error(f"Backfill failed: {exc}")
                finally:
                    s2.close()
        elif no_emb > 0 and not sem_engine:
            st.warning("Semantic engine not available — cannot backfill.")


# ── Map ──────────────────────────────────────────────────────────────
def render_map():
    st.title("🗺️ Photo Map")
    st.markdown("Every photo with GPS coordinates plotted on a world map.")

    s = SessionLocal()
    try:
        rows = s.query(Media.id, Media.filename, Media.lat, Media.lon,
                       Media.location_str, Media.date_taken).filter(
            Media.lat.isnot(None), Media.lon.isnot(None)
        ).all()
    finally:
        s.close()

    if not rows:
        st.info("No GPS-tagged photos found. Photos need EXIF GPS data to appear here.")
        st.caption("Tip: many smartphones embed GPS automatically. Camera photos may not.")
        return

    df = pd.DataFrame(rows, columns=["id", "filename", "lat", "lon", "location", "date"])
    df["date"] = df["date"].apply(lambda d: d.strftime("%Y-%m-%d") if d else "")
    df["location"] = df["location"].fillna("Unknown").str.replace("_", " · ", 1)

    st.metric("GPS-tagged photos", len(df))

    # ── Cluster map ───────────────────────────────────────────────────
    st.map(df[["lat", "lon"]], zoom=2, width="stretch")

    # ── Location table ────────────────────────────────────────────────
    st.markdown("---")
    st.subheader("📍 By Location")
    loc_counts = (
        df.groupby("location")
          .agg(photos=("id", "count"), earliest=("date", "min"), latest=("date", "max"))
          .reset_index()
          .sort_values("photos", ascending=False)
    )
    st.dataframe(loc_counts, width="stretch", hide_index=True)

    # ── Altair dot map (latitude vs longitude scatter) ────────────────
    st.markdown("---")
    st.subheader("🌍 Scatter View")
    chart = (
        alt.Chart(df)
        .mark_circle(size=40, opacity=0.6)
        .encode(
            x=alt.X("lon:Q", scale=alt.Scale(domain=[-180, 180]), title="Longitude"),
            y=alt.Y("lat:Q", scale=alt.Scale(domain=[-90,  90]),  title="Latitude"),
            color=alt.Color("location:N", legend=None),
            tooltip=["filename", "location", "date"],
        )
        .properties(height=400)
        .interactive()
    )
    st.altair_chart(chart, width="stretch")


# ── Albums ────────────────────────────────────────────────────────────
def render_albums():
    st.title("📚 Albums")

    s = SessionLocal()
    try:
        all_albums = s.query(Album).order_by(Album.album_type, Album.name).all()
    finally:
        s.close()

    # ── Generate smart albums ─────────────────────────────────────────
    with st.expander("⚙️ Generate Smart Albums", expanded=(len(all_albums) == 0)):
        st.markdown(
            "Auto-creates **event albums** (photos within 3 days + same location) "
            "and **person albums** (one per detected person with ≥ 3 appearances)."
        )
        if st.button("✨ Generate Smart Albums", type="primary", key="gen_albums"):
            pbar  = st.progress(0.0)
            stext = st.empty()
            result = scanner.create_smart_albums(
                lambda p, m: (pbar.progress(min(float(p), 1.0)), stext.text(m))
            )
            pbar.progress(1.0)
            stext.empty()
            if "error" in result:
                st.error(f"Error: {result['error']}")
            else:
                st.success(
                    f"✅ Created {result['event']} event albums "
                    f"and {result['person']} person albums."
                )
                _s = SessionLocal()
                _write_audit(_s, "albums", json.dumps(result))
                _s.close()
                st.rerun()

    with st.expander("➕ New album"):
        with st.form("new_album_form", clear_on_submit=True):
            na_name = st.text_input("Album name")
            na_desc = st.text_input("Description (optional)")
            if st.form_submit_button("Create album"):
                if not na_name.strip():
                    st.error("Enter a name.")
                else:
                    _s = SessionLocal()
                    try:
                        if _s.query(Album).filter_by(name=na_name.strip()).first():
                            st.error("An album with that name already exists.")
                        else:
                            _s.add(Album(name=na_name.strip(), album_type='custom',
                                         description=na_desc.strip() or None, created_at=datetime.now()))
                            _s.commit()
                            st.cache_data.clear()
                            st.rerun()
                    finally:
                        _s.close()
        st.caption("Add photos to albums from the gallery's **Bulk actions** panel.")

    if not all_albums:
        st.info("No albums yet — create one above or click **Generate Smart Albums**.")
        return

    # ── Filter by type ────────────────────────────────────────────────
    album_types = sorted({a.album_type for a in all_albums})
    type_filter = st.radio("Show:", ["all"] + album_types, horizontal=True, key="album_type_filter")
    filtered = all_albums if type_filter == "all" else [a for a in all_albums if a.album_type == type_filter]

    st.markdown(f"**{len(filtered)} albums**")

    # ── Album grid ────────────────────────────────────────────────────
    cols = st.columns(3)
    for idx, album in enumerate(filtered):
        col = cols[idx % 3]
        s = SessionLocal()
        try:
            count = s.query(AlbumMedia).filter_by(album_id=album.id).count()
            cover_id = album.cover_media_id
            if not cover_id:
                first_link = s.query(AlbumMedia).filter_by(album_id=album.id).first()
                cover_id = first_link.media_id if first_link else None
        finally:
            s.close()

        with col:
            if cover_id:
                thumb = os.path.join(_CACHE_DIR, f"thumb_{cover_id}.jpg")
                if os.path.exists(thumb):
                    try:
                        st.image(thumb, width="stretch")
                    except Exception:
                        pass
            st.markdown(f"**{album.name}**")
            st.caption(f"{count} photos · {album.description or ''}")

    # ── Album detail viewer ───────────────────────────────────────────
    st.markdown("---")
    st.subheader("📂 Browse Album")
    album_options = {a.name: a.id for a in filtered}
    chosen_name = st.selectbox("Select album:", list(album_options.keys()), key="album_detail_sel")
    chosen_id   = album_options[chosen_name]

    s = SessionLocal()
    try:
        links = s.query(AlbumMedia).filter_by(album_id=chosen_id).all()
        media_ids = [lk.media_id for lk in links]
        album_media = s.query(Media).filter(Media.id.in_(media_ids)).order_by(Media.date_taken).all()
    finally:
        s.close()

    st.caption(f"{len(album_media)} items in this album")
    if album_media:
        gcols = st.columns(5)
        for i, m in enumerate(album_media[:200]):
            with gcols[i % 5]:
                _show_image(m)
                st.caption(m.date_taken.strftime("%d %b %Y") if m.date_taken else m.filename)
                if st.button("✖ Remove", key=f"alb_rm_{chosen_id}_{m.id}", help="Remove from this album"):
                    _s = SessionLocal()
                    try:
                        _s.query(AlbumMedia).filter_by(album_id=chosen_id, media_id=m.id).delete()
                        _s.commit()
                    finally:
                        _s.close()
                    st.rerun()
        if len(album_media) > 200:
            st.caption(f"Showing the first 200 of {len(album_media)}.")

        with st.expander("📦 Export album as ZIP"):
            zdir = st.text_input("Save ZIP into folder:", key=f"alb_zip_dir_{chosen_id}")
            zstrip = st.checkbox("Strip location & camera metadata (photos only)", value=True,
                                 key=f"alb_zip_strip_{chosen_id}")
            if st.button("Export ZIP", key=f"alb_zip_go_{chosen_id}"):
                folder, err = _validate_dir_input(zdir, "Folder")
                if err:
                    st.error(err)
                else:
                    safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in chosen_name).strip() or "album"
                    zpath = scanner.safe_dest_path(folder, f"{safe}.zip")
                    with st.spinner("Writing ZIP…"):
                        res = scanner.export_album_zip([m.id for m in album_media], zpath, strip_metadata=zstrip)
                    st.success(f"✅ {res['added']} files written to `{res['path']}`"
                               + (f" · {res['failed']} skipped" if res['failed'] else ""))

    # ── Delete album ──────────────────────────────────────────────────
    with st.expander("🗑️ Delete this album"):
        st.caption("Removes the album record only — photos are untouched.")
        if st.button("Delete Album", key="album_delete_btn"):
            s = SessionLocal()
            try:
                s.query(Album).filter_by(id=chosen_id).delete()
                s.commit()
                st.cache_data.clear()
                st.success(f"Album '{chosen_name}' deleted.")
                st.rerun()
            except Exception as exc:
                s.rollback()
                st.error(f"Delete failed: {exc}")
            finally:
                s.close()


# ── Timeline ──────────────────────────────────────────────────────────
def render_timeline():
    st.title("🕒 Timeline")
    st.caption("Your library by date. Click a month to preview it.")
    s = SessionLocal()
    try:
        rows = (
            s.query(
                extract('year', Media.date_taken).label('y'),
                extract('month', Media.date_taken).label('m'),
                func.count(Media.id).label('n'),
            )
            .filter(Media.date_taken.isnot(None))
            .group_by('y', 'm')
            .order_by(text('y DESC'), text('m DESC'))
            .all()
        )
        if not rows:
            st.info("No dated media yet. Import photos with EXIF dates to build a timeline.")
            return

        # Bar chart of activity over time
        month_lbls = ["", "Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
        df = pd.DataFrame([
            {"period": f"{int(r.y):04d}-{int(r.m):02d}",
             "label": f"{month_lbls[int(r.m)]} {int(r.y)}",
             "count": int(r.n)} for r in rows
        ])
        chart = (
            alt.Chart(df.sort_values("period"))
            .mark_bar(color="#1a508b")
            .encode(
                x=alt.X("period:N", title="Month", sort=None),
                y=alt.Y("count:Q", title="Items"),
                tooltip=["label", "count"],
            )
            .properties(height=220)
        )
        st.altair_chart(chart, width="stretch")

        # Per-year expanders with month breakdown
        years = sorted({int(r.y) for r in rows}, reverse=True)
        for yr in years:
            yr_rows = [r for r in rows if int(r.y) == yr]
            yr_total = sum(int(r.n) for r in yr_rows)
            with st.expander(f"📅 {yr} — {yr_total} items", expanded=(yr == years[0])):
                for r in sorted(yr_rows, key=lambda x: int(x.m), reverse=True):
                    mo = int(r.m)
                    c1, c2 = st.columns([3, 1])
                    c1.markdown(f"**{month_lbls[mo]} {yr}** — {int(r.n)} items")
                    if c2.button("Preview", key=f"tl_{yr}_{mo}"):
                        st.session_state["tl_preview"] = (yr, mo)
                    if st.session_state.get("tl_preview") == (yr, mo):
                        previews = (
                            s.query(Media)
                            .filter(extract('year', Media.date_taken) == yr,
                                    extract('month', Media.date_taken) == mo)
                            .order_by(Media.date_taken.desc())
                            .limit(8).all()
                        )
                        pcols = st.columns(4)
                        for i, m in enumerate(previews):
                            tp = os.path.join(_CACHE_DIR, f"thumb_{m.id}.jpg")
                            disp = tp if os.path.exists(tp) else m.filepath
                            try:
                                pcols[i % 4].image(disp, width="stretch")
                            except Exception:
                                pcols[i % 4].caption(m.filename)
    finally:
        s.close()


# ── Main tabs ─────────────────────────────────────────────────────────
(tab_images, tab_videos, tab_import, tab_timeline, tab_analytics,
 tab_map, tab_albums, tab_maintenance) = st.tabs([
    "📸 Photos", "🎥 Videos", "🔄 Import & Sort", "🕒 Timeline", "📊 Analytics",
    "🗺️ Map", "📚 Albums", "🔧 Maintenance",
])

main_session = SessionLocal()

with tab_images:
    st.title("📸 Photos")
    with st.expander("📥 Import Photos"):
        render_import_form("img_imp", "photo")
    render_gallery("img", "photo", main_session)

with tab_videos:
    st.title("🎥 Videos")
    with st.expander("📥 Import Videos"):
        render_import_form("vid_imp", "video")
    render_gallery("vid", "video", main_session)

with tab_import:
    st.title("🔄 Bulk Import & Sort")
    st.markdown("Import all media types from a source directory and sort them on disk.")
    render_import_form("bulk_imp", None)

with tab_timeline:
    render_timeline()

with tab_map:
    render_map()

with tab_albums:
    render_albums()

with tab_analytics:
    render_analytics()

with tab_maintenance:
    render_maintenance()

main_session.close()
