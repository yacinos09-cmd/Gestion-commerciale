"""Règles métier : statuts effectifs, alertes, planning et contrôles de cohérence."""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from . import config
from .db import get_setting, rows


def today() -> date:
    return date.today()


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


# ---------------------------------------------------------------- Spots

def effective_spot_status(spot: dict[str, Any], ref: date | None = None) -> str:
    ref = ref or today()
    start, end = parse_date(spot.get("start_date")), parse_date(spot.get("end_date"))
    status = spot.get("status", "EN_PRODUCTION")
    if status == "TERMINE" or (end and end < ref):
        return "TERMINE"
    if status in ("VALIDE", "EN_COURS") and start and end and start <= ref <= end:
        return "EN_COURS"
    if status == "EN_COURS" and start and start > ref:
        return "VALIDE"
    return status


def expiry_info(end_date: str | None, warn: int = 7, crit: int = 3, ref: date | None = None) -> dict[str, Any]:
    ref = ref or today()
    end = parse_date(end_date)
    if not end:
        return {"days_left": None, "level": "none", "label": "—"}
    d = (end - ref).days
    if d < 0:
        return {"days_left": d, "level": "expired", "label": f"Expiré depuis {-d} j"}
    if d == 0:
        return {"days_left": 0, "level": "today", "label": "Sort aujourd'hui"}
    if d <= crit:
        return {"days_left": d, "level": "critical", "label": f"Expire dans {d} j"}
    if d <= warn:
        return {"days_left": d, "level": "warning", "label": f"Expire dans {d} j"}
    return {"days_left": d, "level": "ok", "label": f"{d} j restants"}


def thresholds(conn: sqlite3.Connection) -> tuple[int, int, int]:
    def _int(key: str, default: int) -> int:
        try:
            return int(get_setting(conn, key, str(default)))
        except ValueError:
            return default

    return _int("alert_days_warning", 7), _int("alert_days_critical", 3), _int("production_alert_days", 3)


SPOT_SELECT = """
SELECT s.*, c.name AS campaign_name, c.client_id, cl.name AS client_name,
       c.start_date AS campaign_start, c.end_date AS campaign_end,
       p.stage AS production_stage, p.title AS production_title
FROM spots s
JOIN campaigns c ON c.id = s.campaign_id
JOIN clients cl ON cl.id = c.client_id
LEFT JOIN productions p ON p.id = s.production_id
"""


def placements_for(conn: sqlite3.Connection, spot_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    out: dict[int, list[dict[str, Any]]] = defaultdict(list)
    if not spot_ids:
        return out
    q = ",".join("?" * len(spot_ids))
    for r in conn.execute(
        f"SELECT pl.*, sl.name AS slot_name, sl.media AS slot_media, sl.category AS slot_category,"
        f" sl.start_time, sl.end_time FROM placements pl JOIN slots sl ON sl.id = pl.slot_id"
        f" WHERE pl.spot_id IN ({q}) ORDER BY sl.sort_order",
        spot_ids,
    ):
        out[r["spot_id"]].append(dict(r))
    return out


def spot_issues(spot: dict[str, Any], placements: list[dict[str, Any]], ref: date | None = None) -> list[dict[str, str]]:
    ref = ref or today()
    issues: list[dict[str, str]] = []
    start, end = parse_date(spot.get("start_date")), parse_date(spot.get("end_date"))
    eff = effective_spot_status(spot, ref)
    if start and end and end < start:
        issues.append({"level": "error", "msg": "Période invalide : la date de fin précède la date de début"})
    if "1" not in (spot.get("active_days") or ""):
        issues.append({"level": "error", "msg": "Aucun jour de diffusion actif"})
    if placements and spot.get("status") == "EN_PRODUCTION" and eff != "TERMINE":
        lvl = "error" if start and start <= ref else "warning"
        issues.append({"level": lvl, "msg": "Spot programmé à l'antenne mais pas encore validé / bon à diffuser"})
    if spot.get("production_id") and spot.get("production_stage") and spot["production_stage"] != "PRET" \
            and spot.get("status") in ("VALIDE", "EN_COURS") and eff != "TERMINE":
        issues.append({"level": "error",
                       "msg": f"Production liée non prête à antenne (étape : "
                              f"{config.STAGE_LABELS.get(spot['production_stage'], spot['production_stage'])})"})
    for pl in placements:
        if pl.get("slot_media") and pl["slot_media"] != spot.get("media"):
            issues.append({"level": "error",
                           "msg": f"Créneau « {pl['slot_name']} » ({pl['slot_media']}) incompatible avec un spot {spot.get('media')}"})
    cs, ce = parse_date(spot.get("campaign_start")), parse_date(spot.get("campaign_end"))
    if (cs and start and start < cs) or (ce and end and end > ce):
        issues.append({"level": "warning", "msg": "Dates du spot hors de la période de la campagne"})
    if not placements and eff in ("VALIDE", "EN_COURS"):
        issues.append({"level": "warning", "msg": "Aucun créneau de diffusion programmé"})
    return issues


def enrich_spots(conn: sqlite3.Connection, spots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    warn, crit, _ = thresholds(conn)
    pls = placements_for(conn, [s["id"] for s in spots])
    ref = today()
    for s in spots:
        s["placements"] = pls.get(s["id"], [])
        s["effective_status"] = effective_spot_status(s, ref)
        s["expiry"] = expiry_info(s["end_date"], warn, crit, ref)
        s["issues"] = spot_issues(s, s["placements"], ref)
        s["passages_per_day"] = sum(p["passages_per_day"] for p in s["placements"])
    return spots


# ---------------------------------------------------------------- Productions

def production_alert(p: dict[str, Any], days: int = 3, ref: date | None = None) -> dict[str, Any]:
    ref = ref or today()
    idx = config.STAGES.index(p["stage"]) if p.get("stage") in config.STAGES else 0
    progress = round(idx / (len(config.STAGES) - 1) * 100)
    dl = parse_date(p.get("deadline"))
    if p.get("stage") == "PRET":
        return {"progress": 100, "level": "done", "label": "Prêt antenne", "days_left": (dl - ref).days if dl else None}
    if not dl:
        return {"progress": progress, "level": "none", "label": "Sans échéance", "days_left": None}
    d = (dl - ref).days
    if d < 0:
        return {"progress": progress, "level": "late", "label": f"En retard de {-d} j", "days_left": d}
    if d == 0:
        return {"progress": progress, "level": "today", "label": "Échéance aujourd'hui", "days_left": 0}
    if d <= days:
        return {"progress": progress, "level": "soon", "label": f"Échéance dans {d} j", "days_left": d}
    return {"progress": progress, "level": "ok", "label": f"{d} j avant échéance", "days_left": d}


def voiceovers_for(conn: sqlite3.Connection, prod_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """Voix off par production : toujours les 5 langues, dans l'ordre Afar, Français, Arabe, Somali, Anglais."""
    found: dict[tuple[int, str], dict[str, Any]] = {}
    if prod_ids:
        q = ",".join("?" * len(prod_ids))
        for r in conn.execute(f"SELECT * FROM production_voiceovers WHERE production_id IN ({q})", prod_ids):
            found[(r["production_id"], r["lang"])] = dict(r)
    out: dict[int, list[dict[str, Any]]] = {}
    for pid in prod_ids:
        out[pid] = [
            {"lang": lang, "label": config.VOICE_LANG_LABELS[lang],
             "required": bool(found.get((pid, lang), {}).get("required")),
             "recorded": bool(found.get((pid, lang), {}).get("recorded")),
             "recorded_at": found.get((pid, lang), {}).get("recorded_at"),
             "recorded_by": found.get((pid, lang), {}).get("recorded_by", "")}
            for lang in config.VOICE_LANGS
        ]
    return out


def save_voiceovers(conn: sqlite3.Connection, prod_id: int, items: list[Any], by: str) -> list[str]:
    """Enregistre l'état des voix off ; renvoie la liste des changements (pour l'historique)."""
    current = {v["lang"]: v for v in voiceovers_for(conn, [prod_id])[prod_id]}
    changes: list[str] = []
    for it in items:
        required = bool(it.required or it.recorded)
        recorded = bool(it.recorded)
        old = current[it.lang]
        if old["required"] == required and old["recorded"] == recorded:
            continue
        recorded_at = old["recorded_at"] if (recorded and old["recorded"]) else (
            datetime.now().strftime("%Y-%m-%d %H:%M:%S") if recorded else None)
        conn.execute(
            "INSERT INTO production_voiceovers(production_id, lang, required, recorded, recorded_at, recorded_by)"
            " VALUES (?,?,?,?,?,?) ON CONFLICT(production_id, lang) DO UPDATE SET required=excluded.required,"
            " recorded=excluded.recorded, recorded_at=excluded.recorded_at, recorded_by=excluded.recorded_by",
            (prod_id, it.lang, int(required), int(recorded), recorded_at,
             (by if recorded and not old["recorded"] else old["recorded_by"]) if recorded else ""))
        label = config.VOICE_LANG_LABELS[it.lang]
        if recorded and not old["recorded"]:
            changes.append(f"voix off {label} enregistrée")
        elif old["recorded"] and not recorded:
            changes.append(f"voix off {label} à refaire")
        elif required != old["required"]:
            changes.append(f"voix off {label} {'prévue' if required else 'retirée'}")
    return changes


# ---------------------------------------------------------------- Planning

def build_planning(conn: sqlite3.Connection, start: date, end: date, media: str | None = None,
                   client_id: int | None = None) -> dict[str, Any]:
    if end < start:
        start, end = end, start
    if (end - start).days > 92:
        end = start + timedelta(days=92)

    slot_sql = "SELECT * FROM slots WHERE active = 1"
    params: list[Any] = []
    if media:
        slot_sql += " AND media = ?"
        params.append(media)
    slots = rows(conn.execute(slot_sql + " ORDER BY media DESC, sort_order, start_time", params))

    sql = SPOT_SELECT + " WHERE s.archived = 0 AND s.start_date <= ? AND s.end_date >= ? AND s.status != 'TERMINE'"
    p2: list[Any] = [end.isoformat(), start.isoformat()]
    if media:
        sql += " AND s.media = ?"
        p2.append(media)
    if client_id:
        sql += " AND c.client_id = ?"
        p2.append(client_id)
    spots = enrich_spots(conn, rows(conn.execute(sql, p2)))

    days = [(start + timedelta(days=i)) for i in range((end - start).days + 1)]
    slot_ids = {s["id"] for s in slots}
    cells: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for sp in spots:
        s_start, s_end = parse_date(sp["start_date"]), parse_date(sp["end_date"])
        if not s_start or not s_end:
            continue
        mask = (sp["active_days"] or "1111111").ljust(7, "0")
        for d in days:
            if not (s_start <= d <= s_end) or mask[d.weekday()] != "1":
                continue
            for pl in sp["placements"]:
                if pl["slot_id"] not in slot_ids:
                    continue
                cells[(d.isoformat(), pl["slot_id"])].append({
                    "spot_id": sp["id"], "title": sp["title"], "reference": sp["reference"],
                    "client_name": sp["client_name"], "duration_sec": sp["duration_sec"],
                    "passages": pl["passages_per_day"], "status": sp["effective_status"],
                    "has_error": any(i["level"] == "error" for i in sp["issues"]),
                })

    cap = {s["id"]: s["capacity_sec"] for s in slots}
    entries = []
    overloads = []
    for (d, slot_id), items in sorted(cells.items()):
        used = sum(i["duration_sec"] * i["passages"] for i in items)
        entries.append({"date": d, "slot_id": slot_id, "items": items, "used_sec": used,
                        "capacity_sec": cap.get(slot_id, 0), "overload": used > cap.get(slot_id, 0)})
        if used > cap.get(slot_id, 0):
            overloads.append({"date": d, "slot_id": slot_id, "used_sec": used, "capacity_sec": cap[slot_id]})

    spot_issues_list = [
        {"spot_id": s["id"], "title": s["title"], "client_name": s["client_name"], **i}
        for s in spots for i in s["issues"]
    ]
    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "days": [d.isoformat() for d in days],
        "slots": slots, "entries": entries,
        "overloads": overloads, "issues": spot_issues_list,
    }
