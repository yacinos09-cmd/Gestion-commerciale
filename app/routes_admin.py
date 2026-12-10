"""Authentification, utilisateurs, créneaux, paramètres, journal et sauvegardes."""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from . import config, db, logic
from .db import get_db, get_setting, one, rows
from .realtime import hub
from .schemas import LoginIn, PasswordChangeIn, SettingsIn, SlotIn, UserIn
from .security import (ADMIN, ANY_ROLE, audit, create_session, current_user, delete_session,
                       hash_password, throttle, verify_password, _extract_token)

router = APIRouter(prefix="/api")


# ------------------------------------------------------------------ Auth

@router.post("/auth/login")
def login(data: LoginIn, request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    key = f"{data.username.lower()}|{request.client.host if request.client else ''}"
    if throttle.blocked(key):
        raise HTTPException(429, "Trop de tentatives. Réessayez dans quelques minutes.")
    u = one(conn, "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (data.username.strip(),))
    if not u or not verify_password(data.password, u["password_hash"]):
        throttle.fail(key)
        raise HTTPException(401, "Identifiant ou mot de passe incorrect")
    if not u["active"]:
        raise HTTPException(403, "Ce compte est désactivé")
    throttle.reset(key)
    token = create_session(conn, u["id"])
    audit(conn, u, "connexion", "session")
    conn.commit()
    return {"token": token, "user": _public_user(u)}


@router.post("/auth/logout")
def logout(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    token = _extract_token(request.headers.get("authorization"))
    if token:
        delete_session(conn, token)
    return {"ok": True}


@router.get("/auth/me")
def me(user: dict = Depends(current_user)) -> dict[str, Any]:
    return _public_user(user)


@router.post("/auth/password")
def change_password(data: PasswordChangeIn, user: dict = Depends(current_user),
                    conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    u = one(conn, "SELECT * FROM users WHERE id = ?", (user["id"],))
    if not u or not verify_password(data.current_password, u["password_hash"]):
        raise HTTPException(400, "Mot de passe actuel incorrect")
    conn.execute("UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
                 (hash_password(data.new_password), user["id"]))
    audit(conn, user, "modification", "mot de passe", user["id"])
    conn.commit()
    return {"ok": True}


def _public_user(u: dict[str, Any]) -> dict[str, Any]:
    return {k: u.get(k) for k in ("id", "username", "full_name", "role", "active", "must_change_password",
                                  "last_login", "color")}


# ------------------------------------------------------------------ Métadonnées

@router.get("/meta")
def meta(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    return {
        "app_name": config.APP_NAME,
        "version": config.APP_VERSION,
        "station_name": get_setting(conn, "station_name"),
        "roles": config.ROLE_LABELS,
        "stages": [{"code": s, "label": config.STAGE_LABELS[s]} for s in config.STAGES],
        "spot_statuses": config.SPOT_STATUS_LABELS,
        "slot_categories": config.SLOT_CATEGORY_LABELS,
        "visit_results": config.VISIT_RESULT_LABELS,
        "voice_langs": config.VOICE_LANG_LABELS,
        "online": hub.online(),
    }


# ------------------------------------------------------------------ Utilisateurs

@router.get("/users")
def list_users(_: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    return [_public_user(u) for u in rows(conn.execute("SELECT * FROM users ORDER BY username"))]


@router.post("/users", status_code=201)
def create_user(data: UserIn, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    if not data.password:
        raise HTTPException(422, "Mot de passe requis (6 caractères minimum)")
    if one(conn, "SELECT id FROM users WHERE username = ? COLLATE NOCASE", (data.username,)):
        raise HTTPException(409, "Cet identifiant existe déjà")
    color = data.color or db.next_color({r[0] for r in conn.execute("SELECT color FROM users")})
    cur = conn.execute(
        "INSERT INTO users(username, full_name, password_hash, role, active, must_change_password, color)"
        " VALUES (?,?,?,?,?,1,?)",
        (data.username, data.full_name, hash_password(data.password), data.role, int(data.active), color),
    )
    audit(conn, user, "création", "utilisateur", cur.lastrowid, f"{data.username} ({data.role})")
    conn.commit()
    hub.notify("users", user["username"])
    return _public_user(one(conn, "SELECT * FROM users WHERE id = ?", (cur.lastrowid,)) or {})


@router.put("/users/{user_id}")
def update_user(user_id: int, data: UserIn, user: dict = Depends(ADMIN),
                conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    existing = one(conn, "SELECT * FROM users WHERE id = ?", (user_id,))
    if not existing:
        raise HTTPException(404, "Utilisateur introuvable")
    clash = one(conn, "SELECT id FROM users WHERE username = ? COLLATE NOCASE AND id != ?", (data.username, user_id))
    if clash:
        raise HTTPException(409, "Cet identifiant existe déjà")
    if existing["role"] == "admin" and (data.role != "admin" or not data.active):
        n = conn.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1 AND id != ?", (user_id,)).fetchone()[0]
        if n == 0:
            raise HTTPException(400, "Impossible : il doit rester au moins un administrateur actif")
    conn.execute("UPDATE users SET username=?, full_name=?, role=?, active=?, color=? WHERE id=?",
                 (data.username, data.full_name, data.role, int(data.active), data.color or existing["color"], user_id))
    if data.password:
        conn.execute("UPDATE users SET password_hash=?, must_change_password=1 WHERE id=?",
                     (hash_password(data.password), user_id))
    if not data.active:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    audit(conn, user, "modification", "utilisateur", user_id, f"{data.username} ({data.role})")
    conn.commit()
    hub.notify("users", user["username"])
    return _public_user(one(conn, "SELECT * FROM users WHERE id = ?", (user_id,)) or {})


# ------------------------------------------------------------------ Créneaux / écrans

@router.get("/slots")
def list_slots(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    return rows(conn.execute("SELECT * FROM slots ORDER BY media DESC, sort_order, start_time"))


@router.post("/slots", status_code=201)
def create_slot(data: SlotIn, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    cur = conn.execute(
        "INSERT INTO slots(media, category, name, start_time, end_time, capacity_sec, active, sort_order)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (data.media, data.category, data.name, data.start_time, data.end_time, data.capacity_sec,
         int(data.active), data.sort_order),
    )
    audit(conn, user, "création", "créneau", cur.lastrowid, data.name)
    conn.commit()
    hub.notify("slots", user["username"])
    return one(conn, "SELECT * FROM slots WHERE id = ?", (cur.lastrowid,)) or {}


@router.put("/slots/{slot_id}")
def update_slot(slot_id: int, data: SlotIn, user: dict = Depends(ADMIN),
                conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    if not one(conn, "SELECT id FROM slots WHERE id = ?", (slot_id,)):
        raise HTTPException(404, "Créneau introuvable")
    logic.freeze_history(conn)  # l'historique garde le nom et la capacité d'origine de l'écran
    conn.execute(
        "UPDATE slots SET media=?, category=?, name=?, start_time=?, end_time=?, capacity_sec=?, active=?, sort_order=?"
        " WHERE id=?",
        (data.media, data.category, data.name, data.start_time, data.end_time, data.capacity_sec,
         int(data.active), data.sort_order, slot_id),
    )
    audit(conn, user, "modification", "créneau", slot_id, data.name)
    conn.commit()
    hub.notify("slots", user["username"])
    return one(conn, "SELECT * FROM slots WHERE id = ?", (slot_id,)) or {}


@router.delete("/slots/{slot_id}")
def delete_slot(slot_id: int, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    used = conn.execute("SELECT COUNT(*) FROM placements WHERE slot_id = ?", (slot_id,)).fetchone()[0]
    if used:
        raise HTTPException(409, f"Créneau utilisé par {used} programmation(s) : désactivez-le plutôt")
    conn.execute("DELETE FROM slots WHERE id = ?", (slot_id,))
    audit(conn, user, "suppression", "créneau", slot_id)
    conn.commit()
    hub.notify("slots", user["username"])
    return {"ok": True}


# ------------------------------------------------------------------ Paramètres

@router.get("/settings")
def get_settings(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, str]:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}


@router.put("/settings")
def put_settings(data: SettingsIn, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, str]:
    if data.alert_days_critical > data.alert_days_warning:
        raise HTTPException(422, "Le seuil critique doit être inférieur ou égal au seuil d'avertissement")
    for k, v in data.model_dump().items():
        conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (k, str(v)))
    audit(conn, user, "modification", "paramètres")
    conn.commit()
    hub.notify("settings", user["username"])
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}


# ------------------------------------------------------------------ Journal & sauvegardes

@router.get("/audit")
def audit_log(limit: int = 300, _: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    return rows(conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (min(max(limit, 1), 2000),)))


@router.get("/backups")
def list_backups(_: dict = Depends(ADMIN)) -> list[dict[str, Any]]:
    if not config.BACKUP_DIR.exists():
        return []
    return [{"name": f.name, "size": f.stat().st_size}
            for f in sorted(config.BACKUP_DIR.glob("regie-*.db"), reverse=True)]


@router.post("/backups")
def make_backup(user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    path = db.backup(label="manuel")
    audit(conn, user, "sauvegarde", "base de données", None, path.name)
    conn.commit()
    return {"name": path.name, "size": path.stat().st_size}


@router.get("/backups/{name}")
def download_backup(name: str, _: dict = Depends(ADMIN)) -> FileResponse:
    path = (config.BACKUP_DIR / name).resolve()
    if path.parent != config.BACKUP_DIR.resolve() or not path.exists() or path.suffix != ".db":
        raise HTTPException(404, "Sauvegarde introuvable")
    return FileResponse(path, filename=name, media_type="application/octet-stream")
