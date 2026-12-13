"""Messagerie entre utilisateurs (messages, fichiers) et réunions par chat avec compte rendu PDF."""
from __future__ import annotations

import mimetypes
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import config, db
from .db import get_db, get_setting, one, rows
from .realtime import hub
from .security import ADMIN, CAN_REUNIONS, audit, current_user, has_perm

router = APIRouter(prefix="/api")

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conv TEXT NOT NULL,                 -- dm:<id1>:<id2> (id1 < id2) ou m:<id réunion>
    sender_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'msg',   -- msg ou system (début, fin, durée modifiée…)
    body TEXT NOT NULL DEFAULT '',
    file_path TEXT,
    file_name TEXT,
    file_mime TEXT,
    file_size INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_chat_conv ON chat_messages(conv, id);
CREATE TABLE IF NOT EXISTS chat_reads (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    conv TEXT NOT NULL,
    last_id INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, conv)
);
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    agenda TEXT NOT NULL DEFAULT '',
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    started_at TEXT NOT NULL,
    duration_min INTEGER NOT NULL,
    ends_at TEXT NOT NULL,
    ended_at TEXT,
    ended_by TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'EN_COURS',  -- EN_COURS ou TERMINEE
    pdf_path TEXT
);
CREATE TABLE IF NOT EXISTS meeting_members (
    meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    joined_at TEXT,                     -- présent : a ouvert la réunion ou écrit pendant la réunion
    PRIMARY KEY (meeting_id, user_id)
);
"""


def ensure_schema() -> None:
    with db.session() as conn:
        conn.executescript(SCHEMA)
        # v3.1 : photo de profil
        if "avatar" not in {r[1] for r in conn.execute("PRAGMA table_info(users)")}:
            conn.execute("ALTER TABLE users ADD COLUMN avatar TEXT")
        # v3.0 : nouveau droit « reunions », donné une fois aux commerciaux (profil d'origine et utilisateurs)
        if not one(conn, "SELECT value FROM settings WHERE key = 'perm_reunions_seeded'"):
            conn.execute("UPDATE users SET permissions = permissions || CASE WHEN permissions = '' THEN 'reunions'"
                         " ELSE ',reunions' END WHERE role = 'commercial' AND permissions NOT LIKE '%reunions%'")
            conn.execute("UPDATE profiles SET permissions = permissions || CASE WHEN permissions = '' THEN 'reunions'"
                         " ELSE ',reunions' END WHERE code = 'commercial' AND permissions NOT LIKE '%reunions%'")
            conn.execute("INSERT INTO settings(key, value) VALUES ('perm_reunions_seeded', '1')")
        conn.commit()


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _who(u: dict[str, Any]) -> str:
    return u.get("full_name") or u["username"]


def dm_conv(a: int, b: int) -> str:
    x, y = sorted((a, b))
    return f"dm:{x}:{y}"


def _users_map(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    return {u["id"]: u for u in rows(conn.execute(
        "SELECT u.id, u.username, u.full_name, u.color, u.role, u.active, u.avatar, j.name AS job_title FROM users u"
        " LEFT JOIN ref_items j ON j.id = u.job_title_id"))}


def _msg_out(m: dict[str, Any], users: dict[int, dict[str, Any]]) -> dict[str, Any]:
    u = users.get(m["sender_id"] or 0, {})
    out = {k: m[k] for k in ("id", "conv", "sender_id", "kind", "body", "file_name", "file_mime", "file_size", "created_at")}
    out["sender"] = u.get("full_name") or u.get("username") or ""
    out["color"] = u.get("color") or "#64748b"
    out["avatar"] = avatar_version(u.get("avatar"))
    out["has_file"] = bool(m["file_path"])
    return out


def _mark_read(conn: sqlite3.Connection, user_id: int, conv: str, notify: bool = False) -> None:
    last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM chat_messages WHERE conv = ?", (conv,)).fetchone()[0]
    before = conn.execute("SELECT last_id FROM chat_reads WHERE user_id = ? AND conv = ?", (user_id, conv)).fetchone()
    conn.execute("INSERT INTO chat_reads(user_id, conv, last_id) VALUES (?,?,?) ON CONFLICT(user_id, conv)"
                 " DO UPDATE SET last_id = MAX(last_id, excluded.last_id)", (user_id, conv, last))
    conn.commit()
    # accusé de lecture : l'expéditeur voit « Lu » sur ses messages
    if notify and conv.startswith("dm:") and (not before or before[0] < last):
        others = {int(x) for x in conv.split(":")[1:]} - {user_id}
        hub.push(others, {"type": "chat", "conv": conv, "read_by": user_id, "last_id": last})


def _read_by_other(conn: sqlite3.Connection, conv: str, user_id: int) -> int:
    """Dernier message lu par l'autre membre d'une conversation privée."""
    others = [int(x) for x in conv.split(":")[1:] if int(x) != user_id]
    if not others:
        return 0
    r = conn.execute("SELECT last_id FROM chat_reads WHERE user_id = ? AND conv = ?", (others[0], conv)).fetchone()
    return r[0] if r else 0


# ------------------------------------------------------------------ Taille des pièces jointes et photo de profil

def max_file_mb(conn: sqlite3.Connection) -> int:
    """Taille maximale d'une pièce jointe, fixée par l'administrateur (0 = sans limite)."""
    try:
        return max(0, int(get_setting(conn, "chat_max_file_mb", str(config.CHAT_MAX_FILE_MB))))
    except ValueError:
        return 0


def avatar_version(name: Optional[str]) -> Optional[int]:
    """Numéro de version de la photo (sert à rafraîchir l'image dans les navigateurs), None sans photo."""
    if not name:
        return None
    try:
        return int(Path(name).stem.rsplit("-", 1)[-1])
    except ValueError:
        return 1


def _messages(conn: sqlite3.Connection, conv: str, before: Optional[int] = None, limit: int = 200) -> list[dict[str, Any]]:
    sql, params = "SELECT * FROM chat_messages WHERE conv = ?", [conv]
    if before:
        sql += " AND id < ?"
        params.append(before)
    items = rows(conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*params, min(max(limit, 1), 500))))
    users = _users_map(conn)
    return [_msg_out(m, users) for m in reversed(items)]


async def _save_file(up: UploadFile, limit_mb: int = 0) -> tuple[str, str, str, int]:
    folder = config.CHAT_DIR / datetime.now().strftime("%Y/%m")
    folder.mkdir(parents=True, exist_ok=True)
    name = up.filename or "fichier"
    ext = Path(name).suffix.lower()[:10]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(name).stem)[:50].strip("-.") or "fichier"
    dest = folder / f"{datetime.now().strftime('%d-%H%M%S')}-{stem}{ext}"
    n = 1
    while dest.exists():
        dest = folder / f"{datetime.now().strftime('%d-%H%M%S')}-{stem}-{n}{ext}"
        n += 1
    limit, size = limit_mb * 1024 * 1024, 0
    with dest.open("wb") as out:
        while chunk := await up.read(1024 * 1024):
            size += len(chunk)
            if limit and size > limit:
                out.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, f"Fichier trop volumineux : l'administrateur a fixé la limite à {limit_mb} Mo")
            out.write(chunk)
    mime = up.content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
    return dest.relative_to(config.CHAT_DIR).as_posix(), name[:200], mime, size


async def _post(conn: sqlite3.Connection, conv: str, user: dict[str, Any], body: str,
                file: Optional[UploadFile]) -> dict[str, Any]:
    body = (body or "").strip()[:5000]
    if file is not None and not (file.filename or ""):
        file = None
    if not body and file is None:
        raise HTTPException(422, "Message vide")
    fpath = fname = fmime = None
    fsize = None
    if file is not None:
        fpath, fname, fmime, fsize = await _save_file(file, max_file_mb(conn))
    cur = conn.execute("INSERT INTO chat_messages(conv, sender_id, body, file_path, file_name, file_mime, file_size)"
                       " VALUES (?,?,?,?,?,?,?)", (conv, user["id"], body, fpath, fname, fmime, fsize))
    conn.commit()
    _mark_read(conn, user["id"], conv)
    m = one(conn, "SELECT * FROM chat_messages WHERE id = ?", (cur.lastrowid,))
    return _msg_out(m, _users_map(conn))


def _system(conn: sqlite3.Connection, conv: str, text: str) -> None:
    conn.execute("INSERT INTO chat_messages(conv, kind, body) VALUES (?, 'system', ?)", (conv, text))


# ------------------------------------------------------------------ Messagerie privée

@router.get("/chat/users")
def chat_users(user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    online = hub.online_ids()
    return [{"id": u["id"], "name": u["full_name"] or u["username"], "username": u["username"], "color": u["color"],
             "job_title": u["job_title"] or "", "online": u["id"] in online, "avatar": avatar_version(u["avatar"])}
            for u in sorted(_users_map(conn).values(), key=lambda x: (x["full_name"] or x["username"]).lower())
            if u["active"] and u["id"] != user["id"]]


def _unread(conn: sqlite3.Connection, user_id: int, conv: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM chat_messages WHERE conv = ? AND kind = 'msg' AND COALESCE(sender_id, 0) != ?"
        " AND id > COALESCE((SELECT last_id FROM chat_reads WHERE user_id = ? AND conv = ?), 0)",
        (conv, user_id, user_id, conv)).fetchone()[0]


@router.get("/chat/conversations")
def conversations(user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    uid = user["id"]
    users = _users_map(conn)
    online = hub.online_ids()
    out = []
    for r in conn.execute("SELECT conv, MAX(id) AS last_id FROM chat_messages WHERE conv LIKE 'dm:%' AND"
                          " (conv LIKE ? OR conv LIKE ?) GROUP BY conv", (f"dm:{uid}:%", f"dm:%:{uid}")):
        a, b = (int(x) for x in r["conv"].split(":")[1:])
        if uid not in (a, b):
            continue
        other = users.get(b if a == uid else a)
        if not other:
            continue
        last = _msg_out(one(conn, "SELECT * FROM chat_messages WHERE id = ?", (r["last_id"],)), users)
        out.append({"conv": r["conv"], "user_id": other["id"], "name": other["full_name"] or other["username"],
                    "color": other["color"], "job_title": other["job_title"] or "", "online": other["id"] in online,
                    "avatar": avatar_version(other["avatar"]),
                    "last": last, "unread": _unread(conn, uid, r["conv"])})
    return sorted(out, key=lambda c: c["last"]["id"], reverse=True)


@router.get("/chat/unread")
def unread(user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, int]:
    finalize_due(conn)
    uid = user["id"]
    dm = sum(_unread(conn, uid, r[0]) for r in conn.execute(
        "SELECT DISTINCT conv FROM chat_messages WHERE conv LIKE ? OR conv LIKE ?", (f"dm:{uid}:%", f"dm:%:{uid}")))
    active = conn.execute("SELECT COUNT(*) FROM meetings m JOIN meeting_members mm ON mm.meeting_id = m.id"
                          " WHERE mm.user_id = ? AND m.status = 'EN_COURS'", (uid,)).fetchone()[0]
    return {"messages": dm, "meetings": active}


def _other(conn: sqlite3.Connection, user: dict, other_id: int) -> dict[str, Any]:
    o = one(conn, "SELECT id, username, full_name, color, active, avatar FROM users WHERE id = ?", (other_id,))
    if not o or other_id == user["id"]:
        raise HTTPException(404, "Destinataire introuvable")
    return o


@router.get("/chat/dm/{other_id}")
def dm_messages(other_id: int, before: Optional[int] = None, user: dict = Depends(current_user),
                conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    o = _other(conn, user, other_id)
    conv = dm_conv(user["id"], other_id)
    msgs = _messages(conn, conv, before)
    _mark_read(conn, user["id"], conv, notify=True)
    return {"conv": conv, "user": {"id": o["id"], "name": o["full_name"] or o["username"], "color": o["color"],
                                   "online": o["id"] in hub.online_ids(), "avatar": avatar_version(o["avatar"])},
            "messages": msgs, "read_by_other": _read_by_other(conn, conv, user["id"]), "max_file_mb": max_file_mb(conn)}


@router.post("/chat/dm/{other_id}", status_code=201)
async def dm_send(other_id: int, body: str = Form(""), file: Optional[UploadFile] = File(None),
                  user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    o = _other(conn, user, other_id)
    if not o["active"]:
        raise HTTPException(409, "Ce compte est désactivé")
    conv = dm_conv(user["id"], other_id)
    m = await _post(conn, conv, user, body, file)
    hub.push({user["id"], other_id}, {"type": "chat", "conv": conv, "message": m, "from_id": user["id"],
                                       "from": _who(user)})
    return m


@router.post("/chat/read")
def mark_read(conv: str, user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    _check_conv(conn, user, conv)
    _mark_read(conn, user["id"], conv, notify=True)
    return {"ok": True}


def _check_conv(conn: sqlite3.Connection, user: dict, conv: str) -> None:
    if conv.startswith("dm:"):
        if user["id"] not in (int(x) for x in conv.split(":")[1:]):
            raise HTTPException(403, "Conversation privée")
    elif conv.startswith("m:"):
        _meeting_access(conn, user, int(conv[2:]))
    else:
        raise HTTPException(404, "Conversation inconnue")


@router.get("/chat/files/{msg_id}")
def chat_file(msg_id: int, inline: bool = False, user: dict = Depends(current_user),
              conn: sqlite3.Connection = Depends(get_db)) -> FileResponse:
    m = one(conn, "SELECT * FROM chat_messages WHERE id = ?", (msg_id,))
    if not m or not m["file_path"]:
        raise HTTPException(404, "Fichier introuvable")
    _check_conv(conn, user, m["conv"])
    path = (config.CHAT_DIR / m["file_path"]).resolve()
    if config.CHAT_DIR.resolve() not in path.parents or not path.exists():
        raise HTTPException(404, "Fichier introuvable sur le serveur")
    return FileResponse(path, filename=m["file_name"], media_type=m["file_mime"] or "application/octet-stream",
                        content_disposition_type="inline" if inline else "attachment")


# ------------------------------------------------------------------ Réunions

class MeetingIn(BaseModel):
    agenda: str = Field(default="", max_length=2000)
    member_ids: list[int] = Field(default_factory=list)
    duration_min: Optional[int] = Field(default=None, ge=5, le=600)


class DurationIn(BaseModel):
    duration_min: int = Field(ge=5, le=600)


def _meeting(conn: sqlite3.Connection, mid: int) -> dict[str, Any]:
    m = one(conn, "SELECT m.*, COALESCE(u.full_name, u.username) AS organizer FROM meetings m"
                  " LEFT JOIN users u ON u.id = m.created_by WHERE m.id = ?", (mid,))
    if not m:
        raise HTTPException(404, "Réunion introuvable")
    m["members"] = rows(conn.execute(
        "SELECT mm.user_id, mm.joined_at, COALESCE(u.full_name, u.username) AS name, u.color, u.avatar, j.name AS job_title"
        " FROM meeting_members mm JOIN users u ON u.id = mm.user_id LEFT JOIN ref_items j ON j.id = u.job_title_id"
        " WHERE mm.meeting_id = ? ORDER BY name COLLATE NOCASE", (mid,)))
    for x in m["members"]:
        x["avatar"] = avatar_version(x["avatar"])
    m["present"] = sum(1 for x in m["members"] if x["joined_at"])
    if m["status"] == "EN_COURS":
        m["seconds_left"] = max(0, int((datetime.fromisoformat(m["ends_at"]) - _now()).total_seconds()))
    m["conv"] = f"m:{mid}"
    m["has_pdf"] = m["status"] == "TERMINEE"
    return m


def _meeting_access(conn: sqlite3.Connection, user: dict, mid: int) -> dict[str, Any]:
    m = _meeting(conn, mid)
    member = any(x["user_id"] == user["id"] for x in m["members"])
    if not (member or user["role"] == "admin" or (m["status"] == "TERMINEE" and has_perm(user, "reunions"))):
        raise HTTPException(403, "Vous ne participez pas à cette réunion")
    m["is_member"] = member
    return m


def _member_ids(m: dict[str, Any]) -> set[int]:
    return {x["user_id"] for x in m["members"]}


def finalize(conn: sqlite3.Connection, mid: int, by: str) -> None:
    m = one(conn, "SELECT * FROM meetings WHERE id = ?", (mid,))
    if not m or m["status"] != "EN_COURS":
        return
    now = _now()
    end = min(now, datetime.fromisoformat(m["ends_at"])) if by == "durée écoulée" else now
    _system(conn, f"m:{mid}", "Fin de la réunion (durée écoulée)" if by == "durée écoulée" else f"Fin de la réunion décidée par {by}")
    conn.execute("UPDATE meetings SET status = 'TERMINEE', ended_at = ?, ended_by = ? WHERE id = ?", (_fmt(end), by, mid))
    conn.commit()
    try:
        build_pdf(conn, mid)
    except Exception as exc:  # le PDF sera recréé à la demande
        print(f"[réunion {mid}] PDF non créé : {exc}")
    full = _meeting(conn, mid)
    hub.push(_member_ids(full), {"type": "chat", "conv": f"m:{mid}", "meeting_ended": mid})
    hub.notify("meetings", by)


def finalize_due(conn: sqlite3.Connection) -> int:
    """Termine les réunions dont la durée est écoulée (appelé régulièrement par le serveur)."""
    due = [r[0] for r in conn.execute("SELECT id FROM meetings WHERE status = 'EN_COURS' AND ends_at <= ?", (_fmt(_now()),))]
    for mid in due:
        finalize(conn, mid, "durée écoulée")
    return len(due)


def _join(conn: sqlite3.Connection, mid: int, uid: int) -> bool:
    cur = conn.execute("UPDATE meeting_members SET joined_at = ? WHERE meeting_id = ? AND user_id = ? AND joined_at IS NULL",
                       (_fmt(_now()), mid, uid))
    conn.commit()
    return cur.rowcount > 0


@router.get("/meetings")
def list_meetings(user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    finalize_due(conn)
    see_all = user["role"] == "admin" or has_perm(user, "reunions")
    ids = [r[0] for r in conn.execute(
        "SELECT m.id FROM meetings m WHERE m.status = 'EN_COURS' AND (? OR EXISTS (SELECT 1 FROM meeting_members mm"
        " WHERE mm.meeting_id = m.id AND mm.user_id = ?)) ORDER BY m.started_at DESC", (int(user["role"] == "admin"), user["id"]))]
    active = [_meeting(conn, i) for i in ids]
    for m in active:
        m["unread"] = _unread(conn, user["id"], m["conv"])
        m["is_member"] = any(x["user_id"] == user["id"] for x in m["members"])
    past_ids = [r[0] for r in conn.execute(
        "SELECT m.id FROM meetings m WHERE m.status = 'TERMINEE' AND (? OR EXISTS (SELECT 1 FROM meeting_members mm"
        " WHERE mm.meeting_id = m.id AND mm.user_id = ?)) ORDER BY m.started_at DESC LIMIT 500", (int(see_all), user["id"]))]
    return {"active": active, "past": [_meeting(conn, i) for i in past_ids], "can_create": has_perm(user, "reunions"),
            "can_manage": user["role"] == "admin", "default_duration": config.MEETING_DEFAULT_MIN}


@router.post("/meetings", status_code=201)
def create_meeting(data: MeetingIn, user: dict = Depends(CAN_REUNIONS), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    ids = {i for i in data.member_ids if i != user["id"]}
    if not ids:
        raise HTTPException(422, "Choisissez au moins un participant")
    found = {r[0] for r in conn.execute(f"SELECT id FROM users WHERE active = 1 AND id IN ({','.join('?' * len(ids))})", list(ids))}
    if found != ids:
        raise HTTPException(422, "Participant inconnu ou désactivé")
    # la durée est fixée par l'administrateur ; les autres organisateurs ont la durée par défaut (modifiable par lui)
    dur = data.duration_min if (user["role"] == "admin" and data.duration_min) else config.MEETING_DEFAULT_MIN
    start = _now()
    cur = conn.execute("INSERT INTO meetings(title, agenda, created_by, started_at, duration_min, ends_at) VALUES (?,?,?,?,?,?)",
                       (config.MEETING_TITLE, data.agenda.strip(), user["id"], _fmt(start), dur, _fmt(start + timedelta(minutes=dur))))
    mid = cur.lastrowid
    conn.executemany("INSERT INTO meeting_members(meeting_id, user_id) VALUES (?,?)", [(mid, i) for i in ids | {user['id']}])
    conn.execute("UPDATE meeting_members SET joined_at = ? WHERE meeting_id = ? AND user_id = ?", (_fmt(start), mid, user["id"]))
    _system(conn, f"m:{mid}", f"Réunion ouverte par {_who(user)} — durée prévue : {dur} min"
                              + (f" — ordre du jour : {data.agenda.strip()}" if data.agenda.strip() else ""))
    audit(conn, user, "création", "réunion", mid, f"{len(ids) + 1} participant(s), {dur} min")
    conn.commit()
    m = _meeting(conn, mid)
    hub.push(_member_ids(m), {"type": "chat", "conv": m["conv"], "meeting_started": mid, "from": _who(user),
                              "from_id": user["id"]})
    hub.notify("meetings", _who(user))
    return m


@router.get("/meetings/{mid}")
def get_meeting(mid: int, user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    finalize_due(conn)
    m = _meeting_access(conn, user, mid)
    if m["status"] == "EN_COURS" and m["is_member"] and _join(conn, mid, user["id"]):
        _system(conn, m["conv"], f"{_who(user)} a rejoint la réunion")
        conn.commit()
        m = _meeting_access(conn, user, mid)
        hub.push(_member_ids(m), {"type": "chat", "conv": m["conv"], "presence": mid})
    m["messages"] = _messages(conn, m["conv"], limit=500)
    m["can_manage"] = user["role"] == "admin" and m["status"] == "EN_COURS"
    m["max_file_mb"] = max_file_mb(conn)
    _mark_read(conn, user["id"], m["conv"])
    return m


@router.post("/meetings/{mid}/messages", status_code=201)
async def meeting_send(mid: int, body: str = Form(""), file: Optional[UploadFile] = File(None),
                       user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    finalize_due(conn)
    m = _meeting_access(conn, user, mid)
    if m["status"] != "EN_COURS":
        raise HTTPException(409, "La réunion est terminée")
    if not m["is_member"]:
        raise HTTPException(403, "Seuls les participants peuvent écrire dans la réunion")
    _join(conn, mid, user["id"])
    msg = await _post(conn, m["conv"], user, body, file)
    hub.push(_member_ids(m), {"type": "chat", "conv": m["conv"], "message": msg, "from_id": user["id"], "from": _who(user)})
    return msg


@router.put("/meetings/{mid}/duration")
def set_duration(mid: int, data: DurationIn, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    m = _meeting(conn, mid)
    if m["status"] != "EN_COURS":
        raise HTTPException(409, "La réunion est terminée")
    ends = datetime.fromisoformat(m["started_at"]) + timedelta(minutes=data.duration_min)
    if ends <= _now():
        raise HTTPException(422, "Cette durée est déjà dépassée : utilisez « Mettre fin à la réunion »")
    conn.execute("UPDATE meetings SET duration_min = ?, ends_at = ? WHERE id = ?", (data.duration_min, _fmt(ends), mid))
    _system(conn, m["conv"], f"Durée de la réunion fixée à {data.duration_min} min par {_who(user)} (fin à {ends.strftime('%H:%M')})")
    audit(conn, user, "modification", "réunion", mid, f"durée {data.duration_min} min")
    conn.commit()
    m = _meeting(conn, mid)
    hub.push(_member_ids(m), {"type": "chat", "conv": m["conv"], "meeting_updated": mid})
    return m


@router.post("/meetings/{mid}/end")
def end_meeting(mid: int, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    m = _meeting(conn, mid)
    if m["status"] != "EN_COURS":
        raise HTTPException(409, "La réunion est déjà terminée")
    finalize(conn, mid, _who(user))
    audit(conn, user, "fin", "réunion", mid, "")
    conn.commit()
    return _meeting(conn, mid)


@router.get("/meetings/{mid}/pdf")
def meeting_pdf(mid: int, user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> FileResponse:
    m = _meeting_access(conn, user, mid)
    if m["status"] != "TERMINEE":
        raise HTTPException(409, "Le compte rendu sera disponible à la fin de la réunion")
    path = config.MEETING_DIR / m["pdf_path"] if m["pdf_path"] else None
    if not path or not path.exists():
        path = build_pdf(conn, mid)
    day = m["started_at"][:10]
    return FileResponse(path, filename=f"Reunion-service-commercial-{day}-{mid}.pdf", media_type="application/pdf",
                        content_disposition_type="inline")


def build_pdf(conn: sqlite3.Connection, mid: int) -> Path:
    from .minutes import render_minutes

    m = _meeting(conn, mid)
    msgs = _messages(conn, m["conv"], limit=5000)
    start = datetime.fromisoformat(m["started_at"])
    folder = config.MEETING_DIR / start.strftime("%Y")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"reunion-{start.strftime('%Y-%m-%d-%Hh%M')}-{mid}.pdf"
    station = (one(conn, "SELECT value FROM settings WHERE key = 'station_name'") or {}).get("value", "")
    render_minutes(path, m, msgs, station)
    conn.execute("UPDATE meetings SET pdf_path = ? WHERE id = ?", (path.relative_to(config.MEETING_DIR).as_posix(), mid))
    conn.commit()
    return path


# ------------------------------------------------------------------ Réglages, profil et messages reçus hors connexion

class ChatSettingsIn(BaseModel):
    max_file_mb: int = Field(default=0, ge=0, le=100_000)  # 0 = sans limite


@router.get("/chat/settings")
def chat_settings(_: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, int]:
    return {"max_file_mb": max_file_mb(conn)}


@router.put("/chat/settings")
def set_chat_settings(data: ChatSettingsIn, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, int]:
    conn.execute("INSERT INTO settings(key, value) VALUES ('chat_max_file_mb', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (str(data.max_file_mb),))
    audit(conn, user, "paramètres", "messagerie", None,
          f"pièces jointes : {data.max_file_mb} Mo maximum" if data.max_file_mb else "pièces jointes : sans limite")
    conn.commit()
    return {"max_file_mb": data.max_file_mb}


@router.get("/profile/me")
def profile_me(user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    u = one(conn, "SELECT id, username, full_name, color, avatar FROM users WHERE id = ?", (user["id"],)) or {}
    return {"id": u.get("id"), "name": u.get("full_name") or u.get("username"), "color": u.get("color"),
            "avatar": avatar_version(u.get("avatar"))}


def _set_avatar(conn: sqlite3.Connection, uid: int, name: Optional[str]) -> None:
    old = one(conn, "SELECT avatar FROM users WHERE id = ?", (uid,))
    if old and old["avatar"]:
        (config.AVATAR_DIR / old["avatar"]).unlink(missing_ok=True)
    conn.execute("UPDATE users SET avatar = ? WHERE id = ?", (name, uid))
    conn.commit()


def _target(user: dict, user_id: Optional[int]) -> int:
    if user_id and user_id != user["id"]:
        if user["role"] != "admin":
            raise HTTPException(403, "Seul l'administrateur peut changer la photo d'un autre utilisateur")
        return user_id
    return user["id"]


@router.post("/profile/avatar")
async def upload_avatar(file: UploadFile = File(...), user_id: Optional[int] = None, user: dict = Depends(current_user),
                        conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    uid = _target(user, user_id)
    if not one(conn, "SELECT id FROM users WHERE id = ?", (uid,)):
        raise HTTPException(404, "Utilisateur introuvable")
    data = await file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(413, "Photo trop lourde (5 Mo maximum)")
    kind = {b"\xff\xd8": ".jpg", b"\x89P": ".png", b"RI": ".webp"}.get(data[:2])
    if not kind or (kind == ".webp" and data[8:12] != b"WEBP"):
        raise HTTPException(422, "Choisissez une photo (JPEG, PNG ou WebP)")
    config.AVATAR_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uid}-{int(datetime.now().timestamp() * 1000)}{kind}"
    (config.AVATAR_DIR / name).write_bytes(data)
    _set_avatar(conn, uid, name)
    audit(conn, user, "photo de profil", "utilisateur", uid, "")
    conn.commit()
    hub.notify("users", _who(user))
    return {"avatar": avatar_version(name)}


@router.delete("/profile/avatar")
def delete_avatar(user_id: Optional[int] = None, user: dict = Depends(current_user),
                  conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    uid = _target(user, user_id)
    _set_avatar(conn, uid, None)
    hub.notify("users", _who(user))
    return {"avatar": None}


@router.get("/avatars/{user_id}")
def get_avatar(user_id: int, _: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> FileResponse:
    u = one(conn, "SELECT avatar FROM users WHERE id = ?", (user_id,))
    path = config.AVATAR_DIR / u["avatar"] if u and u["avatar"] else None
    if not path or not path.exists():
        raise HTTPException(404, "Pas de photo")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000"})


@router.get("/chat/pending")
def pending(user: dict = Depends(current_user), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Ce qui est arrivé pendant que l'utilisateur était déconnecté : messages non lus et réunions qui l'attendent."""
    finalize_due(conn)
    convs = [c for c in conversations(user, conn) if c["unread"]]
    ids = [r[0] for r in conn.execute(
        "SELECT m.id FROM meetings m JOIN meeting_members mm ON mm.meeting_id = m.id WHERE mm.user_id = ?"
        " AND mm.joined_at IS NULL AND m.status = 'EN_COURS' ORDER BY m.started_at", (user["id"],))]
    return {"conversations": convs, "meetings": [_meeting(conn, i) for i in ids]}
