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

def _spot_cells(conn: sqlite3.Connection, start: date, end: date, slots: list[dict[str, Any]], *,
                media: str | None = None, client_id: int | None = None, include_archived: bool = False,
                include_ended: bool = False, spot_id: int | None = None
                ) -> tuple[list[dict[str, Any]], dict[tuple[str, int], list[dict[str, Any]]]]:
    """Calcule, à partir des spots actuels, ce qui est programmé chaque jour sur chaque écran."""
    sql = SPOT_SELECT + " WHERE s.start_date <= ? AND s.end_date >= ?"
    params: list[Any] = [end.isoformat(), start.isoformat()]
    if not include_archived:
        sql += " AND s.archived = 0"
    if not include_ended:
        sql += " AND s.status != 'TERMINE'"
    if media:
        sql += " AND s.media = ?"
        params.append(media)
    if client_id:
        sql += " AND c.client_id = ?"
        params.append(client_id)
    if spot_id:
        sql += " AND s.id = ?"
        params.append(spot_id)
    spots = enrich_spots(conn, rows(conn.execute(sql, params)))
    slot_ids = {s["id"] for s in slots}
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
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
                    "client_id": sp["client_id"], "client_name": sp["client_name"],
                    "campaign_name": sp["campaign_name"], "duration_sec": sp["duration_sec"],
                    "passages": pl["passages_per_day"], "status": sp["effective_status"],
                    "has_error": any(i["level"] == "error" for i in sp["issues"]),
                })
    return spots, cells


def _write_log(conn: sqlite3.Connection, cells: dict[tuple[str, int], list[dict[str, Any]]],
               slots: dict[int, dict[str, Any]]) -> None:
    conn.executemany(
        "INSERT INTO diffusion_log(day, slot_id, slot_name, slot_media, slot_category, slot_start, slot_end, slot_order,"
        " capacity_sec, spot_id, title, reference, client_id, client_name, campaign_name, duration_sec, passages, status)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(d, sid, slots[sid]["name"], slots[sid]["media"], slots[sid]["category"], slots[sid]["start_time"] or "",
          slots[sid]["end_time"] or "", slots[sid]["sort_order"], slots[sid]["capacity_sec"], it["spot_id"], it["title"],
          it["reference"] or "", it["client_id"], it["client_name"], it["campaign_name"], it["duration_sec"],
          it["passages"], it["status"])
         for (d, sid), items in cells.items() for it in items])


def freeze_history(conn: sqlite3.Connection, upto: date | None = None) -> int:
    """Fige dans l'historique (diffusion_log) tous les jours passés pas encore figés.

    Appelé à chaque consultation du planning et avant toute modification d'un spot ou d'un créneau :
    les jours passés gardent ainsi ce qui était programmé, même si le spot est ensuite modifié,
    archivé ou supprimé. Renvoie le nombre de jours figés."""
    upto = upto or today() - timedelta(days=1)
    first, last = (parse_date(x) for x in conn.execute("SELECT MIN(day), MAX(day) FROM diffusion_days").fetchone())
    oldest = parse_date(conn.execute("SELECT MIN(start_date) FROM spots").fetchone()[0])
    ranges: list[tuple[date, date, bool]] = []  # (début, fin, reconstitution)
    if last is None:
        # première fois : on reconstitue le passé à partir des spots existants (archivés et terminés compris)
        if oldest and oldest <= upto:
            ranges.append((oldest, upto, True))
    else:
        if oldest and oldest < first:  # spot saisi après coup, antérieur à tout l'historique
            ranges.append((oldest, min(first - timedelta(days=1), upto), True))
        if last < upto:
            ranges.append((last + timedelta(days=1), upto, False))
    if not ranges:
        return 0
    all_slots = rows(conn.execute("SELECT * FROM slots"))
    by_id = {s["id"]: s for s in all_slots}
    n = 0
    for start, end, backfill in ranges:
        cur = start
        while cur <= end:
            stop = min(cur + timedelta(days=91), end)
            _, cells = _spot_cells(conn, cur, stop, all_slots, include_archived=backfill, include_ended=backfill)
            _write_log(conn, cells, by_id)
            conn.executemany("INSERT OR IGNORE INTO diffusion_days(day) VALUES (?)",
                             [((cur + timedelta(days=i)).isoformat(),) for i in range((stop - cur).days + 1)])
            n += (stop - cur).days + 1
            cur = stop + timedelta(days=1)
    conn.commit()
    return n


def add_spot_to_history(conn: sqlite3.Connection, spot_id: int) -> None:
    """Spot saisi après coup avec des dates passées : on l'ajoute aux jours déjà figés."""
    first, last = (parse_date(x) for x in conn.execute("SELECT MIN(day), MAX(day) FROM diffusion_days").fetchone())
    sp = conn.execute("SELECT start_date FROM spots WHERE id = ?", (spot_id,)).fetchone()
    if not last or not sp or (parse_date(sp[0]) or last) > last:
        return  # jours encore non figés : ils le seront au prochain passage de freeze_history
    all_slots = rows(conn.execute("SELECT * FROM slots"))
    start = max(parse_date(sp[0]), first)
    conn.execute("DELETE FROM diffusion_log WHERE spot_id = ? AND day BETWEEN ? AND ?",
                 (spot_id, start.isoformat(), last.isoformat()))
    _, cells = _spot_cells(conn, start, last, all_slots, spot_id=spot_id)
    _write_log(conn, cells, {s["id"]: s for s in all_slots})


def rebuild_history(conn: sqlite3.Connection, start: date, end: date) -> int:
    """Recalcule l'historique d'une période passée à partir des spots actuels (correction d'erreur de saisie)."""
    end = min(end, today() - timedelta(days=1))
    if end < start:
        return 0
    freeze_history(conn)
    conn.execute("DELETE FROM diffusion_log WHERE day BETWEEN ? AND ?", (start.isoformat(), end.isoformat()))
    all_slots = rows(conn.execute("SELECT * FROM slots"))
    cur, n = start, 0
    while cur <= end:
        stop = min(cur + timedelta(days=91), end)
        _, cells = _spot_cells(conn, cur, stop, all_slots, include_archived=True)
        _write_log(conn, cells, {s["id"]: s for s in all_slots})
        conn.executemany("INSERT OR IGNORE INTO diffusion_days(day) VALUES (?)",
                         [((cur + timedelta(days=i)).isoformat(),) for i in range((stop - cur).days + 1)])
        n += (stop - cur).days + 1
        cur = stop + timedelta(days=1)
    conn.commit()
    return n


def spot_history(conn: sqlite3.Connection, spot_id: int) -> dict[str, Any]:
    r = conn.execute("SELECT COUNT(DISTINCT day), COALESCE(SUM(passages), 0), MIN(day), MAX(day)"
                     " FROM diffusion_log WHERE spot_id = ?", (spot_id,)).fetchone()
    return {"days": r[0], "passages": r[1], "first": r[2], "last": r[3]}


def build_planning(conn: sqlite3.Connection, start: date, end: date, media: str | None = None,
                   client_id: int | None = None) -> dict[str, Any]:
    """Planning d'une période : les jours passés viennent de l'historique figé, les autres du calcul en direct."""
    if end < start:
        start, end = end, start
    if (end - start).days > 92:
        end = start + timedelta(days=92)
    freeze_history(conn)
    ref = today()

    slot_sql = "SELECT * FROM slots WHERE active = 1"
    params: list[Any] = []
    if media:
        slot_sql += " AND media = ?"
        params.append(media)
    slots = rows(conn.execute(slot_sql + " ORDER BY media DESC, sort_order, start_time", params))

    # 1) jours passés : historique figé
    cells: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    cap: dict[tuple[str, int], int] = {}
    hist_end = min(end, ref - timedelta(days=1))
    frozen: list[str] = []
    if start <= hist_end:
        frozen = [r[0] for r in conn.execute("SELECT day FROM diffusion_days WHERE day BETWEEN ? AND ?",
                                             (start.isoformat(), hist_end.isoformat()))]
        hsql = "SELECT * FROM diffusion_log WHERE day BETWEEN ? AND ?"
        hp: list[Any] = [start.isoformat(), hist_end.isoformat()]
        if media:
            hsql += " AND slot_media = ?"
            hp.append(media)
        if client_id:
            hsql += " AND client_id = ?"
            hp.append(client_id)
        existing = {s["id"] for s in slots}
        current = {s["id"]: s for s in rows(conn.execute("SELECT * FROM slots"))}
        for h in rows(conn.execute(hsql + " ORDER BY id", hp)):
            if h["slot_id"] not in existing:  # écran désactivé ou supprimé depuis : on l'affiche quand même
                cur_slot = current.get(h["slot_id"])
                slots.append({"id": h["slot_id"], "media": h["slot_media"], "category": h["slot_category"],
                              "name": h["slot_name"], "start_time": h["slot_start"], "end_time": h["slot_end"],
                              "capacity_sec": h["capacity_sec"], "sort_order": h["slot_order"],
                              "active": cur_slot["active"] if cur_slot else 0, "history_only": True})
                existing.add(h["slot_id"])
            cells[(h["day"], h["slot_id"])].append({
                "spot_id": h["spot_id"], "title": h["title"], "reference": h["reference"],
                "client_name": h["client_name"], "duration_sec": h["duration_sec"], "passages": h["passages"],
                "status": "HISTORIQUE", "has_error": False, "history": True})
            cap[(h["day"], h["slot_id"])] = h["capacity_sec"]
        slots.sort(key=lambda s: (s["media"] != "TV", s["sort_order"], s["start_time"] or ""))
    frozen_set = set(frozen)

    # 2) aujourd'hui et la suite (ou jours passés pas encore figés) : calcul en direct
    live_start = start
    while live_start <= end and live_start.isoformat() in frozen_set:
        live_start += timedelta(days=1)
    spots: list[dict[str, Any]] = []
    if live_start <= end:
        spots, live = _spot_cells(conn, live_start, end, [s for s in slots if not s.get("history_only")],
                                  media=media, client_id=client_id)
        for k, items in live.items():
            if k[0] not in frozen_set:
                cells[k].extend(items)

    days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
    slot_cap = {s["id"]: s["capacity_sec"] for s in slots}
    entries, overloads = [], []
    for (d, slot_id), items in sorted(cells.items()):
        c = cap.get((d, slot_id), slot_cap.get(slot_id, 0))
        used = sum(i["duration_sec"] * i["passages"] for i in items)
        entries.append({"date": d, "slot_id": slot_id, "items": items, "used_sec": used,
                        "capacity_sec": c, "overload": used > c, "history": d in frozen_set})
        if used > c:
            overloads.append({"date": d, "slot_id": slot_id, "used_sec": used, "capacity_sec": c})

    spot_issues_list = [
        {"spot_id": s["id"], "title": s["title"], "client_name": s["client_name"], **i}
        for s in spots for i in s["issues"]
    ]
    return {
        "start": start.isoformat(), "end": end.isoformat(), "today": ref.isoformat(),
        "days": days, "history_days": sorted(frozen_set),
        "slots": slots, "entries": entries,
        "overloads": overloads, "issues": spot_issues_list,
    }
