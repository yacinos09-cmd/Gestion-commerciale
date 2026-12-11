"""Listes de référence modifiables par l'administrateur et événements annuels du planning."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException

from . import config, events, logic
from .db import get_db, one, rows
from .realtime import hub
from .schemas import EventIn, EventOverrideIn, RefItemIn
from .security import ADMIN, ANY_ROLE, CAN_EVENTS, audit

router = APIRouter(prefix="/api")

CODED = ("supports", "slot_categories", "voice_langs")  # le code sert de clé ailleurs : il ne change plus


def reference_lists(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in config.REF_KINDS}
    for r in rows(conn.execute("SELECT * FROM ref_items ORDER BY kind, sort_order, name COLLATE NOCASE")):
        if r["kind"] in out:
            out[r["kind"]].append(r)
    return out


def _usage(conn: sqlite3.Connection, item: dict[str, Any]) -> int:
    k, code = item["kind"], item["code"]
    q = {
        "supports": ("SELECT (SELECT COUNT(*) FROM productions WHERE media = ?) + (SELECT COUNT(*) FROM slots WHERE media = ?)"
                     " + (SELECT COUNT(*) FROM ref_items WHERE kind = 'slot_categories' AND parent = ?)", (code,) * 3),
        "slot_categories": ("SELECT COUNT(*) FROM slots WHERE category = ?", (code,)),
        "voice_langs": ("SELECT COUNT(*) FROM production_voiceovers WHERE lang = ? AND (required = 1 OR recorded = 1)",
                        (code,)),
        "formats": ("SELECT COUNT(*) FROM productions WHERE format = ?", (item["name"],)),
        "job_titles": ("SELECT COUNT(*) FROM users WHERE job_title_id = ?", (item["id"],)),
    }[k]
    return conn.execute(*q).fetchone()[0]


def _get_item(conn: sqlite3.Connection, kind: str, item_id: int) -> dict[str, Any]:
    it = one(conn, "SELECT * FROM ref_items WHERE id = ? AND kind = ?", (item_id, kind))
    if not it:
        raise HTTPException(404, "Élément introuvable")
    return it


def _check_kind(kind: str) -> None:
    if kind not in config.REF_KINDS:
        raise HTTPException(404, "Liste inconnue")


def _validate(conn: sqlite3.Connection, kind: str, data: RefItemIn, item_id: Optional[int] = None) -> None:
    clash = one(conn, "SELECT id FROM ref_items WHERE kind = ? AND name = ? COLLATE NOCASE AND id != ?",
                (kind, data.name.strip(), item_id or 0))
    if clash:
        raise HTTPException(409, f"« {data.name.strip()} » existe déjà dans cette liste")
    if kind == "slot_categories" and data.parent and not one(
            conn, "SELECT id FROM ref_items WHERE kind = 'supports' AND code = ?", (data.parent,)):
        raise HTTPException(422, "Support inconnu pour cette catégorie d'écran")


def _done(conn: sqlite3.Connection, user: dict, action: str, kind: str, item_id: Optional[int], details: str) -> None:
    audit(conn, user, action, config.REF_KINDS.get(kind, kind).lower(), item_id, details)
    conn.commit()
    hub.notify("reference", user.get("full_name") or user["username"])


@router.get("/reference")
def get_reference(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    lists = reference_lists(conn)
    for items in lists.values():
        for it in items:
            it["used"] = _usage(conn, it)
    return lists


@router.post("/reference/{kind}", status_code=201)
def create_item(kind: str, data: RefItemIn, user: dict = Depends(ADMIN),
                conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _check_kind(kind)
    _validate(conn, kind, data)
    if kind in CODED:
        code = (data.code or "").strip().upper()
        if not code:
            raise HTTPException(422, "Code obligatoire (lettres, chiffres, _ : par ex. WEB, AFFICHAGE)")
        if one(conn, "SELECT id FROM ref_items WHERE kind = ? AND code = ?", (kind, code)):
            raise HTTPException(409, f"Le code {code} existe déjà")
    else:
        n = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM ref_items").fetchone()[0]
        code = f"{kind[0].upper()}{n}"
    order = data.sort_order or (conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM ref_items WHERE kind = ?",
                                             (kind,)).fetchone()[0])
    cur = conn.execute("INSERT INTO ref_items(kind, code, name, parent, duration_sec, color, sort_order, active)"
                       " VALUES (?,?,?,?,?,?,?,?)",
                       (kind, code, data.name.strip(), data.parent if kind == "slot_categories" else "",
                        data.duration_sec if kind == "formats" else None, data.color, order, int(data.active)))
    _done(conn, user, "création", kind, cur.lastrowid, data.name)
    return _get_item(conn, kind, cur.lastrowid)


@router.put("/reference/{kind}/{item_id}")
def update_item(kind: str, item_id: int, data: RefItemIn, user: dict = Depends(ADMIN),
                conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _check_kind(kind)
    old = _get_item(conn, kind, item_id)
    _validate(conn, kind, data, item_id)
    parent = data.parent if kind == "slot_categories" else ""
    if kind == "slot_categories" and parent and parent != old["parent"]:
        bad = conn.execute("SELECT COUNT(*) FROM slots WHERE category = ? AND media != ?", (old["code"], parent)).fetchone()[0]
        if bad:
            raise HTTPException(409, f"{bad} écran(s) d'un autre support utilisent cette catégorie")
    conn.execute("UPDATE ref_items SET name=?, parent=?, duration_sec=?, color=?, sort_order=?, active=? WHERE id=?",
                 (data.name.strip(), parent, data.duration_sec if kind == "formats" else None, data.color,
                  data.sort_order, int(data.active), item_id))
    if kind == "formats" and old["name"] != data.name.strip():  # les productions suivent le nouveau nom
        conn.execute("UPDATE productions SET format = ? WHERE format = ?", (data.name.strip(), old["name"]))
    _done(conn, user, "modification", kind, item_id,
          f"{old['name']} → {data.name.strip()}" if old["name"] != data.name.strip() else data.name)
    return _get_item(conn, kind, item_id)


@router.delete("/reference/{kind}/{item_id}")
def delete_item(kind: str, item_id: int, user: dict = Depends(ADMIN),
                conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    _check_kind(kind)
    it = _get_item(conn, kind, item_id)
    n = _usage(conn, it)
    if n:
        raise HTTPException(409, f"« {it['name']} » est utilisé {n} fois : désactivez-le plutôt (il restera sur les fiches existantes)")
    conn.execute("DELETE FROM ref_items WHERE id = ?", (item_id,))
    _done(conn, user, "suppression", kind, item_id, it["name"])
    return {"ok": True}


# ================================================================== Événements annuels

def _event(conn: sqlite3.Connection, event_id: int) -> dict[str, Any]:
    ev = one(conn, "SELECT * FROM annual_events WHERE id = ?", (event_id,))
    if not ev:
        raise HTTPException(404, "Événement introuvable")
    return ev


def _done_ev(conn: sqlite3.Connection, user: dict, action: str, event_id: Optional[int], details: str) -> None:
    audit(conn, user, action, "événement", event_id, details)
    conn.commit()
    hub.notify("events", user.get("full_name") or user["username"])


@router.get("/events")
def list_events(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    """Événements avec leurs prochaines dates (année en cours, suivante) et corrections."""
    ref = logic.today()
    occ = events.occurrences(conn, date(ref.year - 1, 1, 1), date(ref.year + 2, 12, 31), include_inactive=True)
    out = []
    linked = {r[0]: r[1] for r in conn.execute(
        "SELECT recur_event_id, COUNT(*) FROM productions WHERE recur_kind = 'EVENEMENT' AND archived = 0"
        " AND end_date >= ? GROUP BY recur_event_id", (ref.isoformat(),))}
    for ev in rows(conn.execute("SELECT * FROM annual_events ORDER BY kind, month, day")):
        ev["productions"] = linked.get(ev["id"], 0)
        mine = [o for o in occ if o["event_id"] == ev["id"]]
        ev["next"] = next((o for o in mine if o["end"] >= ref.isoformat()), None)
        ev["occurrences"] = [o for o in mine if o["end"] >= date(ref.year - 1, 1, 1).isoformat()]
        ev["date_label"] = (f"{ev['day']} {config.HIJRI_MONTHS[ev['month'] - 1]} (calendrier hégirien)"
                            if ev["kind"] == "HIJRI" else f"{ev['day']:02d}/{ev['month']:02d} chaque année")
        out.append(ev)
    return sorted(out, key=lambda e: (e["next"]["start"] if e["next"] else "9999", e["name"]))


@router.get("/events/occurrences")
def event_occurrences(start: date, end: date, _: dict = Depends(ANY_ROLE),
                      conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    if end < start:
        start, end = end, start
    end = min(end, start + timedelta(days=800))
    return events.occurrences(conn, start, end)


@router.get("/events/notifications")
def event_notifications(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    return events.notifications(conn)


@router.post("/events", status_code=201)
def create_event(data: EventIn, user: dict = Depends(CAN_EVENTS), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    cur = conn.execute("INSERT INTO annual_events(name, kind, month, day, duration_days, notice_days, color, active, notes)"
                       " VALUES (?,?,?,?,?,?,?,?,?)",
                       (data.name.strip(), data.kind, data.month, data.day, data.duration_days, data.notice_days,
                        data.color, int(data.active), data.notes))
    _done_ev(conn, user, "création", cur.lastrowid, data.name)
    return _event(conn, cur.lastrowid)


@router.put("/events/{event_id}")
def update_event(event_id: int, data: EventIn, user: dict = Depends(CAN_EVENTS),
                 conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    old = _event(conn, event_id)
    logic.freeze_history(conn)  # les productions diffusées pendant l'événement : le passé reste tel quel
    conn.execute("UPDATE annual_events SET name=?, kind=?, month=?, day=?, duration_days=?, notice_days=?, color=?,"
                 " active=?, notes=? WHERE id=?",
                 (data.name.strip(), data.kind, data.month, data.day, data.duration_days, data.notice_days, data.color,
                  int(data.active), data.notes, event_id))
    if old["kind"] != data.kind:  # les corrections n'ont plus de sens (années d'un autre calendrier)
        conn.execute("DELETE FROM event_overrides WHERE event_id = ?", (event_id,))
    _done_ev(conn, user, "modification", event_id, data.name)
    return _event(conn, event_id)


@router.delete("/events/{event_id}")
def delete_event(event_id: int, user: dict = Depends(CAN_EVENTS),
                 conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    ev = _event(conn, event_id)
    used = conn.execute("SELECT COUNT(*) FROM productions WHERE recur_kind = 'EVENEMENT' AND recur_event_id = ?"
                        " AND archived = 0 AND end_date >= ?", (event_id, logic.today().isoformat())).fetchone()[0]
    if used:
        raise HTTPException(409, f"{used} production(s) sont programmées pendant cet événement : modifiez leur diffusion"
                                 " ou désactivez l'événement au lieu de le supprimer")
    logic.freeze_history(conn)
    conn.execute("DELETE FROM annual_events WHERE id = ?", (event_id,))
    _done_ev(conn, user, "suppression", event_id, ev["name"])
    return {"ok": True}


@router.put("/events/{event_id}/override")
def set_override(event_id: int, data: EventOverrideIn, user: dict = Depends(CAN_EVENTS),
                 conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Corrige la date d'une année (ex. Ramadan annoncé un jour plus tard que la date calculée)."""
    ev = _event(conn, event_id)
    logic.freeze_history(conn)
    label = f"{ev['name']} {data.occ_year}{' H' if ev['kind'] == 'HIJRI' else ''}"
    if data.start_date is None:
        conn.execute("DELETE FROM event_overrides WHERE event_id = ? AND occ_year = ?", (event_id, data.occ_year))
        _done_ev(conn, user, "date recalculée", event_id, label)
    else:
        computed = (date(data.occ_year, ev["month"], min(ev["day"], 28 if ev["month"] == 2 else ev["day"]))
                    if ev["kind"] == "FIXE" else events.hijri_to_date(data.occ_year, ev["month"], ev["day"]))
        if abs((data.start_date - computed).days) > 45:
            raise HTTPException(422, f"Date trop éloignée de la date prévue ({computed.strftime('%d/%m/%Y')}) :"
                                     " vérifiez l'année")
        conn.execute("INSERT INTO event_overrides(event_id, occ_year, start_date, note, updated_by) VALUES (?,?,?,?,?)"
                     " ON CONFLICT(event_id, occ_year) DO UPDATE SET start_date=excluded.start_date, note=excluded.note,"
                     " updated_by=excluded.updated_by",
                     (event_id, data.occ_year, data.start_date.isoformat(), data.note,
                      user.get("full_name") or user["username"]))
        _done_ev(conn, user, "date corrigée", event_id, f"{label} : {data.start_date.strftime('%d/%m/%Y')}")
    return {"ok": True, "event": list_events(user, conn)}
