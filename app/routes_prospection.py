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
from .security import ANY_ROLE, CAN_PROSPECTION, audit, has_perm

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


def _fd(s: Optional[str]) -> str:
    d = logic.parse_date(s)
    return d.strftime("%d/%m/%Y") if d else "—"


def _hist(conn: sqlite3.Connection, visit_id: int, user: dict, action: str, details: str = "") -> None:
    """Historique du rendez-vous : rien n'est perdu quand on reporte, annule ou corrige un compte rendu."""
    conn.execute("INSERT INTO visit_history(visit_id, user_id, action, details) VALUES (?,?,?,?)",
                 (visit_id, user["id"], action, details[:2000]))


def _done(conn: sqlite3.Connection, user: dict, action: str, visit_id: int, details: str) -> None:
    audit(conn, user, action, "prospection", visit_id, details)
    conn.commit()
    hub.notify("prospection", user.get("full_name") or user["username"])


def _resolve_commercial(conn: sqlite3.Connection, data: VisitIn, user: dict) -> int:
    if user["role"] != "admin" or not data.user_id:
        return user["id"]
    u = one(conn, "SELECT id, role, active, permissions FROM users WHERE id = ?", (data.user_id,))
    if not u or not u["active"] or not has_perm(u, "prospection"):
        raise HTTPException(422, "Commercial inconnu ou inactif")
    return u["id"]


def _check_client(conn: sqlite3.Connection, client_id: Optional[int]) -> None:
    if client_id and not one(conn, "SELECT id FROM clients WHERE id = ?", (client_id,)):
        raise HTTPException(422, "Client inexistant")


@router.get("/commercials")
def commercials(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    """Commerciaux (et administrateurs) avec leur couleur, pour la légende du planning."""
    # Les anciens commerciaux (désactivés) restent listés s'ils ont des rendez-vous : leur historique reste consultable.
    # Sont listées les personnes qui ont le droit « prospection » (coché par l'administrateur).
    items = rows(conn.execute(
        "SELECT u.id, u.username, u.full_name, u.role, u.color, u.active, u.permissions, j.name AS job_title"
        " FROM users u LEFT JOIN ref_items j ON j.id = u.job_title_id"
        " ORDER BY u.active DESC, u.role = 'admin', u.full_name COLLATE NOCASE"))
    with_visits = {r[0] for r in conn.execute("SELECT DISTINCT user_id FROM prospect_visits")}
    out = []
    for u in items:
        if (u["active"] and has_perm(u, "prospection")) or u["id"] in with_visits:
            u.pop("permissions", None)
            out.append(u)
    return out


@router.get("/visits")
def list_visits(start: Optional[date] = None, end: Optional[date] = None, user_id: Optional[int] = None,
                result: Optional[str] = None, status: Optional[str] = None, q: str = "", _: dict = Depends(ANY_ROLE),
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
    if q.strip():  # recherche dans tout l'historique : client, prospect, contact, objet, compte rendu, suite
        like = f"%{q.strip()}%"
        sql += (" AND (cl.name LIKE ? OR v.prospect_name LIKE ? OR v.contact_name LIKE ? OR v.objective LIKE ?"
                " OR v.summary LIKE ? OR v.next_step LIKE ? OR v.location LIKE ?)")
        params += [like] * 7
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
    v = _get(conn, visit_id)
    v["history"] = rows(conn.execute(
        "SELECT h.*, u.full_name, u.username FROM visit_history h LEFT JOIN users u ON u.id = h.user_id"
        " WHERE h.visit_id = ? ORDER BY h.id DESC", (visit_id,)))
    return v


@router.post("/visits", status_code=201)
def create_visit(data: VisitIn, user: dict = Depends(CAN_PROSPECTION), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _check_client(conn, data.client_id)
    owner = _resolve_commercial(conn, data, user)
    status = "PREVUE" if data.status == "REALISEE" else data.status  # « réalisée » se fait via le compte rendu
    cur = conn.execute(
        "INSERT INTO prospect_visits(user_id, client_id, prospect_name, contact_name, phone, visit_date, visit_time,"
        " location, objective, status) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (owner, data.client_id, "" if data.client_id else data.prospect_name.strip(), data.contact_name, data.phone,
         _ds(data.visit_date), data.visit_time, data.location, data.objective, status))
    v = _get(conn, cur.lastrowid)
    _hist(conn, cur.lastrowid, user, "Rendez-vous planifié",
          f"{v['target']} le {_fd(v['visit_date'])}{' à ' + v['visit_time'] if v['visit_time'] else ''}"
          f"{' (pour ' + v['commercial'] + ')' if owner != user['id'] else ''}")
    _done(conn, user, "création", cur.lastrowid, f"{v['target']} le {data.visit_date.isoformat()}")
    return v


@router.put("/visits/{visit_id}")
def update_visit(visit_id: int, data: VisitIn, user: dict = Depends(CAN_PROSPECTION),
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
    nv = _get(conn, visit_id)
    changes: list[tuple[str, str]] = []
    if (v["visit_date"], v["visit_time"]) != (nv["visit_date"], nv["visit_time"]):
        changes.append(("Rendez-vous déplacé", f"du {_fd(v['visit_date'])} {v['visit_time']} au "
                                               f"{_fd(nv['visit_date'])} {nv['visit_time']}".replace("  ", " ").strip()))
    if v["status"] != nv["status"]:
        label = {"ANNULEE": "Rendez-vous annulé", "PREVUE": "Rendez-vous rétabli", "REALISEE": "Marqué réalisé"}[nv["status"]]
        lost = (f"compte rendu retiré : {config.VISIT_RESULT_LABELS.get(v['result'], '')} — {v['summary']}"
                if v["result"] and nv["status"] != "REALISEE" else "")
        changes.append((label, lost))
    if v["target"] != nv["target"]:
        changes.append(("Client / prospect changé", f"{v['target']} → {nv['target']}"))
    if v["user_id"] != nv["user_id"]:
        changes.append(("Commercial changé", f"{v['commercial']} → {nv['commercial']}"))
    if v["objective"] != nv["objective"]:
        changes.append(("Objet modifié", f"ancien : {v['objective'] or '—'}"))
    if (v["contact_name"], v["phone"], v["location"]) != (nv["contact_name"], nv["phone"], nv["location"]):
        changes.append(("Contact / lieu modifiés", f"ancien : {v['contact_name'] or '—'} · {v['phone'] or '—'} · {v['location'] or '—'}"))
    for action, details in changes:
        _hist(conn, visit_id, user, action, details)
    _done(conn, user, "modification", visit_id, v["target"])
    return nv


@router.post("/visits/{visit_id}/report")
def report_visit(visit_id: int, data: VisitReportIn, user: dict = Depends(CAN_PROSPECTION),
                 conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    v = _get(conn, visit_id)
    _check_owner(v, user)
    conn.execute(
        "UPDATE prospect_visits SET status='REALISEE', result=?, summary=?, next_step=?, follow_up_date=?,"
        " updated_at=datetime('now','localtime') WHERE id=?",
        (data.result, data.summary.strip(), data.next_step, _ds(data.follow_up_date), visit_id))
    details = f"{config.VISIT_RESULT_LABELS[data.result]} — {data.summary.strip()}"
    if data.next_step:
        details += f" · Suite : {data.next_step}"
    if v["result"]:  # compte rendu corrigé : on garde la version précédente dans l'historique
        _hist(conn, visit_id, user, "Compte rendu modifié",
              details + f"  [avant : {config.VISIT_RESULT_LABELS[v['result']]} — {v['summary']}]")
    else:
        _hist(conn, visit_id, user, "Compte rendu saisi", details)
    _done(conn, user, "compte rendu", visit_id, f"{v['target']} : {config.VISIT_RESULT_LABELS[data.result]}")
    return _get(conn, visit_id)


@router.post("/visits/{visit_id}/create-client")
def visit_to_client(visit_id: int, user: dict = Depends(CAN_PROSPECTION), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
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
    _hist(conn, visit_id, user, "Prospect devenu client", v["prospect_name"])
    _done(conn, user, "conversion", visit_id, v["prospect_name"])
    hub.notify("clients", user.get("full_name") or user["username"])
    return _get(conn, visit_id)


@router.delete("/visits/{visit_id}")
def delete_visit(visit_id: int, user: dict = Depends(CAN_PROSPECTION), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    v = _get(conn, visit_id)
    _check_owner(v, user)
    # Le planning garde l'historique : un rendez-vous passé ou avec compte rendu ne se supprime pas, on l'annule.
    passed = (logic.parse_date(v["visit_date"]) or logic.today()) < logic.today()
    if user["role"] != "admin" and (v["result"] or passed or v["status"] != "PREVUE"):
        raise HTTPException(409, "Ce rendez-vous fait partie de l'historique : il ne peut pas être supprimé. "
                                 "Utilisez « Modifier » → statut « Annulée » si besoin.")
    conn.execute("DELETE FROM prospect_visits WHERE id = ?", (visit_id,))
    _done(conn, user, "suppression", visit_id, v["target"])
    return {"ok": True}
