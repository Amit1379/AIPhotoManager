"""
Keeping photo details true to the files.

* `classify_legacy_dates()` — libraries imported before 1.4 have no record of
  where a date came from. Dates at exactly midnight on the 1st of a month are
  what the old importer produced from folder names ("2010/Jul-cake"), so they
  are marked approximate instead of being shown as exact.
* `refresh_from_files()` — re-reads capture date, camera, lens, GPS/place and
  size from the files that are available, without touching dates the user set.
"""
import logging
import os

from database import SessionLocal, Media

log = logging.getLogger(__name__)

APPROXIMATE = {"folder"}
SOURCE_LABEL = {"exif": "camera", "video": "video file", "filename": "file name",
                "folder": "folder name (approximate)", "manual": "set by you", "legacy": "earlier import"}


def is_approximate(media):
    return (media.date_source or "") in APPROXIMATE


def format_date(media, with_time=False):
    """'14 Jul 2010' / 'Jul 2010 (approx.)' / 'No date'."""
    dt = media.date_taken
    if not dt:
        return "No date"
    if is_approximate(media):
        return dt.strftime("%b %Y") + " (approx.)"
    return dt.strftime("%d %b %Y, %H:%M" if with_time else "%d %b %Y")


def classify_legacy_dates():
    """Give pre-1.4 rows a date source. Idempotent; returns rows changed."""
    from sqlalchemy import and_, extract
    s = SessionLocal()
    try:
        base = s.query(Media).filter(Media.date_source.is_(None), Media.date_taken.isnot(None))
        midnight_first = and_(extract('day', Media.date_taken) == 1, extract('hour', Media.date_taken) == 0,
                              extract('minute', Media.date_taken) == 0, extract('second', Media.date_taken) == 0)
        n = base.filter(midnight_first).update({Media.date_source: "folder"}, synchronize_session=False)
        n += (s.query(Media).filter(Media.date_source.is_(None), Media.date_taken.isnot(None))
              .update({Media.date_source: "legacy"}, synchronize_session=False))
        s.commit()
        return n
    finally:
        s.close()


def _read(path, media_type):
    import extractors as ex
    out = {}
    if media_type == "video":
        dt = ex.extract_datetime_video(path)
        if dt:
            out.update(date_taken=dt, date_source="video")
        return out
    tags = ex.get_exif_data(path)
    dt = ex.extract_datetime(tags)
    if dt:
        out.update(date_taken=dt, date_source="exif")
    else:
        dt = ex.extract_datetime_from_filename(os.path.basename(path))
        if dt:
            out.update(date_taken=dt, date_source="filename")
    out.update({k: v for k, v in ex.extract_camera(tags).items() if v})
    gps = ex.extract_gps(tags)
    if gps:
        out["lat"], out["lon"] = gps
        out["_place"] = ex.reverse_geocode(*gps)
    try:
        with ex.open_image(path) as im:
            out["width"], out["height"] = im.size
    except Exception:
        pass
    return out


def refresh_candidates():
    s = SessionLocal()
    try:
        return [mid for mid, fp in s.query(Media.id, Media.filepath) if os.path.exists(fp)]
    finally:
        s.close()


def refresh_from_files(media_ids=None, progress_callback=None, read=None):
    """
    Re-read details from available files. A better date (camera > file name >
    folder/earlier import) replaces a worse one; dates you set are kept.
    Returns {"checked", "dates", "cameras", "places", "missing"}.
    """
    read = read or _read
    rank = {"exif": 4, "video": 4, "manual": 9, "filename": 2, "legacy": 1, "folder": 0, None: 0}
    ids = refresh_candidates() if media_ids is None else list(media_ids)
    stats = {"checked": 0, "dates": 0, "cameras": 0, "places": 0, "missing": 0}
    s = SessionLocal()
    try:
        for k, mid in enumerate(ids):
            m = s.get(Media, mid)
            if m is None:
                continue
            if not os.path.exists(m.filepath):
                stats["missing"] += 1
                continue
            try:
                info = read(m.filepath, m.media_type)
            except Exception as exc:
                log.debug("Metadata read failed for %s: %s", m.filepath, exc)
                continue
            stats["checked"] += 1
            new_dt = info.get("date_taken")
            if new_dt and rank.get(info["date_source"], 0) >= rank.get(m.date_source, 0) \
                    and m.date_source != "manual" and new_dt != m.date_taken:
                m.date_taken, m.date_source = new_dt, info["date_source"]
                stats["dates"] += 1
            if info.get("camera_model") and info.get("camera_model") != m.camera_model:
                stats["cameras"] += 1
            for col in ("camera_make", "camera_model", "lens_model", "width", "height"):
                if info.get(col):
                    setattr(m, col, info[col])
            if info.get("lat") is not None and (m.lat is None or m.lon is None):
                m.lat, m.lon = info["lat"], info["lon"]
                if info.get("_place") and (not m.location_str or m.location_str == "Unknown_Location"):
                    m.location_str = info["_place"]
                stats["places"] += 1
            try:
                m.filesize_bytes = os.path.getsize(m.filepath)
            except OSError:
                pass
            if k % 200 == 0:
                s.commit()
                if progress_callback:
                    progress_callback(k / max(len(ids), 1), f"Reading details… {k:,}/{len(ids):,}")
        s.commit()
    finally:
        s.close()
    log.info("Metadata refresh: %s", stats)
    return stats
