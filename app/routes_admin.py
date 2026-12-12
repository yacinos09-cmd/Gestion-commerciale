"""Authentification, utilisateurs, créneaux, paramètres, journal et sauvegardes."""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from . import config, db, logic
from .db import get_db, get_setting, one, rows
from .routes_reference import reference_lists
from .realtime import hub
from .schemas import LoginIn, PasswordChangeIn, ProfileIn, SettingsIn, SlotIn, UserIn
from .security import (ADMIN, ANY_ROLE, audit, create_session, current_user, delete_session,
                       hash_password, throttle, user_perms, verify_password, _extract_token)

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
def me(user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    out = _public_user(user)
    jt = one(conn, "SELECT name FROM ref_items WHERE id = ?", (user.get("job_title_id"),)) if user.get("job_title_id") else None
    out["job_title"] = jt["name"] if jt else ""
    return out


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
    out = {k: u.get(k) for k in ("id", "username", "full_name", "role", "active", "must_change_password",
                                 "last_login", "color", "job_title_id")}
    out["perms"] = user_perms(u)
    return out


# ------------------------------------------------------------------ Métadonnées

@router.get("/meta")
def meta(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    return {
        "app_name": config.APP_NAME,
        "version": config.APP_VERSION,
        "station_name": get_setting(conn, "station_name"),
        "roles": {p["code"]: p["name"] for p in _profiles(conn)},
        "stages": [{"code": s, "label": config.STAGE_LABELS[s]} for s in config.STAGES],
        "diffusion_labels": config.DIFFUSION_LABELS,
        "visit_results": config.VISIT_RESULT_LABELS,
        "permissions": config.PERMISSIONS,
        "role_permissions": {p["code"]: p["permissions"] for p in _profiles(conn)},
        "ref_kinds": config.REF_KINDS,
        "hijri_months": config.HIJRI_MONTHS,
        "ref": reference_lists(conn),
        "online": hub.online(),
    }


# ------------------------------------------------------------------ Profils (créés et supprimés par l'administrateur)

def _profiles(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    out = rows(conn.execute("SELECT p.*, (SELECT COUNT(*) FROM users u WHERE u.role = p.code) AS users"
                            " FROM profiles p ORDER BY p.sort_order, p.name COLLATE NOCASE"))
    for p in out:
        p["permissions"] = list(config.PERMISSIONS) if p["code"] == "admin" else \
            [x for x in p["permissions"].split(",") if x in config.PERMISSIONS]
    return out


def _profile(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    p = next((x for x in _profiles(conn) if x["code"] == code), None)
    if not p:
        raise HTTPException(404, "Profil introuvable")
    return p


def _slug(name: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = "".join(c if c.isalnum() else "-" for c in s).strip("-")
    return "-".join(filter(None, s.split("-")))[:30] or "profil"


@router.get("/profiles")
def list_profiles(_: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    return _profiles(conn)


@router.post("/profiles", status_code=201)
def create_profile(data: ProfileIn, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    name = data.name.strip()
    if one(conn, "SELECT code FROM profiles WHERE name = ? COLLATE NOCASE", (name,)):
        raise HTTPException(409, "Un profil porte déjà ce nom")
    base = code = _slug(name)
    n = 2
    while one(conn, "SELECT code FROM profiles WHERE code = ?", (code,)):
        code, n = f"{base}-{n}", n + 1
    order = (conn.execute("SELECT MAX(sort_order) FROM profiles").fetchone()[0] or 0) + 10
    perms = ",".join(p for p in config.PERMISSIONS if p in data.permissions)
    conn.execute("INSERT INTO profiles(code, name, permissions, builtin, sort_order) VALUES (?,?,?,0,?)",
                 (code, name, perms, order))
    audit(conn, user, "création", "profil", None, f"{name} : {perms or 'consultation seule'}")
    conn.commit()
    hub.notify("users", user["username"])
    return _profile(conn, code)


@router.put("/profiles/{code}")
def update_profile(code: str, data: ProfileIn, user: dict = Depends(ADMIN),
                   conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _profile(conn, code)
    name = data.name.strip()
    if one(conn, "SELECT code FROM profiles WHERE name = ? COLLATE NOCASE AND code != ?", (name, code)):
        raise HTTPException(409, "Un profil porte déjà ce nom")
    if code == "admin":
        perms = ",".join(config.PERMISSIONS)  # l'administrateur a toujours tous les droits
    elif code == "lecture":
        perms = ""  # la lecture seule ne modifie rien
    else:
        perms = ",".join(p for p in config.PERMISSIONS if p in data.permissions)
    conn.execute("UPDATE profiles SET name = ?, permissions = ? WHERE code = ?", (name, perms, code))
    if data.apply_to_users and code != "admin":
        conn.execute("UPDATE users SET permissions = ? WHERE role = ?", (perms, code))
    audit(conn, user, "modification", "profil", None,
          f"{name} : {perms or 'consultation seule'}{' (appliqué aux utilisateurs)' if data.apply_to_users else ''}")
    conn.commit()
    hub.notify("users", user["username"])
    return _profile(conn, code)


@router.delete("/profiles/{code}")
def delete_profile(code: str, replace_with: str | None = None, user: dict = Depends(ADMIN),
                   conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    p = _profile(conn, code)
    if code == "admin":
        raise HTTPException(400, "Le profil Administrateur ne peut pas être supprimé")
    moved = 0
    if p["users"]:
        if not replace_with:
            raise HTTPException(409, f"{p['users']} utilisateur(s) ont ce profil : choisissez le profil qui le remplace")
        if replace_with == code:
            raise HTTPException(422, "Choisissez un autre profil")
        new = _profile(conn, replace_with)
        # les utilisateurs gardent leurs droits cochés (sauf vers Administrateur / Lecture seule)
        if replace_with == "lecture":
            conn.execute("UPDATE users SET role = ?, permissions = '' WHERE role = ?", (replace_with, code))
        else:
            conn.execute("UPDATE users SET role = ? WHERE role = ?", (replace_with, code))
        moved = p["users"]
        if replace_with == "admin":
            conn.execute("UPDATE users SET permissions = ? WHERE role = 'admin'", (",".join(new["permissions"]),))
    conn.execute("DELETE FROM profiles WHERE code = ?", (code,))
    audit(conn, user, "suppression", "profil", None, f"{p['name']}" + (f" ({moved} utilisateur(s) → {replace_with})" if moved else ""))
    conn.commit()
    hub.notify("users", user["username"])
    return {"ok": True, "moved": moved}


# ------------------------------------------------------------------ Utilisateurs

@router.get("/users")
def list_users(_: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    out = []
    for u in rows(conn.execute("SELECT u.*, j.name AS job_title FROM users u"
                               " LEFT JOIN ref_items j ON j.id = u.job_title_id ORDER BY u.username")):
        pu = _public_user(u)
        pu["job_title"] = u["job_title"] or ""
        out.append(pu)
    return out


def _perms_and_title(conn: sqlite3.Connection, data: UserIn) -> tuple[str, Any]:
    if data.job_title_id and not one(conn, "SELECT id FROM ref_items WHERE id = ? AND kind = 'job_titles'",
                                     (data.job_title_id,)):
        raise HTTPException(422, "Intitulé de poste inconnu")
    prof = one(conn, "SELECT * FROM profiles WHERE code = ?", (data.role,))
    if not prof:
        raise HTTPException(422, "Profil inconnu")
    perms = data.permissions if data.permissions is not None else [x for x in prof["permissions"].split(",") if x]
    if data.role == "lecture" and perms:
        raise HTTPException(422, "Un compte « Lecture seule » ne peut pas avoir de droits de modification")
    return ",".join(p for p in config.PERMISSIONS if p in perms), data.job_title_id


@router.post("/users", status_code=201)
def create_user(data: UserIn, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    if not data.password:
        raise HTTPException(422, "Mot de passe requis (6 caractères minimum)")
    if one(conn, "SELECT id FROM users WHERE username = ? COLLATE NOCASE", (data.username,)):
        raise HTTPException(409, "Cet identifiant existe déjà")
    color = data.color or db.next_color({r[0] for r in conn.execute("SELECT color FROM users")})
    perms, job = _perms_and_title(conn, data)
    cur = conn.execute(
        "INSERT INTO users(username, full_name, password_hash, role, active, must_change_password, color,"
        " permissions, job_title_id) VALUES (?,?,?,?,?,1,?,?,?)",
        (data.username, data.full_name, hash_password(data.password), data.role, int(data.active), color,
         perms, job),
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
    perms, job = _perms_and_title(conn, data)
    conn.execute("UPDATE users SET username=?, full_name=?, role=?, active=?, color=?, permissions=?, job_title_id=?"
                 " WHERE id=?",
                 (data.username, data.full_name, data.role, int(data.active), data.color or existing["color"],
                  perms, job, user_id))
    if data.password:
        conn.execute("UPDATE users SET password_hash=?, must_change_password=1 WHERE id=?",
                     (hash_password(data.password), user_id))
    if not data.active:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    audit(conn, user, "modification", "utilisateur", user_id, f"{data.username} ({data.role}) droits : {perms or 'aucun'}")
    conn.commit()
    hub.notify("users", user["username"])
    return _public_user(one(conn, "SELECT * FROM users WHERE id = ?", (user_id,)) or {})


# ------------------------------------------------------------------ Créneaux / écrans

@router.get("/slots")
def list_slots(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    return rows(conn.execute("SELECT * FROM slots ORDER BY " + logic.SLOT_ORDER))


def _check_slot(conn: sqlite3.Connection, data: SlotIn) -> None:
    sup = one(conn, "SELECT name FROM ref_items WHERE kind = 'supports' AND code = ?", (data.media,))
    if not sup:
        raise HTTPException(422, f"Support inconnu : {data.media}")
    cat = one(conn, "SELECT name, parent FROM ref_items WHERE kind = 'slot_categories' AND code = ?", (data.category,))
    if not cat:
        raise HTTPException(422, f"Catégorie d'écran inconnue : {data.category}")
    if cat["parent"] and cat["parent"] != data.media:
        raise HTTPException(422, f"La catégorie « {cat['name']} » est réservée à un autre support que « {sup['name']} »")


@router.post("/slots", status_code=201)
def create_slot(data: SlotIn, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _check_slot(conn, data)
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
    _check_slot(conn, data)
    used = one(conn, "SELECT p.title FROM placements pl JOIN productions p ON p.id = pl.production_id"
                     " WHERE pl.slot_id = ? AND p.media != ?", (slot_id, data.media))
    if used:
        raise HTTPException(409, f"Écran utilisé par « {used['title']} » d'un autre support : impossible de changer son support")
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
