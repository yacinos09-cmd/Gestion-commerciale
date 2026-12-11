"""Contrats annuels des clients : période, montant, alerte de renouvellement avant l'expiration."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from . import db
from .db import get_db, one, rows
from .realtime import hub
from .security import ADMIN, ANY_ROLE, CAN_CLIENTS, audit

router = APIRouter(prefix="/api")

SCHEMA = """
CREATE TABLE IF NOT EXISTS annual_contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    reference TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    amount REAL,
    notice_days INTEGER NOT NULL DEFAULT 60,
    notes TEXT NOT NULL DEFAULT '',
    renewed_by_id INTEGER REFERENCES annual_contracts(id) ON DELETE SET NULL,
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_contracts_client ON annual_contracts(client_id);
CREATE INDEX IF NOT EXISTS idx_contracts_end ON annual_contracts(end_date);
"""

STATUS_LABELS = {
    "A_VENIR": "Pas encore commencé",
    "EN_COURS": "En cours",
    "A_RENOUVELER": "À renouveler",
    "EXPIRE": "Expiré",
    "RENOUVELE": "Renouvelé",
}


def ensure_schema() -> None:
    with db.session() as conn:
        conn.executescript(SCHEMA)
        conn.commit()


def default_end(start: date) -> date:
    """Un an moins un jour : du 01/01/2027 au 31/12/2027."""
    try:
        return start.replace(year=start.year + 1) - timedelta(days=1)
    except ValueError:  # 29 février
        return start.replace(year=start.year + 1, day=28)


class ContractIn(BaseModel):
    client_id: int
    reference: str = Field(default="", max_length=60)
    title: str = Field(default="", max_length=200)
    start_date: date
    end_date: Optional[date] = None  # vide : un an après le début
    amount: Optional[float] = Field(default=None, ge=0)
    notice_days: int = Field(default=60, ge=0, le=365)
    notes: str = Field(default="", max_length=5000)

    @model_validator(mode="after")
    def check_dates(self) -> "ContractIn":
        if self.end_date is None:
            self.end_date = default_end(self.start_date)
        if self.end_date <= self.start_date:
            raise ValueError("La date de fin du contrat doit être après la date de début")
        return self


class RenewIn(BaseModel):
    start_date: Optional[date] = None  # vide : le lendemain de la fin du contrat actuel
    end_date: Optional[date] = None    # vide : un an plus tard
    amount: Optional[float] = Field(default=None, ge=0)
    reference: Optional[str] = Field(default=None, max_length=60)
    notes: str = Field(default="", max_length=5000)


def enrich(c: dict[str, Any], ref: date | None = None) -> dict[str, Any]:
    ref = ref or date.today()
    start, end = date.fromisoformat(c["start_date"]), date.fromisoformat(c["end_date"])
    left = (end - ref).days
    if c.get("renewed_by_id"):
        status = "RENOUVELE"
    elif end < ref:
        status = "EXPIRE"
    elif start > ref:
        status = "A_VENIR"
    elif left <= c["notice_days"]:
        status = "A_RENOUVELER"
    else:
        status = "EN_COURS"
    if status == "RENOUVELE":
        level, label = "done", "Renouvelé"
    elif left < 0:
        level, label = "expired", f"Expiré depuis {-left} j"
    elif left == 0:
        level, label = "today", "Expire aujourd'hui"
    elif left <= 15:
        level, label = "critical", f"Expire dans {left} j"
    elif status == "A_RENOUVELER":
        level, label = "warning", f"Expire dans {left} j"
    elif status == "A_VENIR":
        level, label = "none", f"Commence le {start.strftime('%d/%m/%Y')}"
    else:
        level, label = "ok", f"{left} j restants"
    total = max(1, (end - start).days + 1)
    c.update(status=status, status_label=STATUS_LABELS[status], days_left=left, level=level, label=label,
             progress=max(0, min(100, round((ref - start).days / total * 100))))
    return c


SELECT = """SELECT c.*, cl.name AS client_name, cl.contact_name, cl.phone, cl.email,
                   r.reference AS renewed_by_reference, r.start_date AS renewed_by_start
            FROM annual_contracts c JOIN clients cl ON cl.id = c.client_id
            LEFT JOIN annual_contracts r ON r.id = c.renewed_by_id"""


def _get(conn: sqlite3.Connection, cid: int) -> dict[str, Any]:
    c = one(conn, SELECT + " WHERE c.id = ?", (cid,))
    if not c:
        raise HTTPException(404, "Contrat introuvable")
    c = enrich(c)
    c["previous"] = rows(conn.execute("SELECT id, reference, start_date, end_date FROM annual_contracts"
                                      " WHERE renewed_by_id = ?", (cid,)))
    return c


def alerts(conn: sqlite3.Connection, ref: date | None = None) -> list[dict[str, Any]]:
    """Contrats qui approchent de leur fin (dans leur préavis) ou expirés depuis moins de 30 jours, non renouvelés."""
    ref = ref or date.today()
    items = [enrich(c, ref) for c in rows(conn.execute(
        SELECT + " WHERE c.archived = 0 AND c.renewed_by_id IS NULL AND c.end_date >= ? ORDER BY c.end_date",
        ((ref - timedelta(days=30)).isoformat(),)))]
    return [c for c in items if c["status"] in ("A_RENOUVELER", "EXPIRE")]


def _done(conn: sqlite3.Connection, user: dict, action: str, cid: Optional[int], details: str) -> None:
    audit(conn, user, action, "contrat", cid, details)
    conn.commit()
    hub.notify("contracts", user.get("full_name") or user["username"])


def _check(conn: sqlite3.Connection, data: ContractIn) -> None:
    if not one(conn, "SELECT id FROM clients WHERE id = ?", (data.client_id,)):
        raise HTTPException(422, "Client inexistant")


@router.get("/contracts")
def list_contracts(client_id: Optional[int] = None, status: Optional[str] = None, archived: bool = False,
                   _: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    sql, params = SELECT + " WHERE c.archived = ?", [int(archived)]
    if client_id:
        sql += " AND c.client_id = ?"
        params.append(client_id)
    items = [enrich(c) for c in rows(conn.execute(sql + " ORDER BY c.end_date DESC", params))]
    if status in STATUS_LABELS:
        items = [c for c in items if c["status"] == status]
    return items


@router.get("/contracts/alerts")
def contract_alerts(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    return alerts(conn)


@router.get("/contracts/{cid}")
def get_contract(cid: int, _: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    return _get(conn, cid)


@router.post("/contracts", status_code=201)
def create_contract(data: ContractIn, user: dict = Depends(CAN_CLIENTS),
                    conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _check(conn, data)
    cur = conn.execute(
        "INSERT INTO annual_contracts(client_id, reference, title, start_date, end_date, amount, notice_days, notes)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (data.client_id, data.reference.strip(), data.title.strip(), data.start_date.isoformat(),
         data.end_date.isoformat(), data.amount, data.notice_days, data.notes))
    _done(conn, user, "création", cur.lastrowid, f"{data.reference or data.title} : {data.start_date} → {data.end_date}")
    return _get(conn, cur.lastrowid)


@router.put("/contracts/{cid}")
def update_contract(cid: int, data: ContractIn, user: dict = Depends(CAN_CLIENTS),
                    conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _get(conn, cid)
    _check(conn, data)
    conn.execute(
        "UPDATE annual_contracts SET client_id=?, reference=?, title=?, start_date=?, end_date=?, amount=?, notice_days=?,"
        " notes=?, updated_at=datetime('now','localtime') WHERE id=?",
        (data.client_id, data.reference.strip(), data.title.strip(), data.start_date.isoformat(),
         data.end_date.isoformat(), data.amount, data.notice_days, data.notes, cid))
    _done(conn, user, "modification", cid, f"{data.reference or data.title} : {data.start_date} → {data.end_date}")
    return _get(conn, cid)


@router.post("/contracts/{cid}/renew", status_code=201)
def renew_contract(cid: int, data: RenewIn, user: dict = Depends(CAN_CLIENTS),
                   conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Renouvellement : crée le contrat de la période suivante et le relie à l'ancien (qui ne déclenche plus d'alerte)."""
    old = _get(conn, cid)
    if old["renewed_by_id"]:
        raise HTTPException(409, "Ce contrat a déjà été renouvelé")
    start = data.start_date or date.fromisoformat(old["end_date"]) + timedelta(days=1)
    end = data.end_date or default_end(start)
    if end <= start:
        raise HTTPException(422, "La date de fin du nouveau contrat doit être après la date de début")
    cur = conn.execute(
        "INSERT INTO annual_contracts(client_id, reference, title, start_date, end_date, amount, notice_days, notes)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (old["client_id"], (data.reference if data.reference is not None else old["reference"]).strip(), old["title"],
         start.isoformat(), end.isoformat(), data.amount if data.amount is not None else old["amount"],
         old["notice_days"], data.notes))
    conn.execute("UPDATE annual_contracts SET renewed_by_id = ?, updated_at=datetime('now','localtime') WHERE id = ?",
                 (cur.lastrowid, cid))
    _done(conn, user, "renouvellement", cid,
          f"{old['client_name']} : nouveau contrat du {start.strftime('%d/%m/%Y')} au {end.strftime('%d/%m/%Y')}")
    return _get(conn, cur.lastrowid)


@router.post("/contracts/{cid}/archive")
def archive_contract(cid: int, archived: bool = True, user: dict = Depends(CAN_CLIENTS),
                     conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    c = _get(conn, cid)
    conn.execute("UPDATE annual_contracts SET archived = ? WHERE id = ?", (int(archived), cid))
    _done(conn, user, "archivage" if archived else "désarchivage", cid, c["reference"] or c["title"])
    return _get(conn, cid)


@router.delete("/contracts/{cid}")
def delete_contract(cid: int, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    c = _get(conn, cid)
    conn.execute("UPDATE annual_contracts SET renewed_by_id = NULL WHERE renewed_by_id = ?", (cid,))
    conn.execute("DELETE FROM annual_contracts WHERE id = ?", (cid,))
    _done(conn, user, "suppression", cid, f"{c['client_name']} — {c['reference'] or c['title']}")
    return {"ok": True}


def seed_demo() -> None:
    """Contrats de démonstration : un qui expire bientôt, un en cours, un renouvelé."""
    t = date.today()
    with db.session() as conn:
        if conn.execute("SELECT COUNT(*) FROM annual_contracts").fetchone()[0]:
            return
        cl = {r[1]: r[0] for r in conn.execute("SELECT id, name FROM clients")}
        demo = [
            ("Banque Horizon", "CA-2026-001", "Contrat annuel TV + Radio", t - timedelta(days=345), 60, 4_800_000),
            ("TeleMobile", "CA-2026-002", "Forfait annuel écrans JT", t - timedelta(days=325), 60, 6_000_000),
            ("SuperMarché Plus", "CA-2026-003", "Contrat annuel radio", t - timedelta(days=120), 60, 1_800_000),
        ]
        for name, ref, title, start, notice, amount in demo:
            if name in cl:
                conn.execute("INSERT INTO annual_contracts(client_id, reference, title, start_date, end_date, amount,"
                             " notice_days) VALUES (?,?,?,?,?,?,?)",
                             (cl[name], ref, title, start.isoformat(), default_end(start).isoformat(), amount, notice))
        conn.commit()
