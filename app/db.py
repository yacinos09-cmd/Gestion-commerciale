"""Accès SQLite (mode WAL), schéma, initialisation et sauvegardes."""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Iterator

from . import config

SCHEMA_VERSION = 7

SCHEMA_TEMPLATE = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    color TEXT NOT NULL DEFAULT '',
    job_title_id INTEGER,
    permissions TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    last_login TEXT
);

CREATE TABLE IF NOT EXISTS profiles (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    permissions TEXT NOT NULL DEFAULT '',
    builtin INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 100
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

{productions}
CREATE TABLE IF NOT EXISTS production_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    production_id INTEGER NOT NULL REFERENCES productions(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    from_stage TEXT,
    to_stage TEXT NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

{slots}

{placements}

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

{production_voiceovers}

CREATE TABLE IF NOT EXISTS prospect_visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    client_id INTEGER REFERENCES clients(id) ON DELETE SET NULL,
    prospect_name TEXT NOT NULL DEFAULT '',
    contact_name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    visit_date TEXT NOT NULL,
    visit_time TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    objective TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'PREVUE' CHECK (status IN ('PREVUE','REALISEE','ANNULEE')),
    result TEXT CHECK (result IS NULL OR result IN ('BON','PROMESSE','MAUVAIS')),
    summary TEXT NOT NULL DEFAULT '',
    next_step TEXT NOT NULL DEFAULT '',
    follow_up_date TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

{mails}

CREATE TABLE IF NOT EXISTS mail_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mail_id INTEGER NOT NULL REFERENCES mails(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    original_name TEXT NOT NULL DEFAULT '',
    mime TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    uploaded_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS mail_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mail_id INTEGER NOT NULL REFERENCES mails(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    from_stage TEXT,
    to_stage TEXT NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Historique figé du planning de diffusion : une ligne par jour passé, écran et production.
-- Les colonnes recopient les noms (production, client, écran) pour rester lisibles même après
-- modification, archivage ou suppression de la production ou du créneau.
CREATE TABLE IF NOT EXISTS diffusion_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    slot_id INTEGER NOT NULL,
    slot_name TEXT NOT NULL DEFAULT '',
    slot_media TEXT NOT NULL DEFAULT '',
    slot_category TEXT NOT NULL DEFAULT '',
    slot_start TEXT NOT NULL DEFAULT '',
    slot_end TEXT NOT NULL DEFAULT '',
    slot_order INTEGER NOT NULL DEFAULT 0,
    capacity_sec INTEGER NOT NULL DEFAULT 0,
    production_id INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    reference TEXT NOT NULL DEFAULT '',
    client_id INTEGER,
    client_name TEXT NOT NULL DEFAULT '',
    campaign_name TEXT NOT NULL DEFAULT '',
    duration_sec INTEGER NOT NULL DEFAULT 0,
    passages INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS diffusion_days (
    day TEXT PRIMARY KEY,
    frozen_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Historique des rendez-vous de prospection (création, report de date, compte rendu, annulation…)
CREATE TABLE IF NOT EXISTS visit_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    visit_id INTEGER NOT NULL REFERENCES prospect_visits(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE INDEX IF NOT EXISTS idx_difflog_day ON diffusion_log(day);
-- Listes de référence modifiables par l'administrateur (supports, catégories d'écran, formats,
-- langues de voix off, intitulés de poste). « code » est l'identifiant stable utilisé ailleurs.
CREATE TABLE IF NOT EXISTS ref_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    parent TEXT NOT NULL DEFAULT '',
    duration_sec INTEGER,
    color TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE (kind, code)
);

-- Événements qui reviennent chaque année (fête nationale, Ramadan, Aïd…)
CREATE TABLE IF NOT EXISTS annual_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'FIXE' CHECK (kind IN ('FIXE','HIJRI')),
    month INTEGER NOT NULL,
    day INTEGER NOT NULL,
    duration_days INTEGER NOT NULL DEFAULT 1,
    notice_days INTEGER NOT NULL DEFAULT 60,
    color TEXT NOT NULL DEFAULT '#0d9488',
    active INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
-- Date corrigée d'une occurrence (année grégorienne pour une date fixe, année hégirienne sinon)
CREATE TABLE IF NOT EXISTS event_overrides (
    event_id INTEGER NOT NULL REFERENCES annual_events(id) ON DELETE CASCADE,
    occ_year INTEGER NOT NULL,
    start_date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (event_id, occ_year)
);

CREATE INDEX IF NOT EXISTS idx_difflog_prod ON diffusion_log(production_id);
CREATE INDEX IF NOT EXISTS idx_productions_dates ON productions(start_date, end_date);
CREATE INDEX IF NOT EXISTS idx_placements_prod ON placements(production_id);
CREATE INDEX IF NOT EXISTS idx_visit_history ON visit_history(visit_id);
CREATE INDEX IF NOT EXISTS idx_mails_archived ON mails(archived, received_date);
CREATE INDEX IF NOT EXISTS idx_mails_date ON mails(received_date);
CREATE INDEX IF NOT EXISTS idx_mails_client ON mails(client_id);
CREATE INDEX IF NOT EXISTS idx_mails_assignee ON mails(assignee_id);
CREATE INDEX IF NOT EXISTS idx_mail_files_mail ON mail_files(mail_id);
CREATE INDEX IF NOT EXISTS idx_visits_date ON prospect_visits(visit_date);
CREATE INDEX IF NOT EXISTS idx_visits_user ON prospect_visits(user_id);
CREATE INDEX IF NOT EXISTS idx_campaigns_client ON campaigns(client_id);
CREATE INDEX IF NOT EXISTS idx_productions_client ON productions(client_id);
CREATE INDEX IF NOT EXISTS idx_placements_slot ON placements(slot_id);
CREATE INDEX IF NOT EXISTS idx_audit_date ON audit_log(created_at);
"""

# Tables reconstruites lors de la migration v4 → v5 : le gabarit permet de créer « nom_new ».
TABLE_DDL = {
    "productions": """CREATE TABLE IF NOT EXISTS {name} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    campaign_id INTEGER REFERENCES campaigns(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    media TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT '',
    responsible TEXT NOT NULL DEFAULT '',
    deadline TEXT,
    stage TEXT NOT NULL DEFAULT 'BRIEF'
        CHECK (stage IN ('BRIEF','TOURNAGE','MONTAGE','VALIDATION','PRET')),
    brief TEXT NOT NULL DEFAULT '',
    deliverables TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    reference TEXT NOT NULL DEFAULT '',
    duration_sec INTEGER NOT NULL DEFAULT 30,
    start_date TEXT,
    end_date TEXT,
    active_days TEXT NOT NULL DEFAULT '1111111',
    diffusion_notes TEXT NOT NULL DEFAULT '',
    recur_kind TEXT NOT NULL DEFAULT '',
    recur_from INTEGER,
    recur_to INTEGER,
    recur_event_id INTEGER,
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);""",
    "slots": """CREATE TABLE IF NOT EXISTS {name} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media TEXT NOT NULL,
    category TEXT NOT NULL,
    name TEXT NOT NULL,
    start_time TEXT NOT NULL DEFAULT '',
    end_time TEXT NOT NULL DEFAULT '',
    capacity_sec INTEGER NOT NULL DEFAULT 180,
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0
);""",
    "placements": """CREATE TABLE IF NOT EXISTS {name} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    production_id INTEGER NOT NULL REFERENCES productions(id) ON DELETE CASCADE,
    slot_id INTEGER NOT NULL REFERENCES slots(id),
    passages_per_day INTEGER NOT NULL DEFAULT 1,
    UNIQUE (production_id, slot_id)
);""",
    "production_voiceovers": """CREATE TABLE IF NOT EXISTS {name} (
    production_id INTEGER NOT NULL REFERENCES productions(id) ON DELETE CASCADE,
    lang TEXT NOT NULL,
    required INTEGER NOT NULL DEFAULT 0,
    recorded INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT,
    recorded_by TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (production_id, lang)
);""",
    "mails": """CREATE TABLE IF NOT EXISTS {name} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT NOT NULL UNIQUE,
    received_date TEXT NOT NULL,
    sender TEXT NOT NULL DEFAULT '',
    client_id INTEGER REFERENCES clients(id) ON DELETE SET NULL,
    subject TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT 'SCAN' CHECK (source_type IN ('SCAN','TEXTE')),
    text_content TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'NORMALE' CHECK (priority IN ('NORMALE','URGENTE')),
    stage TEXT NOT NULL DEFAULT 'RECU' CHECK (stage IN ('RECU','ATTRIBUE','EN_COURS','ATTENTE','TRAITE')),
    assignee_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    due_date TEXT,
    campaign_id INTEGER REFERENCES campaigns(id) ON DELETE SET NULL,
    production_id INTEGER REFERENCES productions(id) ON DELETE SET NULL,
    folder TEXT NOT NULL DEFAULT '',
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    archived INTEGER NOT NULL DEFAULT 0,
    archived_at TEXT,
    archived_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);""",
}

SCHEMA = SCHEMA_TEMPLATE.format(**{k: v.format(name=k) for k, v in TABLE_DDL.items()})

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
    """Crée le schéma, les listes de référence, les créneaux par défaut et l'administrateur initial."""
    from .security import hash_password

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.MAIL_DIR.mkdir(parents=True, exist_ok=True)
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        _migrate(conn)
        conn.executescript(SCHEMA)
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
        _seed_reference(conn)
        for i, code in enumerate(config.ROLES):
            conn.execute("INSERT OR IGNORE INTO profiles(code, name, permissions, builtin, sort_order) VALUES (?,?,?,1,?)",
                         (code, config.ROLE_LABELS[code], ",".join(config.ROLE_DEFAULT_PERMISSIONS[code]), (i + 1) * 10))
        if conn.execute("SELECT COUNT(*) FROM slots").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO slots(media, category, name, start_time, end_time, capacity_sec, sort_order)"
                " VALUES (?,?,?,?,?,?,?)",
                DEFAULT_SLOTS,
            )
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            conn.execute(
                "INSERT INTO users(username, full_name, password_hash, role, must_change_password, permissions)"
                " VALUES ('admin', 'Administrateur', ?, 'admin', 1, ?)",
                (hash_password(seed_admin_password), ",".join(config.ROLE_DEFAULT_PERMISSIONS["admin"])),
            )
        _assign_colors(conn)
        conn.execute("UPDATE settings SET value = ? WHERE key = 'schema_version'", (str(SCHEMA_VERSION),))
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (datetime.now().isoformat(),))
        conn.commit()
    finally:
        conn.close()


DEFAULT_EVENTS = [
    # nom, type, mois, jour, durée (j), préavis (j), couleur, notes
    ("Nouvel an", "FIXE", 1, 1, 1, 30, "#0d9488", ""),
    ("Fête du travail", "FIXE", 5, 1, 1, 30, "#0d9488", ""),
    ("Fête nationale (Indépendance)", "FIXE", 6, 27, 2, 60, "#16a34a", "Programmation spéciale, forte demande des annonceurs"),
    ("Noël", "FIXE", 12, 25, 1, 30, "#0d9488", ""),
    ("Ramadan", "HIJRI", 9, 1, 30, 60, "#b45309", "Grilles du Ramadan : préparer les offres annonceurs"),
    ("Aïd el-Fitr", "HIJRI", 10, 1, 2, 60, "#d97706", ""),
    ("Aïd el-Adha", "HIJRI", 12, 10, 2, 60, "#d97706", ""),
    ("Nouvel an hégirien", "HIJRI", 1, 1, 1, 30, "#a16207", ""),
    ("Mawlid (naissance du Prophète)", "HIJRI", 3, 12, 1, 30, "#a16207", ""),
    ("Isra wal Mi'raj", "HIJRI", 7, 27, 1, 30, "#a16207", ""),
]


def _seed_reference(conn: sqlite3.Connection) -> None:
    """Listes de référence et événements annuels par défaut (une seule fois : l'administrateur peut tout modifier)."""
    if get_setting(conn, "reference_seeded") == "1":
        return
    items: list[tuple] = []
    for i, (code, name, color) in enumerate(config.DEFAULT_SUPPORTS):
        items.append(("supports", code, name, "", None, color, (i + 1) * 10))
    for i, (code, name, parent) in enumerate(config.DEFAULT_SLOT_CATEGORIES):
        items.append(("slot_categories", code, name, parent, None, "", (i + 1) * 10))
    for i, (name, sec) in enumerate(config.DEFAULT_FORMATS):
        items.append(("formats", f"F{i + 1}", name, "", sec, "", (i + 1) * 10))
    for i, (code, name) in enumerate(config.DEFAULT_VOICE_LANGS):
        items.append(("voice_langs", code, name, "", None, "", (i + 1) * 10))
    for i, name in enumerate(config.DEFAULT_JOB_TITLES):
        items.append(("job_titles", f"J{i + 1}", name, "", None, "", (i + 1) * 10))
    conn.executemany("INSERT OR IGNORE INTO ref_items(kind, code, name, parent, duration_sec, color, sort_order)"
                     " VALUES (?,?,?,?,?,?,?)", items)
    # formats déjà utilisés par des productions existantes : on les garde dans la liste
    used = [r[0] for r in conn.execute("SELECT DISTINCT format FROM productions WHERE format != ''")]
    known = {r[0].lower() for r in conn.execute("SELECT name FROM ref_items WHERE kind = 'formats'")}
    for n, name in enumerate(u for u in used if u.lower() not in known):
        conn.execute("INSERT OR IGNORE INTO ref_items(kind, code, name, sort_order) VALUES ('formats', ?, ?, ?)",
                     (f"F{100 + n}", name, 500 + n))
    if conn.execute("SELECT COUNT(*) FROM annual_events").fetchone()[0] == 0:
        conn.executemany("INSERT INTO annual_events(name, kind, month, day, duration_days, notice_days, color, notes)"
                         " VALUES (?,?,?,?,?,?,?,?)", DEFAULT_EVENTS)
    conn.execute("INSERT INTO settings(key, value) VALUES ('reference_seeded', '1')"
                 " ON CONFLICT(key) DO UPDATE SET value = '1'")


def _migrate(conn: sqlite3.Connection) -> None:
    """Mise à niveau d'une base existante (versions précédentes)."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "users" in tables:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        if "color" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN color TEXT NOT NULL DEFAULT ''")
        if "job_title_id" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN job_title_id INTEGER")
        if "permissions" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN permissions TEXT NOT NULL DEFAULT ''")
            for role, perms in config.ROLE_DEFAULT_PERMISSIONS.items():
                conn.execute("UPDATE users SET permissions = ? WHERE role = ?", (",".join(perms), role))
        ddl = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()[0]
        if "CHECK" in ddl:  # v1.7 : profils créés par l'administrateur, plus de liste figée
            _drop_users_role_check(conn)
    if "mails" in tables:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(mails)")}
        if "archived_at" not in cols:
            conn.execute("ALTER TABLE mails ADD COLUMN archived_at TEXT")
            conn.execute("ALTER TABLE mails ADD COLUMN archived_by TEXT NOT NULL DEFAULT ''")
            conn.execute("UPDATE mails SET archived_at = updated_at WHERE archived = 1")
    conn.commit()
    if "spots" in tables:
        _migrate_spots_into_productions(conn)
    if "productions" in tables:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(productions)")}
        if "recur_kind" not in cols:  # v1.5 : diffusion répétée chaque mois ou pendant un événement annuel
            conn.execute("ALTER TABLE productions ADD COLUMN recur_kind TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE productions ADD COLUMN recur_from INTEGER")
            conn.execute("ALTER TABLE productions ADD COLUMN recur_to INTEGER")
            conn.execute("ALTER TABLE productions ADD COLUMN recur_event_id INTEGER")
            conn.commit()


def _drop_users_role_check(conn: sqlite3.Connection) -> None:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(users)")]
    new_ddl = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()[0]
    new_ddl = re.sub(r"\s*CHECK\s*\(role IN \([^)]*\)\)", "", new_ddl).replace("CREATE TABLE users", "CREATE TABLE users_new", 1)
    new_ddl = new_ddl.replace('CREATE TABLE "users"', "CREATE TABLE users_new", 1)
    conn.commit()
    conn.isolation_level = None
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        conn.execute(new_ddl)
        conn.execute(f"INSERT INTO users_new ({', '.join(cols)}) SELECT {', '.join(cols)} FROM users")
        conn.execute("DROP TABLE users")
        conn.execute("ALTER TABLE users_new RENAME TO users")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.isolation_level = ""


def _rebuild(conn: sqlite3.Connection, table: str, copy_cols: list[str]) -> None:
    """Reconstruit une table selon le nouveau gabarit (suppression des listes figées TV/RADIO…)."""
    conn.execute(TABLE_DDL[table].format(name=f"{table}_new"))
    cols = ", ".join(copy_cols)
    conn.execute(f"INSERT INTO {table}_new ({cols}) SELECT {cols} FROM {table}")
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {table}_new RENAME TO {table}")


def _remap_mails(conn: sqlite3.Connection) -> None:
    mail_cols = [r[1] for r in conn.execute("PRAGMA table_info(mails)") if r[1] != "spot_id"]
    conn.execute(TABLE_DDL["mails"].format(name="mails_new"))
    cols = ", ".join(mail_cols)
    conn.execute(f"INSERT INTO mails_new ({cols}, production_id) SELECT {cols},"
                 f" (SELECT production_id FROM spot_map WHERE spot_id = mails.spot_id) FROM mails")
    conn.execute("DROP TABLE mails")
    conn.execute("ALTER TABLE mails_new RENAME TO mails")


def _migrate_spots_into_productions(conn: sqlite3.Connection) -> None:
    """v1.4 : le « spot » et la « production » ne font plus qu'un.

    Chaque spot est fusionné dans sa fiche de production (qui garde toutes ses propriétés : étapes, voix off,
    historique…). Un spot sans fiche devient une production « Prêt antenne » ; un deuxième spot rattaché à la
    même fiche devient une copie de cette fiche. Programmation, historique de diffusion et courriers liés
    suivent."""
    from datetime import date, timedelta

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.isolation_level = None
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN")
    try:
        old_prod_cols = [r[1] for r in conn.execute("PRAGMA table_info(productions)")]
        _rebuild(conn, "productions", old_prod_cols)
        _rebuild(conn, "slots", [r[1] for r in conn.execute("PRAGMA table_info(slots)")])
        if "production_voiceovers" in tables:
            _rebuild(conn, "production_voiceovers",
                     [r[1] for r in conn.execute("PRAGMA table_info(production_voiceovers)")])
        else:
            conn.execute(TABLE_DDL["production_voiceovers"].format(name="production_voiceovers"))

        spots = rows(conn.execute("SELECT s.*, c.client_id FROM spots s JOIN campaigns c ON c.id = s.campaign_id"
                                  " ORDER BY s.id"))
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        mapping: dict[int, int] = {}
        merged: set[int] = set()
        for sp in spots:
            start, end = sp["start_date"], sp["end_date"]
            if sp["status"] == "TERMINE" and end and end > yesterday:  # diffusion arrêtée à la main
                end = yesterday
                if start and start > end:
                    start = end = None
            diff = (sp["reference"], sp["duration_sec"], start, end, sp["active_days"], sp["notes"])
            pid = sp["production_id"]
            if pid and pid not in merged and conn.execute("SELECT 1 FROM productions WHERE id = ?", (pid,)).fetchone():
                conn.execute("UPDATE productions SET reference=?, duration_sec=?, start_date=?, end_date=?, active_days=?,"
                             " diffusion_notes=?, campaign_id=COALESCE(campaign_id, ?) WHERE id=?",
                             (*diff, sp["campaign_id"], pid))
                merged.add(pid)
                mapping[sp["id"]] = pid
                continue
            src = one(conn, "SELECT * FROM productions WHERE id = ?", (pid,)) if pid else None
            stage = src["stage"] if src else ("BRIEF" if sp["status"] == "EN_PRODUCTION" else "PRET")
            cur = conn.execute(
                "INSERT INTO productions(client_id, campaign_id, title, media, format, responsible, deadline, stage, brief,"
                " deliverables, notes, reference, duration_sec, start_date, end_date, active_days, diffusion_notes, archived,"
                " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sp["client_id"], sp["campaign_id"], sp["title"], sp["media"], src["format"] if src else "",
                 src["responsible"] if src else "", src["deadline"] if src else None, stage,
                 src["brief"] if src else "", src["deliverables"] if src else "", src["notes"] if src else "",
                 *diff, sp["archived"], sp["created_at"]))
            new_id = cur.lastrowid
            if src:
                conn.execute("INSERT INTO production_voiceovers(production_id, lang, required, recorded, recorded_at,"
                             " recorded_by) SELECT ?, lang, required, recorded, recorded_at, recorded_by"
                             " FROM production_voiceovers WHERE production_id = ?", (new_id, pid))
            conn.execute("INSERT INTO production_history(production_id, from_stage, to_stage, comment) VALUES (?,NULL,?,?)",
                         (new_id, stage, "Fiche créée à partir de l'ancien spot " + (sp["reference"] or f"n° {sp['id']}")
                          + (f" (copie de la production « {src['title']} »)" if src else "")))
            mapping[sp["id"]] = new_id
            merged.add(new_id)

        conn.execute("CREATE TEMP TABLE spot_map (spot_id INTEGER PRIMARY KEY, production_id INTEGER)")
        conn.executemany("INSERT INTO spot_map VALUES (?,?)", list(mapping.items()))
        # programmation (créneaux)
        conn.execute(TABLE_DDL["placements"].format(name="placements_new"))
        conn.execute("INSERT OR IGNORE INTO placements_new(production_id, slot_id, passages_per_day)"
                     " SELECT m.production_id, p.slot_id, p.passages_per_day FROM placements p"
                     " JOIN spot_map m ON m.spot_id = p.spot_id")
        conn.execute("DROP TABLE placements")
        conn.execute("ALTER TABLE placements_new RENAME TO placements")
        # courriers liés à un spot → liés à la production
        if "mails" in tables:
            _remap_mails(conn)
        # historique de diffusion (un spot supprimé avant la migration n'a plus de fiche : 0)
        if "diffusion_log" in tables:
            conn.execute("DROP INDEX IF EXISTS idx_difflog_spot")
            conn.execute("ALTER TABLE diffusion_log RENAME COLUMN spot_id TO production_id")
            conn.execute("UPDATE diffusion_log SET production_id = COALESCE("
                         "(SELECT production_id FROM spot_map WHERE spot_id = diffusion_log.production_id), 0)")
        conn.execute("DROP TABLE spots")
        conn.execute("DROP TABLE spot_map")
        if "audit_log" in tables:
            conn.execute("INSERT INTO audit_log(username, action, entity, details) VALUES ('système', 'migration',"
                         " 'base', ?)", (f"v1.4 : {len(spots)} spot(s) fusionné(s) dans les productions",))
        bad = conn.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise RuntimeError(f"Migration v1.4 : références incohérentes {bad[:5]}")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.isolation_level = ""


def _assign_colors(conn: sqlite3.Connection) -> None:
    """Donne une couleur distincte à chaque utilisateur qui n'en a pas."""
    used = {r[0] for r in conn.execute("SELECT color FROM users WHERE color != ''")}
    for r in conn.execute("SELECT id FROM users WHERE color = '' ORDER BY id").fetchall():
        conn.execute("UPDATE users SET color = ? WHERE id = ?", (next_color(used), r[0]))


def next_color(used: set[str]) -> str:
    """Première couleur de la palette non encore utilisée (puis on recommence)."""
    for c in config.USER_COLORS:
        if c not in used:
            used.add(c)
            return c
    c = config.USER_COLORS[len(used) % len(config.USER_COLORS)]
    used.add(c)
    return c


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
