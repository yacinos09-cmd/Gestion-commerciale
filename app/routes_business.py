"""Clients, campagnes, productions (et leur programmation à l'antenne), planning et tableau de bord."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException

from . import config, events, logic
from .db import get_db, one, rows
from .realtime import hub
from .schemas import CampaignIn, ClientIn, DiffusionIn, ProductionIn, StageIn, VoicesIn
from .security import ADMIN, ANY_ROLE, CAN_CLIENTS, CAN_DIFFUSION, CAN_PRODUCTIONS, audit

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
             (SELECT COUNT(*) FROM productions s WHERE s.client_id = cl.id AND s.archived = 0
               AND s.start_date <= ? AND s.end_date >= ?) AS on_air,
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
    c["productions"] = logic.enrich_productions(conn, rows(conn.execute(
        logic.PRODUCTION_SELECT + " WHERE p.client_id = ? ORDER BY p.start_date IS NULL, p.start_date DESC, p.created_at DESC",
        (client_id,))))
    c["visits"] = rows(conn.execute(
        "SELECT v.*, u.full_name AS commercial, u.color AS commercial_color FROM prospect_visits v"
        " JOIN users u ON u.id = v.user_id WHERE v.client_id = ? ORDER BY v.visit_date DESC", (client_id,)))
    return c


@router.post("/clients", status_code=201)
def create_client(data: ClientIn, user: dict = Depends(CAN_CLIENTS), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    cur = conn.execute(
        "INSERT INTO clients(name, contact_name, email, phone, sector, address, notes) VALUES (?,?,?,?,?,?,?)",
        (data.name.strip(), data.contact_name, data.email, data.phone, data.sector, data.address, data.notes))
    _done(conn, user, "création", "client", cur.lastrowid, data.name, "clients")
    return one(conn, "SELECT * FROM clients WHERE id = ?", (cur.lastrowid,)) or {}


@router.put("/clients/{client_id}")
def update_client(client_id: int, data: ClientIn, user: dict = Depends(CAN_CLIENTS),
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
               (SELECT COUNT(*) FROM productions p WHERE p.campaign_id = c.id AND p.archived = 0) AS productions_count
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
def create_campaign(data: CampaignIn, user: dict = Depends(CAN_CLIENTS), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _check_client(conn, data.client_id)
    cur = conn.execute(
        "INSERT INTO campaigns(client_id, name, description, start_date, end_date, budget) VALUES (?,?,?,?,?,?)",
        (data.client_id, data.name.strip(), data.description, _ds(data.start_date), _ds(data.end_date), data.budget))
    _done(conn, user, "création", "campagne", cur.lastrowid, data.name, "campaigns")
    return one(conn, "SELECT * FROM campaigns WHERE id = ?", (cur.lastrowid,)) or {}


@router.put("/campaigns/{campaign_id}")
def update_campaign(campaign_id: int, data: CampaignIn, user: dict = Depends(CAN_CLIENTS),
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
    if conn.execute("SELECT COUNT(*) FROM productions WHERE campaign_id = ?", (campaign_id,)).fetchone()[0]:
        raise HTTPException(409, "Cette campagne contient des productions : archivez-la plutôt")
    conn.execute("DELETE FROM campaigns WHERE id = ?", (campaign_id,))
    _done(conn, user, "suppression", "campagne", campaign_id, "", "campaigns")
    return {"ok": True}


# ================================================================== Productions

def _ref_code(conn: sqlite3.Connection, kind: str, code: str, what: str) -> dict[str, Any]:
    r = one(conn, "SELECT * FROM ref_items WHERE kind = ? AND code = ?", (kind, code))
    if not r:
        raise HTTPException(422, f"{what} inconnu(e) : {code}")
    return r


def _filtered(conn: sqlite3.Connection, where: str, params: list[Any], order: str) -> list[dict[str, Any]]:
    return logic.enrich_productions(conn, rows(conn.execute(logic.PRODUCTION_SELECT + where + order, params)))


@router.get("/productions")
def list_productions(archived: bool = False, media: Optional[str] = None, client_id: Optional[int] = None,
                     diffusion: Optional[str] = None, _: dict = Depends(ANY_ROLE),
                     conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    where, params = " WHERE p.archived = ?", [int(archived)]
    if media:
        where += " AND p.media = ?"
        params.append(media)
    if client_id:
        where += " AND p.client_id = ?"
        params.append(client_id)
    items = _filtered(conn, where, params, " ORDER BY p.stage = 'PRET', (p.deadline IS NULL), p.deadline, p.end_date")
    if diffusion in config.DIFFUSION_LABELS:
        items = [p for p in items if p["diffusion_status"] == diffusion]
    return items


@router.get("/productions/{prod_id}")
def get_production(prod_id: int, _: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    p = one(conn, logic.PRODUCTION_SELECT + " WHERE p.id = ?", (prod_id,))
    if not p:
        raise HTTPException(404, "Production introuvable")
    logic.enrich_productions(conn, [p])
    p["history"] = rows(conn.execute(
        "SELECT h.*, u.full_name, u.username FROM production_history h LEFT JOIN users u ON u.id = h.user_id"
        " WHERE h.production_id = ? ORDER BY h.id DESC", (prod_id,)))
    p["broadcast_history"] = logic.production_history(conn, prod_id)
    p["mails"] = rows(conn.execute("SELECT id, reference, subject, received_date, stage, archived FROM mails"
                                   " WHERE production_id = ? ORDER BY received_date DESC", (prod_id,)))
    return p


def _check_campaign_client(conn: sqlite3.Connection, client_id: int, campaign_id: Optional[int]) -> None:
    _check_client(conn, client_id)
    if campaign_id:
        c = one(conn, "SELECT client_id FROM campaigns WHERE id = ?", (campaign_id,))
        if not c:
            raise HTTPException(422, "Campagne inexistante")
        if c["client_id"] != client_id:
            raise HTTPException(422, "La campagne n'appartient pas à ce client")


def _check_production(conn: sqlite3.Connection, data: ProductionIn, prod_id: Optional[int] = None) -> None:
    _check_campaign_client(conn, data.client_id, data.campaign_id)
    _ref_code(conn, "supports", data.media, "Support")
    if prod_id:  # changer de support : les écrans déjà programmés doivent rester compatibles
        bad = conn.execute("SELECT sl.name FROM placements pl JOIN slots sl ON sl.id = pl.slot_id"
                           " WHERE pl.production_id = ? AND sl.media != ?", (prod_id, data.media)).fetchone()
        if bad:
            raise HTTPException(422, f"Cette production est programmée sur l'écran « {bad[0]} » d'un autre support :"
                                     " retirez d'abord cet écran de la diffusion")


@router.post("/productions", status_code=201)
def create_production(data: ProductionIn, user: dict = Depends(CAN_PRODUCTIONS),
                      conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _check_production(conn, data)
    cur = conn.execute(
        "INSERT INTO productions(client_id, campaign_id, title, media, format, responsible, deadline, stage, brief,"
        " deliverables, notes, reference, duration_sec) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (data.client_id, data.campaign_id, data.title.strip(), data.media, data.format, data.responsible,
         _ds(data.deadline), data.stage, data.brief, data.deliverables, data.notes, data.reference.strip(),
         data.duration_sec))
    conn.execute("INSERT INTO production_history(production_id, user_id, from_stage, to_stage, comment) VALUES (?,?,NULL,?,?)",
                 (cur.lastrowid, user["id"], data.stage, "Création de la fiche"))
    if data.voiceovers:
        logic.save_voiceovers(conn, cur.lastrowid, data.voiceovers, user.get("full_name") or user["username"])
    _done(conn, user, "création", "production", cur.lastrowid, data.title, "productions")
    return get_production(cur.lastrowid, user, conn)


@router.put("/productions/{prod_id}")
def update_production(prod_id: int, data: ProductionIn, user: dict = Depends(CAN_PRODUCTIONS),
                      conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    old = one(conn, "SELECT * FROM productions WHERE id = ?", (prod_id,))
    if not old:
        raise HTTPException(404, "Production introuvable")
    _check_production(conn, data, prod_id)
    logic.freeze_history(conn)  # les jours passés gardent le titre / la durée d'origine
    conn.execute(
        "UPDATE productions SET client_id=?, campaign_id=?, title=?, media=?, format=?, responsible=?, deadline=?, stage=?,"
        " brief=?, deliverables=?, notes=?, reference=?, duration_sec=?, updated_at=datetime('now','localtime') WHERE id=?",
        (data.client_id, data.campaign_id, data.title.strip(), data.media, data.format, data.responsible,
         _ds(data.deadline), data.stage, data.brief, data.deliverables, data.notes, data.reference.strip(),
         data.duration_sec, prod_id))
    if old["stage"] != data.stage:
        conn.execute("INSERT INTO production_history(production_id, user_id, from_stage, to_stage, comment) VALUES (?,?,?,?,?)",
                     (prod_id, user["id"], old["stage"], data.stage, ""))
    if data.voiceovers is not None:
        _log_voices(conn, prod_id, data.stage,
                    logic.save_voiceovers(conn, prod_id, data.voiceovers, user.get("full_name") or user["username"]), user)
    _done(conn, user, "modification", "production", prod_id, data.title, "productions")
    return get_production(prod_id, user, conn)


def _fd(s: Optional[str]) -> str:
    return f"{s[8:10]}/{s[5:7]}/{s[:4]}" if s else "—"


@router.put("/productions/{prod_id}/diffusion")
def set_diffusion(prod_id: int, data: DiffusionIn, user: dict = Depends(CAN_DIFFUSION),
                  conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Programmation à l'antenne : période, jours de diffusion et écrans (avec nombre de passages)."""
    p = one(conn, "SELECT * FROM productions WHERE id = ?", (prod_id,))
    if not p:
        raise HTTPException(404, "Production introuvable")
    for pl in data.placements:
        slot = one(conn, "SELECT media, name FROM slots WHERE id = ?", (pl.slot_id,))
        if not slot:
            raise HTTPException(422, "Créneau inexistant")
        if slot["media"] != p["media"]:
            raise HTTPException(422, f"L'écran « {slot['name']} » est un écran {slot['media']}, "
                                     f"incompatible avec une production {p['media']}")
    if data.recur_event_id and not one(conn, "SELECT 1 FROM annual_events WHERE id = ?", (data.recur_event_id,)):
        raise HTTPException(422, "Événement annuel inexistant")
    logic.freeze_history(conn)  # les jours passés gardent l'ancienne programmation
    conn.execute("UPDATE productions SET start_date=?, end_date=?, active_days=?, diffusion_notes=?, recur_kind=?,"
                 " recur_from=?, recur_to=?, recur_event_id=?, updated_at=datetime('now','localtime') WHERE id=?",
                 (_ds(data.start_date), _ds(data.end_date), data.active_days, data.diffusion_notes, data.recur_kind,
                  data.recur_from, data.recur_to, data.recur_event_id, prod_id))
    conn.execute("DELETE FROM placements WHERE production_id = ?", (prod_id,))
    conn.executemany("INSERT INTO placements(production_id, slot_id, passages_per_day) VALUES (?,?,?)",
                     [(prod_id, pl.slot_id, pl.passages_per_day) for pl in data.placements])
    logic.add_production_to_history(conn, prod_id)  # programmation saisie après coup sur des jours passés
    before = f"{_fd(p['start_date'])} → {_fd(p['end_date'])}"
    after = f"{_fd(_ds(data.start_date))} → {_fd(_ds(data.end_date))}"
    comment = (f"Diffusion : {after}, {len(data.placements)} écran(s)" if before == after or not p["start_date"]
               else f"Diffusion modifiée : {before} devient {after}, {len(data.placements)} écran(s)")
    rl = logic.recur_label(data.model_dump(), {r[0]: r[1] for r in conn.execute("SELECT id, name FROM annual_events")})
    if rl:
        comment += f" — {rl.lower()}"
    if not data.start_date:
        comment = "Diffusion retirée du planning"
    conn.execute("INSERT INTO production_history(production_id, user_id, from_stage, to_stage, comment) VALUES (?,?,?,?,?)",
                 (prod_id, user["id"], p["stage"], p["stage"], comment))
    _done(conn, user, "diffusion", "production", prod_id, f"{p['title']} : {comment}", "productions")
    return get_production(prod_id, user, conn)


@router.post("/productions/{prod_id}/stop")
def stop_diffusion(prod_id: int, user: dict = Depends(CAN_DIFFUSION),
                   conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Arrêt anticipé de la diffusion : dernier jour = hier (ou retrait si la diffusion n'avait pas commencé)."""
    p = one(conn, "SELECT * FROM productions WHERE id = ?", (prod_id,))
    if not p:
        raise HTTPException(404, "Production introuvable")
    logic.freeze_history(conn)
    y = (logic.today() - timedelta(days=1)).isoformat()
    if not p["start_date"] or p["end_date"] <= y:
        raise HTTPException(409, "La diffusion de cette production est déjà terminée ou n'est pas programmée")
    if p["start_date"] > y:
        conn.execute("UPDATE productions SET start_date=NULL, end_date=NULL WHERE id=?", (prod_id,))
        conn.execute("DELETE FROM placements WHERE production_id = ?", (prod_id,))
        comment = "Diffusion annulée avant son début"
    else:
        conn.execute("UPDATE productions SET end_date=? WHERE id=?", (y, prod_id))
        comment = f"Diffusion arrêtée (dernier jour : {_fd(y)}, au lieu du {_fd(p['end_date'])})"
    conn.execute("INSERT INTO production_history(production_id, user_id, from_stage, to_stage, comment) VALUES (?,?,?,?,?)",
                 (prod_id, user["id"], p["stage"], p["stage"], comment))
    _done(conn, user, "diffusion", "production", prod_id, f"{p['title']} : {comment}", "productions")
    return get_production(prod_id, user, conn)


@router.post("/productions/{prod_id}/stage")
def set_stage(prod_id: int, data: StageIn, user: dict = Depends(CAN_PRODUCTIONS),
              conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    old = one(conn, "SELECT * FROM productions WHERE id = ?", (prod_id,))
    if not old:
        raise HTTPException(404, "Production introuvable")
    if old["stage"] != data.stage:
        logic.freeze_history(conn)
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
def set_voiceovers(prod_id: int, data: VoicesIn, user: dict = Depends(CAN_PRODUCTIONS),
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
    logic.freeze_history(conn)
    return _archive(conn, "productions", "production", prod_id, archived, user, "productions")


@router.delete("/productions/{prod_id}")
def delete_production(prod_id: int, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    logic.freeze_history(conn)  # la production supprimée reste visible dans l'historique des jours passés
    conn.execute("DELETE FROM productions WHERE id = ?", (prod_id,))
    _done(conn, user, "suppression", "production", prod_id, "", "productions")
    return {"ok": True}


# ================================================================== Planning

@router.get("/planning")
def planning(start: Optional[date] = None, end: Optional[date] = None, media: Optional[str] = None,
             client_id: Optional[int] = None, _: dict = Depends(ANY_ROLE),
             conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    start = start or logic.today()
    end = end or (start + timedelta(days=6))
    return logic.build_planning(conn, start, end, media or None, client_id)


@router.post("/planning/history/rebuild")
def rebuild_history(start: date, end: date, user: dict = Depends(ADMIN),
                    conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Recalcule l'historique figé d'une période passée à partir des productions actuelles (correction d'une erreur)."""
    if end < start:
        start, end = end, start
    if (end - start).days > 366:
        raise HTTPException(422, "Période trop longue (un an maximum)")
    n = logic.rebuild_history(conn, start, end)
    _done(conn, user, "recalcul historique", "planning", None, f"{start.isoformat()} → {end.isoformat()} ({n} j)", "productions")
    return {"days": n}


# ================================================================== Tableau de bord

@router.get("/dashboard")
def dashboard(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    ref = logic.today()
    horizon = (ref - timedelta(days=7)).isoformat()
    prods = _filtered(conn, " WHERE p.archived = 0", [], " ORDER BY (p.deadline IS NULL), p.deadline")
    programmed = sorted([p for p in prods if p["start_date"] and p["end_date"] >= horizon], key=lambda p: p["end_date"])
    # vidéo répétée (chaque mois, pendant un événement) entre deux passages : « en pause », rangée dans « à venir »
    paused = [p for p in programmed if p["diffusion_status"] == "A_L_ANTENNE" and p["recur"] and not p["recur"]["today"]]
    on_air = [p for p in programmed if p["diffusion_status"] == "A_L_ANTENNE" and p not in paused]
    recently_ended = [p for p in programmed if p["diffusion_status"] == "TERMINEE"]
    upcoming = [p for p in programmed if p["start_date"] > ref.isoformat()] + [p for p in paused if p["recur"]["next"]]
    upcoming.sort(key=lambda p: (p["recur"] or {}).get("next") or p["start_date"])
    open_prods = [p for p in prods if p["stage"] != "PRET"]
    ready_recent = sorted([p for p in prods if p["stage"] == "PRET" and p["updated_at"] >= horizon],
                          key=lambda p: p["updated_at"], reverse=True)
    issues = [{"production_id": p["id"], "title": p["title"], "client_name": p["client_name"], **i}
              for p in programmed for i in p["issues"]]
    week = logic.build_planning(conn, ref, ref + timedelta(days=6))
    supports = rows(conn.execute("SELECT code, name, color FROM ref_items WHERE kind = 'supports' ORDER BY sort_order"))
    notes = events.notifications(conn, ref)
    return {
        "today": ref.isoformat(),
        "kpi": {
            "on_air": len(on_air),
            "on_air_by_support": [{"code": s["code"], "name": s["name"], "color": s["color"],
                                   "count": sum(1 for p in on_air if p["media"] == s["code"])}
                                  for s in supports if any(p["media"] == s["code"] for p in on_air)],
            "expiring_7": sum(1 for p in on_air if not p["expiry"].get("cycle")
                              and p["expiry"]["level"] in ("today", "critical", "warning")),
            "productions_open": len(open_prods),
            "productions_late": sum(1 for p in open_prods if p["alert"]["level"] == "late"),
            "issues": sum(1 for i in issues if i["level"] == "error") + len(week["overloads"]),
            "upcoming": len(upcoming),
            "events": len(notes),
        },
        "on_air": on_air,
        "recently_ended": recently_ended,
        "upcoming": upcoming[:20],
        "productions": open_prods,
        "productions_ready": ready_recent,
        "issues": issues,
        "overloads": week["overloads"],
        "slots": {s["id"]: s["name"] for s in week["slots"]},
        "events": notes,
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
    for r in conn.execute("SELECT p.id, p.title, p.reference, COALESCE(su.name, p.media) AS sup, cl.name AS cn"
                          " FROM productions p JOIN clients cl ON cl.id = p.client_id"
                          " LEFT JOIN ref_items su ON su.kind = 'supports' AND su.code = p.media"
                          " WHERE p.archived=0 AND (p.title LIKE ? OR p.reference LIKE ?) LIMIT 10", (like, like)):
        out.append({"type": "production", "id": r["id"], "label": r["title"],
                    "sub": " · ".join(x for x in (r["sup"], r["reference"], r["cn"]) if x)})
    # courrier : en cours ET archives (référence, objet, expéditeur, client, texte)
    for r in conn.execute("SELECT m.id, m.reference, m.subject, m.received_date, m.archived, cl.name AS cn FROM mails m"
                          " LEFT JOIN clients cl ON cl.id = m.client_id WHERE m.reference LIKE ? OR m.subject LIKE ?"
                          " OR m.sender LIKE ? OR cl.name LIKE ? OR m.description LIKE ? OR m.text_content LIKE ?"
                          " ORDER BY m.received_date DESC LIMIT 10", (like,) * 6):
        d = r["received_date"]
        out.append({"type": "courrier", "id": r["id"], "label": f"{r['reference']} — {r['subject']}",
                    "sub": f"{d[8:10]}/{d[5:7]}/{d[:4]}{' · ' + r['cn'] if r['cn'] else ''}{' · archivé' if r['archived'] else ''}"})
    return out
