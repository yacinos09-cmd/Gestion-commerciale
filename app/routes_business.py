"""Clients, campagnes, productions, spots, planning et tableau de bord."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException

from . import config, logic
from .db import get_db, one, rows
from .realtime import hub
from .schemas import CampaignIn, ClientIn, ProductionIn, SpotIn, StageIn, VoicesIn
from .security import ADMIN, ANY_ROLE, COMMERCIAL, PRODUCTION, audit

router = APIRouter(prefix="/api")


def _done(conn: sqlite3.Connection, user: dict, action: str, entity: str, entity_id: Optional[int],
          details: str, channel: str) -> None:
    audit(conn, user, action, entity, entity_id, details)
    conn.commit()
    hub.notify(channel, user.get("full_name") or user["username"])


def _ds(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


# ================================================================== Clients

@router.get("/clients")
def list_clients(archived: bool = False, _: dict = Depends(ANY_ROLE),
                 conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    today = logic.today().isoformat()
    return rows(conn.execute(
        """SELECT cl.*,
             (SELECT COUNT(*) FROM campaigns c WHERE c.client_id = cl.id AND c.archived = 0) AS campaigns_count,
             (SELECT COUNT(*) FROM spots s JOIN campaigns c ON c.id = s.campaign_id
               WHERE c.client_id = cl.id AND s.archived = 0 AND s.status != 'TERMINE'
               AND s.start_date <= ? AND s.end_date >= ?) AS active_spots,
             (SELECT COUNT(*) FROM productions p WHERE p.client_id = cl.id AND p.archived = 0
               AND p.stage != 'PRET') AS open_productions
           FROM clients cl WHERE cl.archived = ? ORDER BY cl.name COLLATE NOCASE""",
        (today, today, int(archived)),
    ))


@router.get("/clients/{client_id}")
def get_client(client_id: int, _: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    c = one(conn, "SELECT * FROM clients WHERE id = ?", (client_id,))
    if not c:
        raise HTTPException(404, "Client introuvable")
    c["campaigns"] = rows(conn.execute("SELECT * FROM campaigns WHERE client_id = ? ORDER BY start_date DESC", (client_id,)))
    c["spots"] = logic.enrich_spots(conn, rows(conn.execute(
        logic.SPOT_SELECT + " WHERE c.client_id = ? ORDER BY s.start_date DESC", (client_id,))))
    c["productions"] = rows(conn.execute("SELECT * FROM productions WHERE client_id = ? ORDER BY created_at DESC", (client_id,)))
    c["visits"] = rows(conn.execute(
        "SELECT v.*, u.full_name AS commercial, u.color AS commercial_color FROM prospect_visits v"
        " JOIN users u ON u.id = v.user_id WHERE v.client_id = ? ORDER BY v.visit_date DESC", (client_id,)))
    return c


@router.post("/clients", status_code=201)
def create_client(data: ClientIn, user: dict = Depends(COMMERCIAL), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    cur = conn.execute(
        "INSERT INTO clients(name, contact_name, email, phone, sector, address, notes) VALUES (?,?,?,?,?,?,?)",
        (data.name.strip(), data.contact_name, data.email, data.phone, data.sector, data.address, data.notes))
    _done(conn, user, "création", "client", cur.lastrowid, data.name, "clients")
    return one(conn, "SELECT * FROM clients WHERE id = ?", (cur.lastrowid,)) or {}


@router.put("/clients/{client_id}")
def update_client(client_id: int, data: ClientIn, user: dict = Depends(COMMERCIAL),
                  conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    if not one(conn, "SELECT id FROM clients WHERE id = ?", (client_id,)):
        raise HTTPException(404, "Client introuvable")
    conn.execute(
        "UPDATE clients SET name=?, contact_name=?, email=?, phone=?, sector=?, address=?, notes=?,"
        " updated_at=datetime('now','localtime') WHERE id=?",
        (data.name.strip(), data.contact_name, data.email, data.phone, data.sector, data.address, data.notes, client_id))
    _done(conn, user, "modification", "client", client_id, data.name, "clients")
    return one(conn, "SELECT * FROM clients WHERE id = ?", (client_id,)) or {}


def _archive(conn: sqlite3.Connection, table: str, entity: str, item_id: int, archived: bool,
             user: dict, channel: str) -> dict[str, bool]:
    if not one(conn, f"SELECT id FROM {table} WHERE id = ?", (item_id,)):
        raise HTTPException(404, f"{entity.capitalize()} introuvable")
    conn.execute(f"UPDATE {table} SET archived = ? WHERE id = ?", (int(archived), item_id))
    _done(conn, user, "archivage" if archived else "désarchivage", entity, item_id, "", channel)
    return {"ok": True}


@router.post("/clients/{client_id}/archive")
def archive_client(client_id: int, archived: bool = True, user: dict = Depends(ADMIN),
                   conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    return _archive(conn, "clients", "client", client_id, archived, user, "clients")


@router.delete("/clients/{client_id}")
def delete_client(client_id: int, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    n = conn.execute("SELECT (SELECT COUNT(*) FROM campaigns WHERE client_id=?) + (SELECT COUNT(*) FROM productions WHERE client_id=?)",
                     (client_id, client_id)).fetchone()[0]
    if n:
        raise HTTPException(409, "Ce client a des campagnes ou productions : archivez-le plutôt")
    conn.execute("DELETE FROM clients WHERE id = ?", (client_id,))
    _done(conn, user, "suppression", "client", client_id, "", "clients")
    return {"ok": True}


# ================================================================== Campagnes

@router.get("/campaigns")
def list_campaigns(archived: bool = False, client_id: Optional[int] = None, _: dict = Depends(ANY_ROLE),
                   conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    sql = """SELECT c.*, cl.name AS client_name,
               (SELECT COUNT(*) FROM spots s WHERE s.campaign_id = c.id AND s.archived = 0) AS spots_count
             FROM campaigns c JOIN clients cl ON cl.id = c.client_id WHERE c.archived = ?"""
    params: list[Any] = [int(archived)]
    if client_id:
        sql += " AND c.client_id = ?"
        params.append(client_id)
    return rows(conn.execute(sql + " ORDER BY c.start_date DESC, c.name", params))


def _check_client(conn: sqlite3.Connection, client_id: int) -> None:
    if not one(conn, "SELECT id FROM clients WHERE id = ?", (client_id,)):
        raise HTTPException(422, "Client inexistant")


@router.post("/campaigns", status_code=201)
def create_campaign(data: CampaignIn, user: dict = Depends(COMMERCIAL), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _check_client(conn, data.client_id)
    cur = conn.execute(
        "INSERT INTO campaigns(client_id, name, description, start_date, end_date, budget) VALUES (?,?,?,?,?,?)",
        (data.client_id, data.name.strip(), data.description, _ds(data.start_date), _ds(data.end_date), data.budget))
    _done(conn, user, "création", "campagne", cur.lastrowid, data.name, "campaigns")
    return one(conn, "SELECT * FROM campaigns WHERE id = ?", (cur.lastrowid,)) or {}


@router.put("/campaigns/{campaign_id}")
def update_campaign(campaign_id: int, data: CampaignIn, user: dict = Depends(COMMERCIAL),
                    conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    if not one(conn, "SELECT id FROM campaigns WHERE id = ?", (campaign_id,)):
        raise HTTPException(404, "Campagne introuvable")
    _check_client(conn, data.client_id)
    conn.execute(
        "UPDATE campaigns SET client_id=?, name=?, description=?, start_date=?, end_date=?, budget=?,"
        " updated_at=datetime('now','localtime') WHERE id=?",
        (data.client_id, data.name.strip(), data.description, _ds(data.start_date), _ds(data.end_date), data.budget, campaign_id))
    _done(conn, user, "modification", "campagne", campaign_id, data.name, "campaigns")
    return one(conn, "SELECT * FROM campaigns WHERE id = ?", (campaign_id,)) or {}


@router.post("/campaigns/{campaign_id}/archive")
def archive_campaign(campaign_id: int, archived: bool = True, user: dict = Depends(ADMIN),
                     conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    return _archive(conn, "campaigns", "campagne", campaign_id, archived, user, "campaigns")


@router.delete("/campaigns/{campaign_id}")
def delete_campaign(campaign_id: int, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    if conn.execute("SELECT COUNT(*) FROM spots WHERE campaign_id = ?", (campaign_id,)).fetchone()[0]:
        raise HTTPException(409, "Cette campagne contient des spots : archivez-la plutôt")
    conn.execute("DELETE FROM campaigns WHERE id = ?", (campaign_id,))
    _done(conn, user, "suppression", "campagne", campaign_id, "", "campaigns")
    return {"ok": True}


# ================================================================== Productions

PRODUCTION_SELECT = """SELECT p.*, cl.name AS client_name, c.name AS campaign_name,
   (SELECT COUNT(*) FROM spots s WHERE s.production_id = p.id) AS spots_count
 FROM productions p JOIN clients cl ON cl.id = p.client_id LEFT JOIN campaigns c ON c.id = p.campaign_id"""


def _enrich_productions(conn: sqlite3.Connection, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    _, _, days = logic.thresholds(conn)
    vos = logic.voiceovers_for(conn, [p["id"] for p in items])
    for p in items:
        p["alert"] = logic.production_alert(p, days)
        p["stage_label"] = config.STAGE_LABELS.get(p["stage"], p["stage"])
        p["voiceovers"] = vos.get(p["id"], [])
        p["vo_missing"] = [v["label"] for v in p["voiceovers"] if v["required"] and not v["recorded"]]
    return items


@router.get("/productions")
def list_productions(archived: bool = False, _: dict = Depends(ANY_ROLE),
                     conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    items = rows(conn.execute(PRODUCTION_SELECT + " WHERE p.archived = ? ORDER BY (p.deadline IS NULL), p.deadline",
                              (int(archived),)))
    return _enrich_productions(conn, items)


@router.get("/productions/{prod_id}")
def get_production(prod_id: int, _: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    p = one(conn, PRODUCTION_SELECT + " WHERE p.id = ?", (prod_id,))
    if not p:
        raise HTTPException(404, "Production introuvable")
    _enrich_productions(conn, [p])
    p["history"] = rows(conn.execute(
        "SELECT h.*, u.full_name, u.username FROM production_history h LEFT JOIN users u ON u.id = h.user_id"
        " WHERE h.production_id = ? ORDER BY h.id DESC", (prod_id,)))
    p["spots"] = rows(conn.execute("SELECT id, title, reference, status, start_date, end_date FROM spots WHERE production_id = ?",
                                   (prod_id,)))
    return p


def _check_campaign_client(conn: sqlite3.Connection, client_id: int, campaign_id: Optional[int]) -> None:
    _check_client(conn, client_id)
    if campaign_id:
        c = one(conn, "SELECT client_id FROM campaigns WHERE id = ?", (campaign_id,))
        if not c:
            raise HTTPException(422, "Campagne inexistante")
        if c["client_id"] != client_id:
            raise HTTPException(422, "La campagne n'appartient pas à ce client")


@router.post("/productions", status_code=201)
def create_production(data: ProductionIn, user: dict = Depends(PRODUCTION),
                      conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _check_campaign_client(conn, data.client_id, data.campaign_id)
    cur = conn.execute(
        "INSERT INTO productions(client_id, campaign_id, title, media, format, responsible, deadline, stage, brief,"
        " deliverables, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (data.client_id, data.campaign_id, data.title.strip(), data.media, data.format, data.responsible,
         _ds(data.deadline), data.stage, data.brief, data.deliverables, data.notes))
    conn.execute("INSERT INTO production_history(production_id, user_id, from_stage, to_stage, comment) VALUES (?,?,NULL,?,?)",
                 (cur.lastrowid, user["id"], data.stage, "Création de la fiche"))
    if data.voiceovers:
        logic.save_voiceovers(conn, cur.lastrowid, data.voiceovers, user.get("full_name") or user["username"])
    _done(conn, user, "création", "production", cur.lastrowid, data.title, "productions")
    return get_production(cur.lastrowid, user, conn)


@router.put("/productions/{prod_id}")
def update_production(prod_id: int, data: ProductionIn, user: dict = Depends(PRODUCTION),
                      conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    old = one(conn, "SELECT * FROM productions WHERE id = ?", (prod_id,))
    if not old:
        raise HTTPException(404, "Production introuvable")
    _check_campaign_client(conn, data.client_id, data.campaign_id)
    conn.execute(
        "UPDATE productions SET client_id=?, campaign_id=?, title=?, media=?, format=?, responsible=?, deadline=?, stage=?,"
        " brief=?, deliverables=?, notes=?, updated_at=datetime('now','localtime') WHERE id=?",
        (data.client_id, data.campaign_id, data.title.strip(), data.media, data.format, data.responsible,
         _ds(data.deadline), data.stage, data.brief, data.deliverables, data.notes, prod_id))
    if old["stage"] != data.stage:
        conn.execute("INSERT INTO production_history(production_id, user_id, from_stage, to_stage, comment) VALUES (?,?,?,?,?)",
                     (prod_id, user["id"], old["stage"], data.stage, ""))
    if data.voiceovers is not None:
        _log_voices(conn, prod_id, data.stage,
                    logic.save_voiceovers(conn, prod_id, data.voiceovers, user.get("full_name") or user["username"]), user)
    _done(conn, user, "modification", "production", prod_id, data.title, "productions")
    return get_production(prod_id, user, conn)


@router.post("/productions/{prod_id}/stage")
def set_stage(prod_id: int, data: StageIn, user: dict = Depends(PRODUCTION),
              conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    old = one(conn, "SELECT * FROM productions WHERE id = ?", (prod_id,))
    if not old:
        raise HTTPException(404, "Production introuvable")
    if old["stage"] != data.stage:
        conn.execute("UPDATE productions SET stage=?, updated_at=datetime('now','localtime') WHERE id=?", (data.stage, prod_id))
        conn.execute("INSERT INTO production_history(production_id, user_id, from_stage, to_stage, comment) VALUES (?,?,?,?,?)",
                     (prod_id, user["id"], old["stage"], data.stage, data.comment))
        _done(conn, user, "étape", "production", prod_id,
              f"{old['title']} : {config.STAGE_LABELS[old['stage']]} → {config.STAGE_LABELS[data.stage]}", "productions")
    return get_production(prod_id, user, conn)


def _log_voices(conn: sqlite3.Connection, prod_id: int, stage: str, changes: list[str], user: dict) -> None:
    if changes:
        conn.execute("INSERT INTO production_history(production_id, user_id, from_stage, to_stage, comment) VALUES (?,?,?,?,?)",
                     (prod_id, user["id"], stage, stage, "Voix off : " + ", ".join(changes)))


@router.put("/productions/{prod_id}/voiceovers")
def set_voiceovers(prod_id: int, data: VoicesIn, user: dict = Depends(PRODUCTION),
                   conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    p = one(conn, "SELECT * FROM productions WHERE id = ?", (prod_id,))
    if not p:
        raise HTTPException(404, "Production introuvable")
    changes = logic.save_voiceovers(conn, prod_id, data.items, user.get("full_name") or user["username"])
    if changes:
        _log_voices(conn, prod_id, p["stage"], changes, user)
        _done(conn, user, "voix off", "production", prod_id, f"{p['title']} : " + ", ".join(changes), "productions")
    return get_production(prod_id, user, conn)


@router.post("/productions/{prod_id}/archive")
def archive_production(prod_id: int, archived: bool = True, user: dict = Depends(ADMIN),
                       conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    return _archive(conn, "productions", "production", prod_id, archived, user, "productions")


@router.delete("/productions/{prod_id}")
def delete_production(prod_id: int, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    conn.execute("DELETE FROM productions WHERE id = ?", (prod_id,))
    _done(conn, user, "suppression", "production", prod_id, "", "productions")
    return {"ok": True}


# ================================================================== Spots

@router.get("/spots")
def list_spots(archived: bool = False, media: Optional[str] = None, client_id: Optional[int] = None,
               _: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    sql = logic.SPOT_SELECT + " WHERE s.archived = ?"
    params: list[Any] = [int(archived)]
    if media in config.MEDIA:
        sql += " AND s.media = ?"
        params.append(media)
    if client_id:
        sql += " AND c.client_id = ?"
        params.append(client_id)
    return logic.enrich_spots(conn, rows(conn.execute(sql + " ORDER BY s.end_date", params)))


@router.get("/spots/{spot_id}")
def get_spot(spot_id: int, _: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    s = one(conn, logic.SPOT_SELECT + " WHERE s.id = ?", (spot_id,))
    if not s:
        raise HTTPException(404, "Spot introuvable")
    out = logic.enrich_spots(conn, [s])[0]
    out["history"] = logic.spot_history(conn, spot_id)
    return out


def _validate_spot(conn: sqlite3.Connection, data: SpotIn) -> None:
    if not one(conn, "SELECT id FROM campaigns WHERE id = ?", (data.campaign_id,)):
        raise HTTPException(422, "Campagne inexistante")
    if data.production_id:
        p = one(conn, "SELECT p.client_id, c.client_id AS camp_client FROM productions p, campaigns c"
                      " WHERE p.id = ? AND c.id = ?", (data.production_id, data.campaign_id))
        if not p:
            raise HTTPException(422, "Fiche de production inexistante")
        if p["client_id"] != p["camp_client"]:
            raise HTTPException(422, "La fiche de production appartient à un autre client")
    for pl in data.placements:
        slot = one(conn, "SELECT media, name FROM slots WHERE id = ?", (pl.slot_id,))
        if not slot:
            raise HTTPException(422, "Créneau inexistant")
        if slot["media"] != data.media:
            raise HTTPException(422, f"Le créneau « {slot['name']} » est un créneau {slot['media']}, "
                                     f"incompatible avec un spot {data.media}")


def _save_placements(conn: sqlite3.Connection, spot_id: int, data: SpotIn) -> None:
    conn.execute("DELETE FROM placements WHERE spot_id = ?", (spot_id,))
    conn.executemany("INSERT INTO placements(spot_id, slot_id, passages_per_day) VALUES (?,?,?)",
                     [(spot_id, p.slot_id, p.passages_per_day) for p in data.placements])


@router.post("/spots", status_code=201)
def create_spot(data: SpotIn, user: dict = Depends(COMMERCIAL), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _validate_spot(conn, data)
    cur = conn.execute(
        "INSERT INTO spots(campaign_id, production_id, media, reference, title, duration_sec, status, start_date, end_date,"
        " active_days, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (data.campaign_id, data.production_id, data.media, data.reference, data.title.strip(), data.duration_sec,
         data.status, _ds(data.start_date), _ds(data.end_date), data.active_days, data.notes))
    _save_placements(conn, cur.lastrowid, data)
    logic.add_spot_to_history(conn, cur.lastrowid)  # spot saisi après coup : ses jours passés entrent dans l'historique
    _done(conn, user, "création", "spot", cur.lastrowid, data.title, "spots")
    return get_spot(cur.lastrowid, user, conn)


@router.put("/spots/{spot_id}")
def update_spot(spot_id: int, data: SpotIn, user: dict = Depends(COMMERCIAL),
                conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    if not one(conn, "SELECT id FROM spots WHERE id = ?", (spot_id,)):
        raise HTTPException(404, "Spot introuvable")
    _validate_spot(conn, data)
    logic.freeze_history(conn)  # les jours passés gardent l'ancienne programmation
    conn.execute(
        "UPDATE spots SET campaign_id=?, production_id=?, media=?, reference=?, title=?, duration_sec=?, status=?,"
        " start_date=?, end_date=?, active_days=?, notes=?, updated_at=datetime('now','localtime') WHERE id=?",
        (data.campaign_id, data.production_id, data.media, data.reference, data.title.strip(), data.duration_sec,
         data.status, _ds(data.start_date), _ds(data.end_date), data.active_days, data.notes, spot_id))
    _save_placements(conn, spot_id, data)
    _done(conn, user, "modification", "spot", spot_id, data.title, "spots")
    return get_spot(spot_id, user, conn)


@router.post("/spots/{spot_id}/archive")
def archive_spot(spot_id: int, archived: bool = True, user: dict = Depends(ADMIN),
                 conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    logic.freeze_history(conn)
    return _archive(conn, "spots", "spot", spot_id, archived, user, "spots")


@router.delete("/spots/{spot_id}")
def delete_spot(spot_id: int, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    logic.freeze_history(conn)  # le spot supprimé reste visible dans l'historique des jours passés
    conn.execute("DELETE FROM spots WHERE id = ?", (spot_id,))
    _done(conn, user, "suppression", "spot", spot_id, "", "spots")
    return {"ok": True}


# ================================================================== Planning

@router.get("/planning")
def planning(start: Optional[date] = None, end: Optional[date] = None, media: Optional[str] = None,
             client_id: Optional[int] = None, _: dict = Depends(ANY_ROLE),
             conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    start = start or logic.today()
    end = end or (start + timedelta(days=6))
    return logic.build_planning(conn, start, end, media if media in config.MEDIA else None, client_id)


@router.post("/planning/history/rebuild")
def rebuild_history(start: date, end: date, user: dict = Depends(ADMIN),
                    conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Recalcule l'historique figé d'une période passée à partir des spots actuels (correction d'une erreur)."""
    if end < start:
        start, end = end, start
    if (end - start).days > 366:
        raise HTTPException(422, "Période trop longue (un an maximum)")
    n = logic.rebuild_history(conn, start, end)
    _done(conn, user, "recalcul historique", "planning", None, f"{start.isoformat()} → {end.isoformat()} ({n} j)", "spots")
    return {"days": n}


# ================================================================== Tableau de bord

@router.get("/dashboard")
def dashboard(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    ref = logic.today()
    horizon = (ref - timedelta(days=7)).isoformat()
    spots = logic.enrich_spots(conn, rows(conn.execute(
        logic.SPOT_SELECT + " WHERE s.archived = 0 AND s.end_date >= ? ORDER BY s.end_date", (horizon,))))
    on_air = [s for s in spots if s["effective_status"] == "EN_COURS"]
    recently_ended = [s for s in spots if s["effective_status"] == "TERMINE"]
    upcoming = [s for s in spots if s["effective_status"] in ("VALIDE", "EN_PRODUCTION")
                and logic.parse_date(s["start_date"]) and logic.parse_date(s["start_date"]) > ref]
    prods = _enrich_productions(conn, rows(conn.execute(
        PRODUCTION_SELECT + " WHERE p.archived = 0 AND p.stage != 'PRET' ORDER BY (p.deadline IS NULL), p.deadline")))
    ready_recent = _enrich_productions(conn, rows(conn.execute(
        PRODUCTION_SELECT + " WHERE p.archived = 0 AND p.stage = 'PRET' AND p.updated_at >= ? ORDER BY p.updated_at DESC",
        (horizon,))))
    issues = [{"spot_id": s["id"], "title": s["title"], "client_name": s["client_name"], **i}
              for s in spots if s["effective_status"] != "TERMINE" for i in s["issues"]]
    week = logic.build_planning(conn, ref, ref + timedelta(days=6))
    return {
        "today": ref.isoformat(),
        "kpi": {
            "on_air": len(on_air),
            "on_air_tv": sum(1 for s in on_air if s["media"] == "TV"),
            "on_air_radio": sum(1 for s in on_air if s["media"] == "RADIO"),
            "expiring_7": sum(1 for s in on_air if s["expiry"]["level"] in ("today", "critical", "warning")),
            "productions_open": len(prods),
            "productions_late": sum(1 for p in prods if p["alert"]["level"] == "late"),
            "issues": sum(1 for i in issues if i["level"] == "error") + len(week["overloads"]),
            "upcoming": len(upcoming),
        },
        "on_air": on_air,
        "recently_ended": recently_ended,
        "upcoming": upcoming[:20],
        "productions": prods,
        "productions_ready": ready_recent,
        "issues": issues,
        "overloads": week["overloads"],
        "slots": {s["id"]: s["name"] for s in week["slots"]},
    }


@router.get("/search")
def search(q: str, _: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    q = q.strip()
    if len(q) < 2:
        return []
    like = f"%{q}%"
    out: list[dict[str, Any]] = []
    for r in conn.execute("SELECT id, name, sector FROM clients WHERE archived=0 AND (name LIKE ? OR contact_name LIKE ? OR sector LIKE ?) LIMIT 8",
                          (like, like, like)):
        out.append({"type": "client", "id": r["id"], "label": r["name"], "sub": r["sector"]})
    for r in conn.execute("SELECT c.id, c.name, cl.name AS cn FROM campaigns c JOIN clients cl ON cl.id=c.client_id"
                          " WHERE c.archived=0 AND c.name LIKE ? LIMIT 8", (like,)):
        out.append({"type": "campagne", "id": r["id"], "label": r["name"], "sub": r["cn"]})
    for r in conn.execute("SELECT s.id, s.title, s.reference, s.media FROM spots s WHERE s.archived=0"
                          " AND (s.title LIKE ? OR s.reference LIKE ?) LIMIT 8", (like, like)):
        out.append({"type": "spot", "id": r["id"], "label": r["title"], "sub": f"{r['media']} · {r['reference']}"})
    for r in conn.execute("SELECT id, title, media FROM productions WHERE archived=0 AND title LIKE ? LIMIT 8", (like,)):
        out.append({"type": "production", "id": r["id"], "label": r["title"], "sub": r["media"]})
    # courrier : en cours ET archives (référence, objet, expéditeur, client, texte)
    for r in conn.execute("SELECT m.id, m.reference, m.subject, m.received_date, m.archived, cl.name AS cn FROM mails m"
                          " LEFT JOIN clients cl ON cl.id = m.client_id WHERE m.reference LIKE ? OR m.subject LIKE ?"
                          " OR m.sender LIKE ? OR cl.name LIKE ? OR m.description LIKE ? OR m.text_content LIKE ?"
                          " ORDER BY m.received_date DESC LIMIT 10", (like,) * 6):
        d = r["received_date"]
        out.append({"type": "courrier", "id": r["id"], "label": f"{r['reference']} — {r['subject']}",
                    "sub": f"{d[8:10]}/{d[5:7]}/{d[:4]}{' · ' + r['cn'] if r['cn'] else ''}{' · archivé' if r['archived'] else ''}"})
    return out
