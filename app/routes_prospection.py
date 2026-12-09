"""Planning de prospection commerciale : rendez-vous, comptes rendus et résultats."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException

from . import config, logic
from .db import get_db, one, rows
from .realtime import hub
from .schemas import VisitIn, VisitReportIn
from .security import ANY_ROLE, COMMERCIAL, audit

router = APIRouter(prefix="/api/prospection")

VISIT_SELECT = """
SELECT v.*, u.full_name AS commercial_name, u.username AS commercial_username, u.color AS commercial_color,
       cl.name AS client_name
FROM prospect_visits v
JOIN users u ON u.id = v.user_id
LEFT JOIN clients cl ON cl.id = v.client_id
"""


def _ds(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


def _enrich(v: dict[str, Any]) -> dict[str, Any]:
    v["target"] = v.get("client_name") or v.get("prospect_name") or "—"
    v["commercial"] = v.get("commercial_name") or v.get("commercial_username")
    v["is_prospect"] = not v.get("client_id")
    v["result_label"] = config.VISIT_RESULT_LABELS.get(v.get("result") or "", "")
    d = logic.parse_date(v.get("visit_date"))
    # Rendez-vous passé sans compte rendu : à compléter par le commercial
    v["report_due"] = v["status"] == "PREVUE" and d is not None and d < logic.today()
    return v


def _get(conn: sqlite3.Connection, visit_id: int) -> dict[str, Any]:
    v = one(conn, VISIT_SELECT + " WHERE v.id = ?", (visit_id,))
    if not v:
        raise HTTPException(404, "Rendez-vous introuvable")
    return _enrich(v)


def _check_owner(v: dict[str, Any], user: dict) -> None:
    if user["role"] != "admin" and v["user_id"] != user["id"]:
        raise HTTPException(403, "Seul le commercial concerné (ou un administrateur) peut modifier ce rendez-vous")


def _done(conn: sqlite3.Connection, user: dict, action: str, visit_id: int, details: str) -> None:
    audit(conn, user, action, "prospection", visit_id, details)
    conn.commit()
    hub.notify("prospection", user.get("full_name") or user["username"])


def _resolve_commercial(conn: sqlite3.Connection, data: VisitIn, user: dict) -> int:
    if user["role"] != "admin" or not data.user_id:
        return user["id"]
    u = one(conn, "SELECT id, role, active FROM users WHERE id = ?", (data.user_id,))
    if not u or not u["active"] or u["role"] not in ("admin", "commercial"):
        raise HTTPException(422, "Commercial inconnu ou inactif")
    return u["id"]


def _check_client(conn: sqlite3.Connection, client_id: Optional[int]) -> None:
    if client_id and not one(conn, "SELECT id FROM clients WHERE id = ?", (client_id,)):
        raise HTTPException(422, "Client inexistant")


@router.get("/commercials")
def commercials(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    """Commerciaux (et administrateurs) avec leur couleur, pour la légende du planning."""
    return rows(conn.execute(
        "SELECT id, username, full_name, role, color FROM users WHERE active = 1 AND role IN ('commercial','admin')"
        " ORDER BY role = 'admin', full_name COLLATE NOCASE"))


@router.get("/visits")
def list_visits(start: Optional[date] = None, end: Optional[date] = None, user_id: Optional[int] = None,
                result: Optional[str] = None, status: Optional[str] = None, _: dict = Depends(ANY_ROLE),
                conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    start = start or logic.today() - timedelta(days=logic.today().weekday())
    end = end or start + timedelta(days=6)
    if end < start:
        start, end = end, start
    sql = VISIT_SELECT + " WHERE v.visit_date BETWEEN ? AND ?"
    params: list[Any] = [start.isoformat(), end.isoformat()]
    if user_id:
        sql += " AND v.user_id = ?"
        params.append(user_id)
    if result in config.VISIT_RESULTS:
        sql += " AND v.result = ?"
        params.append(result)
    elif result == "AUCUN":
        sql += " AND v.result IS NULL"
    if status in config.VISIT_STATUSES:
        sql += " AND v.status = ?"
        params.append(status)
    visits = [_enrich(v) for v in rows(conn.execute(sql + " ORDER BY v.visit_date, v.visit_time = '', v.visit_time", params))]

    stats: dict[int, dict[str, Any]] = {}
    for v in visits:
        st = stats.setdefault(v["user_id"], {"user_id": v["user_id"], "commercial": v["commercial"],
                                             "color": v["commercial_color"], "total": 0, "prevues": 0,
                                             "realisees": 0, "annulees": 0, "BON": 0, "PROMESSE": 0,
                                             "MAUVAIS": 0, "a_completer": 0})
        st["total"] += 1
        st[{"PREVUE": "prevues", "REALISEE": "realisees", "ANNULEE": "annulees"}[v["status"]]] += 1
        if v["result"]:
            st[v["result"]] += 1
        if v["report_due"]:
            st["a_completer"] += 1
    return {"start": start.isoformat(), "end": end.isoformat(), "visits": visits,
            "stats": sorted(stats.values(), key=lambda s: (s["commercial"] or "").lower())}


@router.get("/visits/{visit_id}")
def get_visit(visit_id: int, _: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    return _get(conn, visit_id)


@router.post("/visits", status_code=201)
def create_visit(data: VisitIn, user: dict = Depends(COMMERCIAL), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _check_client(conn, data.client_id)
    owner = _resolve_commercial(conn, data, user)
    status = "PREVUE" if data.status == "REALISEE" else data.status  # « réalisée » se fait via le compte rendu
    cur = conn.execute(
        "INSERT INTO prospect_visits(user_id, client_id, prospect_name, contact_name, phone, visit_date, visit_time,"
        " location, objective, status) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (owner, data.client_id, "" if data.client_id else data.prospect_name.strip(), data.contact_name, data.phone,
         _ds(data.visit_date), data.visit_time, data.location, data.objective, status))
    v = _get(conn, cur.lastrowid)
    _done(conn, user, "création", cur.lastrowid, f"{v['target']} le {data.visit_date.isoformat()}")
    return v


@router.put("/visits/{visit_id}")
def update_visit(visit_id: int, data: VisitIn, user: dict = Depends(COMMERCIAL),
                 conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    v = _get(conn, visit_id)
    _check_owner(v, user)
    _check_client(conn, data.client_id)
    owner = _resolve_commercial(conn, data, user) if user["role"] == "admin" and data.user_id else v["user_id"]
    status = data.status
    if status == "REALISEE" and not v["result"]:
        status = v["status"]  # pas de « réalisée » sans compte rendu
    if status != "REALISEE" and v["status"] == "REALISEE":
        conn.execute("UPDATE prospect_visits SET result = NULL WHERE id = ?", (visit_id,))
    conn.execute(
        "UPDATE prospect_visits SET user_id=?, client_id=?, prospect_name=?, contact_name=?, phone=?, visit_date=?,"
        " visit_time=?, location=?, objective=?, status=?, updated_at=datetime('now','localtime') WHERE id=?",
        (owner, data.client_id, "" if data.client_id else data.prospect_name.strip(), data.contact_name, data.phone,
         _ds(data.visit_date), data.visit_time, data.location, data.objective, status, visit_id))
    _done(conn, user, "modification", visit_id, v["target"])
    return _get(conn, visit_id)


@router.post("/visits/{visit_id}/report")
def report_visit(visit_id: int, data: VisitReportIn, user: dict = Depends(COMMERCIAL),
                 conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    v = _get(conn, visit_id)
    _check_owner(v, user)
    conn.execute(
        "UPDATE prospect_visits SET status='REALISEE', result=?, summary=?, next_step=?, follow_up_date=?,"
        " updated_at=datetime('now','localtime') WHERE id=?",
        (data.result, data.summary.strip(), data.next_step, _ds(data.follow_up_date), visit_id))
    _done(conn, user, "compte rendu", visit_id, f"{v['target']} : {config.VISIT_RESULT_LABELS[data.result]}")
    return _get(conn, visit_id)


@router.post("/visits/{visit_id}/create-client")
def visit_to_client(visit_id: int, user: dict = Depends(COMMERCIAL), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Transforme le prospect en fiche client (et rattache le rendez-vous)."""
    v = _get(conn, visit_id)
    _check_owner(v, user)
    if v["client_id"]:
        raise HTTPException(409, "Ce rendez-vous concerne déjà un client existant")
    cur = conn.execute("INSERT INTO clients(name, contact_name, phone, address, notes) VALUES (?,?,?,?,?)",
                       (v["prospect_name"], v["contact_name"], v["phone"], v["location"],
                        f"Créé depuis la prospection de {v['commercial']}"))
    conn.execute("UPDATE prospect_visits SET client_id = ?, prospect_name = '' WHERE id = ?", (cur.lastrowid, visit_id))
    conn.execute("UPDATE prospect_visits SET client_id = ?, prospect_name = '' WHERE client_id IS NULL"
                 " AND prospect_name = ? COLLATE NOCASE", (cur.lastrowid, v["prospect_name"]))
    audit(conn, user, "création", "client", cur.lastrowid, f"{v['prospect_name']} (depuis la prospection)")
    _done(conn, user, "conversion", visit_id, v["prospect_name"])
    hub.notify("clients", user.get("full_name") or user["username"])
    return _get(conn, visit_id)


@router.delete("/visits/{visit_id}")
def delete_visit(visit_id: int, user: dict = Depends(COMMERCIAL), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    v = _get(conn, visit_id)
    _check_owner(v, user)
    conn.execute("DELETE FROM prospect_visits WHERE id = ?", (visit_id,))
    _done(conn, user, "suppression", visit_id, v["target"])
    return {"ok": True}
