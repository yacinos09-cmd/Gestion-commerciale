"""Accès SQLite (mode WAL), schéma, initialisation et sauvegardes."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Iterator

from . import config

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin','commercial','production','lecture')),
    active INTEGER NOT NULL DEFAULT 1,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    last_login TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    contact_name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    sector TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS campaigns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    start_date TEXT,
    end_date TEXT,
    budget REAL,
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS productions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    campaign_id INTEGER REFERENCES campaigns(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    media TEXT NOT NULL CHECK (media IN ('TV','RADIO')),
    format TEXT NOT NULL DEFAULT '',
    responsible TEXT NOT NULL DEFAULT '',
    deadline TEXT,
    stage TEXT NOT NULL DEFAULT 'BRIEF'
        CHECK (stage IN ('BRIEF','TOURNAGE','MONTAGE','VALIDATION','PRET')),
    brief TEXT NOT NULL DEFAULT '',
    deliverables TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS production_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    production_id INTEGER NOT NULL REFERENCES productions(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    from_stage TEXT,
    to_stage TEXT NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media TEXT NOT NULL CHECK (media IN ('TV','RADIO')),
    category TEXT NOT NULL CHECK (category IN ('AVANT_JT','APRES_JT','PROGRAMME','RADIO')),
    name TEXT NOT NULL,
    start_time TEXT NOT NULL DEFAULT '',
    end_time TEXT NOT NULL DEFAULT '',
    capacity_sec INTEGER NOT NULL DEFAULT 180,
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS spots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
    production_id INTEGER REFERENCES productions(id) ON DELETE SET NULL,
    media TEXT NOT NULL CHECK (media IN ('TV','RADIO')),
    reference TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    duration_sec INTEGER NOT NULL DEFAULT 30,
    status TEXT NOT NULL DEFAULT 'EN_PRODUCTION'
        CHECK (status IN ('EN_PRODUCTION','VALIDE','EN_COURS','TERMINE')),
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    active_days TEXT NOT NULL DEFAULT '1111111',
    notes TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS placements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    spot_id INTEGER NOT NULL REFERENCES spots(id) ON DELETE CASCADE,
    slot_id INTEGER NOT NULL REFERENCES slots(id),
    passages_per_day INTEGER NOT NULL DEFAULT 1,
    UNIQUE (spot_id, slot_id)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    username TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_id INTEGER,
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_campaigns_client ON campaigns(client_id);
CREATE INDEX IF NOT EXISTS idx_spots_campaign ON spots(campaign_id);
CREATE INDEX IF NOT EXISTS idx_spots_dates ON spots(start_date, end_date);
CREATE INDEX IF NOT EXISTS idx_productions_client ON productions(client_id);
CREATE INDEX IF NOT EXISTS idx_placements_slot ON placements(slot_id);
CREATE INDEX IF NOT EXISTS idx_audit_date ON audit_log(created_at);
"""

DEFAULT_SLOTS = [
    # media, category, name, start, end, capacity, order
    ("TV", "AVANT_JT", "Avant JT 13h", "12:50", "13:00", 240, 10),
    ("TV", "APRES_JT", "Après JT 13h", "13:30", "13:40", 240, 20),
    ("TV", "PROGRAMME", "Coupure après-midi", "15:00", "17:00", 300, 30),
    ("TV", "AVANT_JT", "Avant JT 20h", "19:50", "20:00", 300, 40),
    ("TV", "APRES_JT", "Après JT 20h", "20:40", "20:50", 300, 50),
    ("TV", "PROGRAMME", "Coupure prime time", "21:00", "23:00", 360, 60),
    ("RADIO", "RADIO", "Matinale", "06:00", "09:00", 360, 110),
    ("RADIO", "RADIO", "Mi-journée", "12:00", "14:00", 300, 120),
    ("RADIO", "RADIO", "Drive time", "17:00", "19:00", 360, 130),
    ("RADIO", "RADIO", "Soirée", "19:00", "23:00", 240, 140),
]

DEFAULT_SETTINGS = {
    "station_name": "Ma Station TV & Radio",
    "alert_days_warning": "7",
    "alert_days_critical": "3",
    "production_alert_days": "3",
    "schema_version": str(SCHEMA_VERSION),
}


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    conn = sqlite3.connect(str(path), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def get_db() -> Iterator[sqlite3.Connection]:
    """Dépendance FastAPI : une connexion par requête."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def rows(cur: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in cur]


def one(conn: sqlite3.Connection, sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    r = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return r["value"] if r else default


def init_db(seed_admin_password: str = "admin") -> None:
    """Crée le schéma, les créneaux par défaut et l'administrateur initial."""
    from .security import hash_password

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
        if conn.execute("SELECT COUNT(*) FROM slots").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO slots(media, category, name, start_time, end_time, capacity_sec, sort_order)"
                " VALUES (?,?,?,?,?,?,?)",
                DEFAULT_SLOTS,
            )
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            conn.execute(
                "INSERT INTO users(username, full_name, password_hash, role, must_change_password)"
                " VALUES ('admin', 'Administrateur', ?, 'admin', 1)",
                (hash_password(seed_admin_password),),
            )
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (datetime.now().isoformat(),))
        conn.commit()
    finally:
        conn.close()


def backup(dest_dir: Path | None = None, label: str = "auto") -> Path:
    """Sauvegarde à chaud cohérente (API de sauvegarde SQLite)."""
    dest_dir = dest_dir or config.BACKUP_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = dest_dir / f"regie-{label}-{stamp}.db"
    src = connect()
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dest


def rotate_backups(keep: int = config.BACKUPS_TO_KEEP) -> None:
    if not config.BACKUP_DIR.exists():
        return
    files = sorted(config.BACKUP_DIR.glob("regie-auto-*.db"), reverse=True)
    for f in files[keep:]:
        try:
            f.unlink()
        except OSError:
            pass


def daily_backup() -> Path | None:
    """Une sauvegarde automatique par jour au démarrage du serveur."""
    if not config.DB_PATH.exists():
        return None
    today = datetime.now().strftime("%Y%m%d")
    if config.BACKUP_DIR.exists() and any(config.BACKUP_DIR.glob(f"regie-auto-{today}-*.db")):
        return None
    path = backup(label="auto")
    rotate_backups()
    return path
