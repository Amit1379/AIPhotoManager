import os
from sqlalchemy import (
    create_engine, Column, Integer, String, Float,
    ForeignKey, DateTime, Text, UniqueConstraint, event,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from sqlalchemy import text

_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

Base = declarative_base()


class Media(Base):
    __tablename__ = 'media'

    id             = Column(Integer, primary_key=True)
    filepath       = Column(String,  unique=True, nullable=False, index=True)
    filename       = Column(String,  nullable=False)
    media_type     = Column(String,  nullable=False, index=True)   # 'photo' | 'video'
    phash          = Column(String,  nullable=True, index=True)
    filesize_bytes = Column(Integer, nullable=True)

    date_taken     = Column(DateTime, nullable=True, index=True)
    location_str   = Column(String,   nullable=True, index=True)
    lat            = Column(Float,    nullable=True)   # GPS latitude  (decimal degrees)
    lon            = Column(Float,    nullable=True)   # GPS longitude (decimal degrees)
    description    = Column(Text,     nullable=True)
    tags           = Column(Text,     nullable=True)   # JSON list
    is_favorite    = Column(Integer,  nullable=True, default=0, index=True)  # 0/1 star toggle
    rating         = Column(Integer,  nullable=True, default=0)              # 0–5 stars

    faces         = relationship("FaceLink",        back_populates="media", cascade="all, delete-orphan")
    semantic_data = relationship("SemanticEmbedding", uselist=False, back_populates="media", cascade="all, delete-orphan")
    album_links   = relationship("AlbumMedia",      back_populates="media", cascade="all, delete-orphan")


class FaceLink(Base):
    __tablename__ = 'face_links'

    id           = Column(Integer, primary_key=True)
    media_id     = Column(Integer, ForeignKey('media.id', ondelete='CASCADE'), index=True)
    person_label = Column(String,  nullable=False, index=True)

    media = relationship("Media", back_populates="faces")


class SemanticEmbedding(Base):
    __tablename__ = 'semantic_embeddings'

    id             = Column(Integer, primary_key=True)
    media_id       = Column(Integer, ForeignKey('media.id', ondelete='CASCADE'))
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
    album_id = Column(Integer, ForeignKey('albums.id',  ondelete='CASCADE'))
    media_id = Column(Integer, ForeignKey('media.id',   ondelete='CASCADE'))

    album = relationship("Album", back_populates="items")
    media = relationship("Media", back_populates="album_links")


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
    cur.close()


event.listen(engine, "connect", _apply_pragmas)


def init_db():
    Base.metadata.create_all(engine)
    _migrate_schema()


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
    ]
    with engine.connect() as conn:
        from sqlalchemy import inspect as sa_inspect
        insp = sa_inspect(engine)
        for table, col, col_type in col_migrations:
            try:
                if table in insp.get_table_names():
                    existing = [c['name'] for c in insp.get_columns(table)]
                    if col not in existing:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}"))
                        conn.commit()
            except Exception:
                pass
        existing_tables = set(insp.get_table_names())
        for idx_name, table, col in index_migrations:
            try:
                if table in existing_tables:
                    conn.execute(text(
                        f"CREATE INDEX IF NOT EXISTS {idx_name} ON {table} ({col})"
                    ))
                    conn.commit()
            except Exception:
                pass
        # Keep the query planner's statistics current for fast plans.
        try:
            conn.execute(text("ANALYZE"))
            conn.commit()
        except Exception:
            pass
