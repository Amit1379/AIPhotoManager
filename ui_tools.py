"""Tools page: duplicates, library health and folders, sharing, maintenance."""
import os

import pandas as pd
import streamlit as st
from sqlalchemy import func

import scanner
import backfill
import undo
import metadata
import library_roots
from app_logger import get_logger
from config import DATA_DIR
from database import (
    SessionLocal, Media, SemanticEmbedding,
)

log = get_logger(__name__)
_CACHE_DIR = os.path.join(DATA_DIR, ".cache")

from ui_common import (
    _backup, _checkpoint, _header, _invalidate, _media_ids_where, _progress, _thumb, _validate_dir_input, _write_audit, format_size, get_sem_engine,
)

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
                uid = _checkpoint("before-duplicate-remove",
                                  f"{'Move duplicate to the Recycle Bin' if trash else 'Remove duplicate'}",
                                  media_ids=[item["id"]], keep_previews=True)
                if scanner.delete_media_record(item["id"], delete_file=trash):
                    _write_audit("duplicate_remove", f"{item['filepath']} trashed={trash}")
                    st.session_state["dup_groups"] = scanner.find_duplicate_groups(thr)
                    _invalidate()
                    st.rerun()
                else:
                    undo.discard(uid)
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
                            _checkpoint("before-relocate", f"Change location of {f['path']}",
                                        media_ids=_media_ids_where(Media.root_id == f["id"]),
                                        root_ids=[f["id"]])
                            done = library_roots.relocate(f["id"], res["new"], apply=True)
                            if "error" in done:
                                st.error(done["error"])
                            else:
                                _write_audit("relocate", f"{done['old']} → {done['new']}")
                                st.session_state["flash"] = (
                                    "success", f"Reconnected {done['found']:,} files. Next: Tools → Maintenance → "
                                               "Refresh details, and People → Review → Find faces.")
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
            _checkpoint("before-purge", f"Remove {len(missing)} missing items",
                        media_ids=[m["id"] for m in missing], keep_previews=True)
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
                    _checkpoint("before-reconnect", f"Reconnect {r['matched']} files",
                                media_ids=[m["id"] for m in missing])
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


@st.cache_data(ttl=30, show_spinner=False)
def _refresh_todo():
    return metadata.refresh_candidates()


def _refresh_details_card():
    with st.container(border=True):
        st.markdown("**Refresh details from files**")
        s = SessionLocal()
        try:
            approx = s.query(func.count(Media.id)).filter(Media.date_source == "folder").scalar() or 0
        finally:
            s.close()
        ids = _refresh_todo()
        st.caption("Read capture date, camera, lens and GPS again from the files. Dates you set yourself are "
                   "kept." + (f" {approx:,} photos only have an approximate date (from a folder name)."
                              if approx else ""))
        if not ids:
            st.caption(":material/info: None of the files are available right now — reconnect the library "
                       "folder first (Tools → Library health).")
        if st.button(f"Refresh {len(ids):,} items", icon=":material/sync:", key="meta_refresh",
                     disabled=not ids):
            _checkpoint("before-refresh-details", f"Refresh details of {len(ids)} items", media_ids=ids)
            bar, txt, upd = _progress()
            res = metadata.refresh_from_files(ids, upd)
            _write_audit("refresh_details", str(res))
            _invalidate()
            st.success(f"Checked {res['checked']:,} files: {res['dates']:,} dates corrected, "
                       f"{res['cameras']:,} cameras and {res['places']:,} places added.")


def _tool_maintenance():
    _refresh_details_card()
    with st.container(border=True):
        st.markdown("**Previews**")
        st.caption("Regenerate every thumbnail, e.g. after files were edited elsewhere.")
        if st.button("Rebuild previews", icon=":material/refresh:"):
            bar, txt, upd = _progress()
            n = scanner.rebuild_all_thumbnails(upd)
            bar.empty()
            txt.empty()
            _write_audit("maintenance", f"Rebuilt {n} thumbnails.")
            skipped = getattr(scanner.rebuild_all_thumbnails, "skipped", 0)
            st.success(f"Rebuilt {n:,} previews."
                       + (f" {skipped:,} items were skipped because their original is not available; "
                          "their current previews were kept." if skipped else ""))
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
            if st.button("Index now", icon=":material/manage_search:", disabled=not missing or get_sem_engine() is None):
                backfill.restart(get_sem_engine())
                st.rerun()


def page_tools():
    _header("Tools", "Keep your library tidy and share photos safely.")
    tool = st.segmented_control("Tool", ["Duplicates", "Library health", "Share safely", "Maintenance"],
                                default="Duplicates", key="tool_sel", label_visibility="collapsed") or "Duplicates"
    {"Duplicates": _tool_duplicates, "Library health": _tool_health,
     "Share safely": _tool_privacy, "Maintenance": _tool_maintenance}[tool]()


