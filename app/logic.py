"""Règles métier : statut de diffusion, alertes, planning et contrôles de cohérence."""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from . import config
from . import events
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


# ---------------------------------------------------------------- Productions & diffusion
#
# Depuis la v1.4, « spot » et « production » ne font qu'un : la fiche de production garde toutes ses
# propriétés (étapes, voix off, format, support…) et porte aussi sa programmation à l'antenne
# (période, jours, écrans). Elle est « bon à diffuser » quand son étape est « Prêt antenne ».

def diffusion_status(p: dict[str, Any], ref: date | None = None) -> str:
    ref = ref or today()
    start, end = parse_date(p.get("start_date")), parse_date(p.get("end_date"))
    if not start or not end:
        return "NON_PROGRAMMEE"
    if end < ref:
        return "TERMINEE"
    if p.get("stage") != "PRET":
        return "EN_PRODUCTION"
    if start > ref:
        return "PROGRAMMEE"
    return "A_L_ANTENNE"


def expiry_info(end_date: str | None, warn: int = 7, crit: int = 3, ref: date | None = None) -> dict[str, Any]:
    ref = ref or today()
    end = parse_date(end_date)
    if not end:
        return {"days_left": None, "level": "none", "label": "—"}
    d = (end - ref).days
    if d < 0:
        return {"days_left": d, "level": "expired", "label": f"Terminée depuis {-d} j"}
    if d == 0:
        return {"days_left": 0, "level": "today", "label": "Sort aujourd'hui"}
    if d <= crit:
        return {"days_left": d, "level": "critical", "label": f"Sortie d'antenne dans {d} j"}
    if d <= warn:
        return {"days_left": d, "level": "warning", "label": f"Sortie d'antenne dans {d} j"}
    return {"days_left": d, "level": "ok", "label": f"{d} j restants"}


def thresholds(conn: sqlite3.Connection) -> tuple[int, int, int]:
    def _int(key: str, default: int) -> int:
        try:
            return int(get_setting(conn, key, str(default)))
        except ValueError:
            return default

    return _int("alert_days_warning", 7), _int("alert_days_critical", 3), _int("production_alert_days", 3)


# Ordre des écrans : par support (ordre de la liste de référence), puis ordre de l'écran
SLOT_ORDER = ("COALESCE((SELECT r.sort_order FROM ref_items r WHERE r.kind = 'supports' AND r.code = slots.media), 999),"
              " slots.sort_order, slots.start_time")

PRODUCTION_SELECT = """
SELECT p.*, cl.name AS client_name, c.name AS campaign_name,
       c.start_date AS campaign_start, c.end_date AS campaign_end,
       COALESCE(su.name, p.media) AS media_label, COALESCE(su.color, '') AS media_color
FROM productions p
JOIN clients cl ON cl.id = p.client_id
LEFT JOIN campaigns c ON c.id = p.campaign_id
LEFT JOIN ref_items su ON su.kind = 'supports' AND su.code = p.media
"""


def placements_for(conn: sqlite3.Connection, prod_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    out: dict[int, list[dict[str, Any]]] = defaultdict(list)
    if not prod_ids:
        return out
    q = ",".join("?" * len(prod_ids))
    for r in conn.execute(
        f"SELECT pl.*, sl.name AS slot_name, sl.media AS slot_media, sl.category AS slot_category,"
        f" sl.start_time, sl.end_time FROM placements pl JOIN slots sl ON sl.id = pl.slot_id"
        f" WHERE pl.production_id IN ({q}) ORDER BY sl.sort_order",
        prod_ids,
    ):
        out[r["production_id"]].append(dict(r))
    return out


def production_issues(p: dict[str, Any], placements: list[dict[str, Any]], ref: date | None = None
                      ) -> list[dict[str, str]]:
    ref = ref or today()
    issues: list[dict[str, str]] = []
    start, end = parse_date(p.get("start_date")), parse_date(p.get("end_date"))
    status = diffusion_status(p, ref)
    if status in ("NON_PROGRAMMEE", "TERMINEE"):
        return issues
    if start and end and end < start:
        issues.append({"level": "error", "msg": "Période invalide : la date de fin précède la date de début"})
    if "1" not in (p.get("active_days") or ""):
        issues.append({"level": "error", "msg": "Aucun jour de diffusion actif"})
    elif p.get("recur") and not p["recur"]["days"]:
        issues.append({"level": "error", "msg": f"Aucun jour de diffusion : « {p['recur']['label']} » ne tombe jamais"
                                                " dans la période (vérifiez les dates et les jours de la semaine)"})
    if status == "EN_PRODUCTION" and placements:
        lvl = "error" if start and start <= ref else "warning"
        issues.append({"level": lvl, "msg": "Programmée à l'antenne mais pas encore prête (étape : "
                                            f"{config.STAGE_LABELS.get(p.get('stage', ''), p.get('stage'))})"})
    for pl in placements:
        if pl.get("slot_media") and pl["slot_media"] != p.get("media"):
            issues.append({"level": "error",
                           "msg": f"Écran « {pl['slot_name']} » ({pl['slot_media']}) incompatible avec le support "
                                  f"{p.get('media_label') or p.get('media')}"})
    cs, ce = parse_date(p.get("campaign_start")), parse_date(p.get("campaign_end"))
    if (cs and start and start < cs) or (ce and end and end > ce):
        issues.append({"level": "warning", "msg": "Dates de diffusion hors de la période de la campagne"})
    if not placements:
        issues.append({"level": "warning", "msg": "Période de diffusion saisie mais aucun écran programmé"})
    return issues


# ---------------------------------------------------------------- Diffusion répétée (v1.5)
#
# Une production peut ne passer que certains jours de sa période :
#  - MENSUEL   : chaque mois, du jour recur_from au jour recur_to (ex. du 15 au 20 ; du 25 au 5 = à cheval sur 2 mois) ;
#  - EVENEMENT : seulement pendant les occurrences d'un événement annuel (Ramadan, fête nationale…).
# Les jours de la semaine cochés s'appliquent en plus.

def event_windows(conn: sqlite3.Connection, event_ids: set[int], start: date, end: date
                  ) -> dict[int, list[tuple[date, date]]]:
    out: dict[int, list[tuple[date, date]]] = defaultdict(list)
    if not event_ids:
        return out
    for o in events.occurrences(conn, start, end, include_inactive=True):
        if o["event_id"] in event_ids:
            out[o["event_id"]].append((date.fromisoformat(o["start"]), date.fromisoformat(o["end"])))
    return out


def _in_month_window(d: date, first: int, last: int) -> bool:
    nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    month_len = (nxt - timedelta(days=1)).day
    f, t = min(first, month_len), min(last, month_len)
    return f <= d.day <= t if first <= last else (d.day >= f or d.day <= t)


def airs_on(p: dict[str, Any], d: date, windows: dict[int, list[tuple[date, date]]] | None = None) -> bool:
    """La production passe-t-elle à l'antenne ce jour-là (période, jours de la semaine, répétition) ?"""
    start, end = parse_date(p.get("start_date")), parse_date(p.get("end_date"))
    if not start or not end or not (start <= d <= end):
        return False
    if (p.get("active_days") or "1111111").ljust(7, "0")[d.weekday()] != "1":
        return False
    kind = p.get("recur_kind") or ""
    if kind == "MENSUEL" and p.get("recur_from") and p.get("recur_to"):
        return _in_month_window(d, p["recur_from"], p["recur_to"])
    if kind == "EVENEMENT":
        return any(a <= d <= b for a, b in (windows or {}).get(p.get("recur_event_id") or 0, []))
    return True


def recur_label(p: dict[str, Any], event_names: dict[int, str]) -> str:
    kind = p.get("recur_kind") or ""
    if kind == "MENSUEL" and p.get("recur_from") and p.get("recur_to"):
        a, b = p["recur_from"], p["recur_to"]
        return f"Chaque mois, le {a}" if a == b else f"Chaque mois, du {a} au {b}"
    if kind == "EVENEMENT":
        return f"Pendant « {event_names.get(p.get('recur_event_id') or 0, 'événement supprimé')} »"
    return ""


def _recur_info(conn: sqlite3.Connection, items: list[dict[str, Any]], ref: date) -> None:
    rec = [p for p in items if p.get("recur_kind") and p.get("start_date") and p.get("end_date")]
    for p in items:
        p["recur"] = None
    if not rec:
        return
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM annual_events")}
    lo = max(min(parse_date(p["start_date"]) for p in rec), ref - timedelta(days=800))
    hi = min(max(parse_date(p["end_date"]) for p in rec), ref + timedelta(days=1500))
    wins = event_windows(conn, {p["recur_event_id"] for p in rec if p.get("recur_event_id")}, lo, max(lo, hi))
    for p in rec:
        start, end = parse_date(p["start_date"]), parse_date(p["end_date"])
        a, b = max(start, lo), min(end, hi)
        total, nxt, d = 0, None, a
        while d <= b:
            if airs_on(p, d, wins):
                total += 1
                if nxt is None and d >= ref:
                    nxt = d
            d += timedelta(days=1)
        p["recur"] = {"kind": p["recur_kind"], "label": recur_label(p, names), "days": total,
                      "today": airs_on(p, ref, wins), "next": nxt.isoformat() if nxt else None,
                      "window": _current_window(p, ref, wins)}


def _month_len(y: int, m: int) -> int:
    return ((date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)).day


def _shift_month(y: int, m: int, k: int) -> tuple[int, int]:
    n = y * 12 + (m - 1) + k
    return n // 12, n % 12 + 1


def _current_window(p: dict[str, Any], ref: date, wins: dict[int, list[tuple[date, date]]]) -> dict[str, Any] | None:
    """Fenêtre de diffusion en cours (ou la prochaine) d'une vidéo qui revient : ex. du 11 au 15 de ce mois.

    Renvoie les jours de passage de la fenêtre, ceux déjà passés et ceux qui restent, pour afficher
    « 3 j restants ce mois » au lieu du nombre de jours jusqu'à la fin de la période de diffusion."""
    start, end = parse_date(p.get("start_date")), parse_date(p.get("end_date"))
    if not start or not end or end < ref:
        return None
    kind = p.get("recur_kind")
    cands: list[tuple[date, date]] = []
    if kind == "MENSUEL" and p.get("recur_from") and p.get("recur_to"):
        a, b = p["recur_from"], p["recur_to"]
        for k in (-1, 0, 1, 2):
            y, m = _shift_month(ref.year, ref.month, k)
            ws = date(y, m, min(a, _month_len(y, m)))
            y2, m2 = (y, m) if a <= b else _shift_month(y, m, 1)
            we = date(y2, m2, min(b, _month_len(y2, m2)))
            cands.append((ws, we))
    elif kind == "EVENEMENT":
        cands = sorted(wins.get(p.get("recur_event_id") or 0, []))
    for ws, we in cands:
        if we < ref:
            continue
        days = [ws + timedelta(days=i) for i in range((we - ws).days + 1)]
        air = [d for d in days if airs_on(p, d, wins)]
        if not air:
            continue
        done = sum(1 for d in air if d < ref)
        left = sum(1 for d in air if d > ref)
        return {"start": ws.isoformat(), "end": we.isoformat(), "total": len(air), "done": done, "left": left,
                "today": ref in air, "active": ws <= ref, "first": air[0].isoformat(), "last": air[-1].isoformat(),
                "monthly": kind == "MENSUEL"}
    return None


def cycle_expiry(p: dict[str, Any], real: dict[str, Any], warn: int, ref: date) -> dict[str, Any]:
    """Échéance d'une vidéo qui revient : jours restants dans la fenêtre du mois (ou de l'événement) en cours.
    La vraie fin de diffusion reste prioritaire quand elle approche."""
    w = (p.get("recur") or {}).get("window")
    if not w or (real.get("days_left") is not None and real["days_left"] <= warn):
        return real
    period = "ce mois" if w["monthly"] else "pendant l'événement"
    if not w["active"]:
        nxt = date.fromisoformat(w["first"])
        lbl = f"Reprend le {nxt.strftime('%d/%m')} · {w['total']} j"
        return {**real, "level": "none", "label": lbl, "cycle": True, "cycle_left": w["total"], "real": real}
    left = w["left"] + (1 if w["today"] else 0)  # aujourd'hui compte encore
    if left == 0:
        lbl, lvl = f"Fenêtre terminée {period}", "none"
    elif left == 1 and w["today"]:
        lbl, lvl = f"Dernier jour {period}", "today"
    else:
        lbl, lvl = f"{left} j restants {period}", "warning" if left <= 2 else "ok"
    return {**real, "level": lvl, "label": lbl, "cycle": True, "cycle_left": left,
            "cycle_done": w["done"], "cycle_total": w["total"], "real": real}


def enrich_productions(conn: sqlite3.Connection, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    warn, crit, days = thresholds(conn)
    ids = [p["id"] for p in items]
    pls = placements_for(conn, ids)
    vos = voiceovers_for(conn, ids)
    ref = today()
    _recur_info(conn, items, ref)
    for p in items:
        p["alert"] = production_alert(p, days, ref)
        p["stage_label"] = config.STAGE_LABELS.get(p["stage"], p["stage"])
        p["voiceovers"] = vos.get(p["id"], [])
        p["vo_missing"] = [v["label"] for v in p["voiceovers"] if v["required"] and not v["recorded"]]
        p["placements"] = pls.get(p["id"], [])
        p["diffusion_status"] = diffusion_status(p, ref)
        p["diffusion_label"] = config.DIFFUSION_LABELS[p["diffusion_status"]]
        p["expiry"] = expiry_info(p.get("end_date"), warn, crit, ref) if p.get("start_date") else expiry_info(None)
        if p.get("recur"):
            p["expiry"] = cycle_expiry(p, p["expiry"], warn, ref)
        p["issues"] = production_issues(p, p["placements"], ref)
        p["passages_per_day"] = sum(pl["passages_per_day"] for pl in p["placements"])
    return items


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


def voice_langs(conn: sqlite3.Connection, active_only: bool = True) -> list[dict[str, Any]]:
    return rows(conn.execute("SELECT code, name FROM ref_items WHERE kind = 'voice_langs'"
                             + (" AND active = 1" if active_only else "") + " ORDER BY sort_order, name"))


def voiceovers_for(conn: sqlite3.Connection, prod_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """Voix off par production : toutes les langues actives de la liste (Afar, Français, Arabe, Somali,
    Anglais… modifiable par l'administrateur), plus une langue désactivée si elle a déjà été cochée."""
    found: dict[tuple[int, str], dict[str, Any]] = {}
    if prod_ids:
        q = ",".join("?" * len(prod_ids))
        for r in conn.execute(f"SELECT * FROM production_voiceovers WHERE production_id IN ({q})", prod_ids):
            found[(r["production_id"], r["lang"])] = dict(r)
    langs = voice_langs(conn, active_only=False)
    active = {r["code"] for r in voice_langs(conn)}
    out: dict[int, list[dict[str, Any]]] = {}
    for pid in prod_ids:
        lst = []
        for lg in langs:
            f = found.get((pid, lg["code"]), {})
            if lg["code"] not in active and not (f.get("required") or f.get("recorded")):
                continue
            lst.append({"lang": lg["code"], "label": lg["name"], "required": bool(f.get("required")),
                        "recorded": bool(f.get("recorded")), "recorded_at": f.get("recorded_at"),
                        "recorded_by": f.get("recorded_by", "")})
        out[pid] = lst
    return out


def save_voiceovers(conn: sqlite3.Connection, prod_id: int, items: list[Any], by: str) -> list[str]:
    """Enregistre l'état des voix off ; renvoie la liste des changements (pour l'historique)."""
    current = {v["lang"]: v for v in voiceovers_for(conn, [prod_id])[prod_id]}
    changes: list[str] = []
    for it in items:
        if it.lang not in current:
            continue  # langue inconnue ou désactivée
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
        label = old["label"]
        if recorded and not old["recorded"]:
            changes.append(f"voix off {label} enregistrée")
        elif old["recorded"] and not recorded:
            changes.append(f"voix off {label} à refaire")
        elif required != old["required"]:
            changes.append(f"voix off {label} {'prévue' if required else 'retirée'}")
    return changes


# ---------------------------------------------------------------- Planning

def _prod_cells(conn: sqlite3.Connection, start: date, end: date, slots: list[dict[str, Any]], *,
                media: str | None = None, client_id: int | None = None, include_archived: bool = False,
                production_id: int | None = None
                ) -> tuple[list[dict[str, Any]], dict[tuple[str, int], list[dict[str, Any]]]]:
    """Calcule, à partir des productions programmées, ce qui passe chaque jour sur chaque écran."""
    sql = PRODUCTION_SELECT + " WHERE p.start_date IS NOT NULL AND p.start_date <= ? AND p.end_date >= ?"
    params: list[Any] = [end.isoformat(), start.isoformat()]
    if not include_archived:
        sql += " AND p.archived = 0"
    if media:
        sql += " AND p.media = ?"
        params.append(media)
    if client_id:
        sql += " AND p.client_id = ?"
        params.append(client_id)
    if production_id:
        sql += " AND p.id = ?"
        params.append(production_id)
    prods = enrich_productions(conn, rows(conn.execute(sql, params)))
    slot_ids = {s["id"] for s in slots}
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    wins = event_windows(conn, {p["recur_event_id"] for p in prods if p.get("recur_kind") == "EVENEMENT"
                                and p.get("recur_event_id")}, start, end)
    cells: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for pr in prods:
        p_start, p_end = parse_date(pr["start_date"]), parse_date(pr["end_date"])
        if not p_start or not p_end:
            continue
        for d in days:
            if not airs_on(pr, d, wins):
                continue
            st = diffusion_status(pr, d) if d < today() else pr["diffusion_status"]
            for pl in pr["placements"]:
                if pl["slot_id"] not in slot_ids:
                    continue
                cells[(d.isoformat(), pl["slot_id"])].append({
                    "production_id": pr["id"], "title": pr["title"], "reference": pr["reference"],
                    "client_id": pr["client_id"], "client_name": pr["client_name"],
                    "campaign_name": pr["campaign_name"] or "", "duration_sec": pr["duration_sec"],
                    "passages": pl["passages_per_day"], "status": st, "stage": pr["stage"],
                    "has_error": any(i["level"] == "error" for i in pr["issues"]),
                    "recur": bool(pr.get("recur_kind")),
                    "start_date": pr["start_date"], "end_date": pr["end_date"],
                })
    return prods, cells


def _write_log(conn: sqlite3.Connection, cells: dict[tuple[str, int], list[dict[str, Any]]],
               slots: dict[int, dict[str, Any]]) -> None:
    conn.executemany(
        "INSERT INTO diffusion_log(day, slot_id, slot_name, slot_media, slot_category, slot_start, slot_end, slot_order,"
        " capacity_sec, production_id, title, reference, client_id, client_name, campaign_name, duration_sec, passages, status)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(d, sid, slots[sid]["name"], slots[sid]["media"], slots[sid]["category"], slots[sid]["start_time"] or "",
          slots[sid]["end_time"] or "", slots[sid]["sort_order"], slots[sid]["capacity_sec"], it["production_id"], it["title"],
          it["reference"] or "", it["client_id"], it["client_name"], it["campaign_name"], it["duration_sec"],
          it["passages"], it["status"])
         for (d, sid), items in cells.items() for it in items])


def freeze_history(conn: sqlite3.Connection, upto: date | None = None) -> int:
    """Fige dans l'historique (diffusion_log) tous les jours passés pas encore figés.

    Appelé à chaque consultation du planning et avant toute modification d'une production ou d'un créneau :
    les jours passés gardent ainsi ce qui était programmé, même si la production est ensuite modifiée,
    archivé ou supprimé. Renvoie le nombre de jours figés."""
    upto = upto or today() - timedelta(days=1)
    first, last = (parse_date(x) for x in conn.execute("SELECT MIN(day), MAX(day) FROM diffusion_days").fetchone())
    oldest = parse_date(conn.execute("SELECT MIN(start_date) FROM productions").fetchone()[0])
    ranges: list[tuple[date, date, bool]] = []  # (début, fin, reconstitution)
    if last is None:
        # première fois : on reconstitue le passé à partir des productions existantes (archivées comprises)
        if oldest and oldest <= upto:
            ranges.append((oldest, upto, True))
    else:
        if oldest and oldest < first:  # production programmée après coup, antérieure à tout l'historique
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
            _, cells = _prod_cells(conn, cur, stop, all_slots, include_archived=backfill)
            _write_log(conn, cells, by_id)
            conn.executemany("INSERT OR IGNORE INTO diffusion_days(day) VALUES (?)",
                             [((cur + timedelta(days=i)).isoformat(),) for i in range((stop - cur).days + 1)])
            n += (stop - cur).days + 1
            cur = stop + timedelta(days=1)
    conn.commit()
    return n


def add_production_to_history(conn: sqlite3.Connection, prod_id: int) -> None:
    """Programmation saisie après coup avec des dates passées : on l'ajoute aux jours déjà figés."""
    first, last = (parse_date(x) for x in conn.execute("SELECT MIN(day), MAX(day) FROM diffusion_days").fetchone())
    pr = conn.execute("SELECT start_date FROM productions WHERE id = ?", (prod_id,)).fetchone()
    start = parse_date(pr[0]) if pr else None
    if not last or not start or start > last:
        return  # jours encore non figés : ils le seront au prochain passage de freeze_history
    all_slots = rows(conn.execute("SELECT * FROM slots"))
    start = max(start, first)
    conn.execute("DELETE FROM diffusion_log WHERE production_id = ? AND day BETWEEN ? AND ?",
                 (prod_id, start.isoformat(), last.isoformat()))
    _, cells = _prod_cells(conn, start, last, all_slots, production_id=prod_id, include_archived=True)
    _write_log(conn, cells, {s["id"]: s for s in all_slots})


def rebuild_history(conn: sqlite3.Connection, start: date, end: date) -> int:
    """Recalcule l'historique d'une période passée à partir des productions actuelles (correction d'erreur)."""
    end = min(end, today() - timedelta(days=1))
    if end < start:
        return 0
    freeze_history(conn)
    conn.execute("DELETE FROM diffusion_log WHERE day BETWEEN ? AND ?", (start.isoformat(), end.isoformat()))
    all_slots = rows(conn.execute("SELECT * FROM slots"))
    cur, n = start, 0
    while cur <= end:
        stop = min(cur + timedelta(days=91), end)
        _, cells = _prod_cells(conn, cur, stop, all_slots, include_archived=True)
        _write_log(conn, cells, {s["id"]: s for s in all_slots})
        conn.executemany("INSERT OR IGNORE INTO diffusion_days(day) VALUES (?)",
                         [((cur + timedelta(days=i)).isoformat(),) for i in range((stop - cur).days + 1)])
        n += (stop - cur).days + 1
        cur = stop + timedelta(days=1)
    conn.commit()
    return n


def production_history(conn: sqlite3.Connection, prod_id: int) -> dict[str, Any]:
    r = conn.execute("SELECT COUNT(DISTINCT day), COALESCE(SUM(passages), 0), MIN(day), MAX(day)"
                     " FROM diffusion_log WHERE production_id = ?", (prod_id,)).fetchone()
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
    slots = rows(conn.execute(slot_sql + " ORDER BY " + SLOT_ORDER, params))
    sup_order = {r[0]: r[1] for r in conn.execute("SELECT code, sort_order FROM ref_items WHERE kind = 'supports'")}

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
                "production_id": h["production_id"], "title": h["title"], "reference": h["reference"],
                "client_name": h["client_name"], "duration_sec": h["duration_sec"], "passages": h["passages"],
                "status": "HISTORIQUE", "has_error": False, "history": True})
            cap[(h["day"], h["slot_id"])] = h["capacity_sec"]
        slots.sort(key=lambda s: (sup_order.get(s["media"], 999), s["sort_order"], s["start_time"] or ""))
    frozen_set = set(frozen)

    # 2) aujourd'hui et la suite (ou jours passés pas encore figés) : calcul en direct
    live_start = start
    while live_start <= end and live_start.isoformat() in frozen_set:
        live_start += timedelta(days=1)
    prods: list[dict[str, Any]] = []
    if live_start <= end:
        prods, live = _prod_cells(conn, live_start, end, [s for s in slots if not s.get("history_only")],
                                  media=media, client_id=client_id)
        for k, items in live.items():
            if k[0] not in frozen_set:
                cells[k].extend(items)

    # dates de diffusion (début / sortie d'antenne) des productions de l'historique, pour le récapitulatif
    missing = {i["production_id"] for items in cells.values() for i in items if "end_date" not in i}
    if missing:
        ph = ",".join("?" * len(missing))
        dates = {r[0]: (r[1], r[2]) for r in conn.execute(
            f"SELECT id, start_date, end_date FROM productions WHERE id IN ({ph})", list(missing))}
        for items in cells.values():
            for i in items:
                if "end_date" not in i:
                    i["start_date"], i["end_date"] = dates.get(i["production_id"], (None, None))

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

    issues_list = [
        {"production_id": p["id"], "title": p["title"], "client_name": p["client_name"], **i}
        for p in prods for i in p["issues"]
    ]
    return {
        "start": start.isoformat(), "end": end.isoformat(), "today": ref.isoformat(),
        "days": days, "history_days": sorted(frozen_set),
        "slots": slots, "entries": entries,
        "overloads": overloads, "issues": issues_list,
        "events": events.day_markers(conn, start, end),
        "hijri": {d: events.hijri_label(date.fromisoformat(d)) for d in days},
    }
