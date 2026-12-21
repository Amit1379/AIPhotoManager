import os
import logging
from sqlalchemy import (
    create_engine, Column, Integer, String, Float,
    ForeignKey, DateTime, Text, UniqueConstraint, event,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from sqlalchemy import text

from config import DATA_DIR

_PROJECT_DIR = DATA_DIR   # kept for backwards-compatible imports
_log = logging.getLogger(__name__)

Base = declarative_base()


class LibraryRoot(Base):
    """A top-level folder the library lives in. Media store their path relative
    to it, so moving the folder (or a drive changing letter) is a one-step fix."""
    __tablename__ = 'library_roots'

    id       = Column(Integer, primary_key=True)
    path     = Column(String,  unique=True, nullable=False)
    added_at = Column(DateTime, nullable=True)


class Media(Base):
    __tablename__ = 'media'

    id             = Column(Integer, primary_key=True)
    # Absolute path, always kept equal to <root.path>/<rel_path> when root_id is set.
    filepath       = Column(String,  unique=True, nullable=False, index=True)
    root_id        = Column(Integer, ForeignKey('library_roots.id', ondelete='SET NULL'), nullable=True, index=True)
    rel_path       = Column(String,  nullable=True)
    filename       = Column(String,  nullable=False)
    media_type     = Column(String,  nullable=False, index=True)   # 'photo' | 'video'
    phash          = Column(String,  nullable=True, index=True)
    content_hash   = Column(String,  nullable=True, index=True)  # SHA-256 of file bytes (exact dedupe)
    filesize_bytes = Column(Integer, nullable=True)

    date_taken     = Column(DateTime, nullable=True, index=True)
    location_str   = Column(String,   nullable=True, index=True)
    lat            = Column(Float,    nullable=True)   # GPS latitude  (decimal degrees)
    lon            = Column(Float,    nullable=True)   # GPS longitude (decimal degrees)
    description    = Column(Text,     nullable=True)
    tags           = Column(Text,     nullable=True)   # JSON list
    is_favorite    = Column(Integer,  nullable=True, default=0, index=True)  # 0/1 star toggle
    rating         = Column(Integer,  nullable=True, default=0)              # 0–5 stars
    camera_make    = Column(String,   nullable=True)
    camera_model   = Column(String,   nullable=True, index=True)
    lens_model     = Column(String,   nullable=True)
    width          = Column(Integer,  nullable=True)
    height         = Column(Integer,  nullable=True)
    imported_at    = Column(DateTime, nullable=True)
    # Where date_taken came from: exif | video | filename | folder | manual |
    # file-time. NULL = unknown (imported before 1.4).
    date_source    = Column(String,   nullable=True)
    # Face scan: NULL = never, 1 = from the original, 2 = from the preview only.
    faces_scanned  = Column(Integer,  nullable=True)

    faces         = relationship("FaceLink",        back_populates="media", cascade="all, delete-orphan")
    semantic_data = relationship("SemanticEmbedding", uselist=False, back_populates="media", cascade="all, delete-orphan")
    album_links   = relationship("AlbumMedia",      back_populates="media", cascade="all, delete-orphan")


class FaceLink(Base):
    __tablename__ = 'face_links'

    id           = Column(Integer, primary_key=True)
    media_id     = Column(Integer, ForeignKey('media.id', ondelete='CASCADE'), index=True)
    person_label = Column(String,  nullable=False, index=True)
    # 512-d FaceNet embedding (JSON). Lets new imports be matched against
    # people already known instead of re-clustering from scratch.
    embedding_json = Column(Text,  nullable=True)
    # Face position as [x1, y1, x2, y2], 0–1 of the upright image (NULL for
    # videos and for faces from libraries imported before 1.4).
    bbox           = Column(Text,    nullable=True)
    confirmed      = Column(Integer, nullable=False, default=0)   # 1 = checked by the user
    rejected       = Column(Text,    nullable=True)   # JSON list: people this face is NOT

    media = relationship("Media", back_populates="faces")


class SemanticEmbedding(Base):
    __tablename__ = 'semantic_embeddings'

    id             = Column(Integer, primary_key=True)
    media_id       = Column(Integer, ForeignKey('media.id', ondelete='CASCADE'), index=True)
    embedding_json = Column(Text,    nullable=False)

    media = relationship("Media", back_populates="semantic_data")


class Album(Base):
    """Named collection of media — auto-created or user-defined."""
    __tablename__ = 'albums'

    id           = Column(Integer,  primary_key=True)
    name         = Column(String,   nullable=False, unique=True)
    album_type   = Column(String,   nullable=False, default='custom')  # 'event'|'person'|'custom'
    description  = Column(Text,     nullable=True)
    cover_media_id = Column(Integer, ForeignKey('media.id', ondelete='SET NULL'), nullable=True)
    created_at   = Column(DateTime, nullable=True)

    items        = relationship("AlbumMedia", back_populates="album", cascade="all, delete-orphan")


class AlbumMedia(Base):
    """Many-to-many join between Album and Media."""
    __tablename__ = 'album_media'
    __table_args__ = (UniqueConstraint('album_id', 'media_id'),)

    id       = Column(Integer, primary_key=True)
    album_id = Column(Integer, ForeignKey('albums.id',  ondelete='CASCADE'), index=True)
    media_id = Column(Integer, ForeignKey('media.id',   ondelete='CASCADE'), index=True)

    album = relationship("Album", back_populates="items")
    media = relationship("Media", back_populates="album_links")


class UndoAction(Base):
    """One reversible change: a snapshot of the rows it touched (see undo.py)."""
    __tablename__ = 'undo_actions'

    id         = Column(Integer, primary_key=True)
    created_at = Column(DateTime, nullable=False)
    label      = Column(String,   nullable=False)
    payload    = Column(Text,     nullable=False)
    undone     = Column(Integer,  nullable=False, default=0)


class AuditLog(Base):
    __tablename__ = 'audit_log'

    id        = Column(Integer,  primary_key=True)
    timestamp = Column(DateTime, nullable=False)
    operation = Column(String,   nullable=False)
    detail    = Column(Text,     nullable=True)


# ── Engine ────────────────────────────────────────────────────────────
_DB_PATH = os.path.join(_PROJECT_DIR, 'library.db')
engine = create_engine(
    f'sqlite:///{_DB_PATH}',
    connect_args={'check_same_thread': False, 'timeout': 30},
    pool_size=5,
    max_overflow=10,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _apply_pragmas(dbapi_conn, _record):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA cache_size=-65536")
    cur.execute("PRAGMA temp_store=MEMORY")
    cur.execute("PRAGMA mmap_size=268435456")
    # Enforce ON DELETE CASCADE so bulk deletes never leave orphans behind.
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


event.listen(engine, "connect", _apply_pragmas)


def init_db():
    Base.metadata.create_all(engine)
    _migrate_schema()
    try:
        library_roots.assign_unrooted()   # imported at the bottom of this module
    except Exception as exc:
        _log.warning("Library folder migration failed: %s", exc)
    try:
        metadata.classify_legacy_dates()
    except Exception as exc:
        _log.warning("Date source migration failed: %s", exc)


def _migrate_schema():
    """Idempotently add columns / tables that may be missing in older DB files."""
    col_migrations = [
        ("media", "filesize_bytes", "INTEGER"),
        ("media", "description",    "TEXT"),
        ("media", "tags",           "TEXT"),
        ("media", "lat",            "REAL"),
        ("media", "lon",            "REAL"),
        ("media", "is_favorite",    "INTEGER"),
        ("media", "rating",         "INTEGER"),
        ("media", "content_hash",   "TEXT"),
        ("media", "camera_make",    "TEXT"),
        ("media", "camera_model",   "TEXT"),
        ("media", "lens_model",     "TEXT"),
        ("media", "width",          "INTEGER"),
        ("media", "height",         "INTEGER"),
        ("media", "imported_at",    "DATETIME"),
        ("face_links", "embedding_json", "TEXT"),
        ("media", "root_id",        "INTEGER REFERENCES library_roots(id) ON DELETE SET NULL"),
        ("media", "rel_path",       "TEXT"),
        ("face_links", "bbox",      "TEXT"),
        ("face_links", "confirmed", "INTEGER NOT NULL DEFAULT 0"),
        ("face_links", "rejected",  "TEXT"),
        ("media", "date_source",    "TEXT"),
        ("media", "faces_scanned",  "INTEGER"),
    ]
    # Performance indexes — created on existing DBs that predate index=True.
    # CREATE INDEX IF NOT EXISTS is idempotent and cheap to re-run.
    index_migrations = [
        ("ix_media_media_type",       "media",      "media_type"),
        ("ix_media_date_taken",       "media",      "date_taken"),
        ("ix_media_location_str",     "media",      "location_str"),
        ("ix_face_links_person_label","face_links", "person_label"),
        ("ix_face_links_media_id",    "face_links", "media_id"),
        ("ix_media_is_favorite",      "media",      "is_favorite"),
        ("ix_media_content_hash",     "media",      "content_hash"),
        ("ix_media_camera_model",     "media",      "camera_model"),
        ("ix_semantic_embeddings_media_id", "semantic_embeddings", "media_id"),
        ("ix_album_media_album_id",   "album_media", "album_id"),
        ("ix_album_media_media_id",   "album_media", "media_id"),
        ("ix_media_root_id",          "media",       "root_id"),
    ]
    from sqlalchemy import inspect as sa_inspect
    insp = sa_inspect(engine)
    tables_now = set(insp.get_table_names())
    pending = [(t, c) for t, c, _ in col_migrations
               if t in tables_now and c not in {x['name'] for x in insp.get_columns(t)}]
    if pending and "media" in tables_now:
        # Snapshot the catalog before changing its structure.
        try:
            import catalog_backup
            catalog_backup.safe_backup("before-upgrade")
        except Exception as exc:
            _log.warning("Pre-upgrade backup failed: %s", exc)
    with engine.connect() as conn:
        for table, col, col_type in col_migrations:
            try:
                if table in insp.get_table_names():
                    existing = [c['name'] for c in insp.get_columns(table)]
                    if col not in existing:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}"))
                        conn.commit()
                        _log.info("Migrated schema: added %s.%s", table, col)
            except Exception as exc:
                _log.warning("Schema migration %s.%s failed: %s", table, col, exc)
        existing_tables = set(insp.get_table_names())
        for idx_name, table, col in index_migrations:
            try:
                if table in existing_tables:
                    conn.execute(text(
                        f"CREATE INDEX IF NOT EXISTS {idx_name} ON {table} ({col})"
                    ))
                    conn.commit()
            except Exception as exc:
                _log.warning("Index migration %s failed: %s", idx_name, exc)
        # Keep the query planner's statistics current for fast plans.
        try:
            conn.execute(text("ANALYZE"))
            conn.commit()
        except Exception as exc:
            _log.debug("ANALYZE failed: %s", exc)


def db_path() -> str:
    return _DB_PATH


def reset_database():
    """Close every pooled connection and delete the DB files (WAL included)."""
    engine.dispose()
    for suffix in ("", "-wal", "-shm"):
        path = _DB_PATH + suffix
        if os.path.exists(path):
            os.remove(path)
    init_db()


# Library folders: registers the hook that keeps relative paths in step.
import library_roots  # noqa: E402,F401
import metadata  # noqa: E402,F401
