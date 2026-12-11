"""Événements annuels du planning : dates fixes et fêtes du calendrier hégirien (Ramadan, Aïd…).

Les dates hégiriennes sont calculées avec le calendrier hégirien arithmétique (tabulaire, cycle de 30 ans).
Le début réel d'un mois dépend de l'observation du croissant lunaire et peut différer d'un jour ou deux :
l'administrateur corrige alors la date de l'année concernée (table event_overrides)."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from . import config
from .db import rows

_ORD_OFFSET = 1721425  # jour julien du 31/12/0000 (calendrier grégorien proleptique)
_HIJRI_EPOCH = 1948439  # jour julien du 15/07/622 (julien) : veille du 1er Mouharram an 1


def hijri_to_date(year: int, month: int, day: int) -> date:
    """Date grégorienne d'une date hégirienne (calendrier tabulaire)."""
    jd = (day + int(29.5 * (month - 1) + 0.99999) + (year - 1) * 354 + (3 + 11 * year) // 30 + _HIJRI_EPOCH)
    return date.fromordinal(jd - _ORD_OFFSET)


def date_to_hijri(d: date) -> tuple[int, int, int]:
    jd = d.toordinal() + _ORD_OFFSET
    year = (30 * (jd - _HIJRI_EPOCH) + 10646) // 10631
    while hijri_to_date(year, 1, 1) > d:
        year -= 1
    while hijri_to_date(year + 1, 1, 1) <= d:
        year += 1
    month = 1
    while month < 12 and hijri_to_date(year, month + 1, 1) <= d:
        month += 1
    day = (d - hijri_to_date(year, month, 1)).days + 1
    return year, month, day


def _occurrences(ev: dict[str, Any], start: date, end: date, overrides: dict[tuple[int, int], dict[str, Any]]
                 ) -> list[dict[str, Any]]:
    """Occurrences d'un événement qui touchent la période [start, end]."""
    out: list[dict[str, Any]] = []
    span = max(1, ev["duration_days"]) - 1
    if ev["kind"] == "FIXE":
        keys = range(start.year - 1, end.year + 1)
    else:
        keys = range(date_to_hijri(start - timedelta(days=400))[0], date_to_hijri(end)[0] + 2)
    for occ_year in keys:
        try:
            computed = (date(occ_year, ev["month"], ev["day"]) if ev["kind"] == "FIXE"
                        else hijri_to_date(occ_year, ev["month"], ev["day"]))
        except ValueError:  # 29 février d'une année non bissextile
            computed = date(occ_year, ev["month"], 28)
        ov = overrides.get((ev["id"], occ_year))
        first = date.fromisoformat(ov["start_date"]) if ov else computed
        last = first + timedelta(days=span)
        if last < start or first > end:
            continue
        out.append({
            "event_id": ev["id"], "name": ev["name"], "kind": ev["kind"], "color": ev["color"],
            "occ_year": occ_year, "start": first.isoformat(), "end": last.isoformat(),
            "computed": computed.isoformat(), "corrected": bool(ov), "override_note": ov["note"] if ov else "",
            "notice_days": ev["notice_days"], "notes": ev["notes"],
            "label": f"{ev['name']} {occ_year}" + (" H" if ev["kind"] == "HIJRI" else ""),
        })
    return out


def occurrences(conn: sqlite3.Connection, start: date, end: date, include_inactive: bool = False
                ) -> list[dict[str, Any]]:
    evs = rows(conn.execute("SELECT * FROM annual_events" + ("" if include_inactive else " WHERE active = 1")))
    ovs = {(r["event_id"], r["occ_year"]): r for r in rows(conn.execute("SELECT * FROM event_overrides"))}
    out = [o for ev in evs for o in _occurrences(ev, start, end, ovs)]
    return sorted(out, key=lambda o: (o["start"], o["name"]))


def day_markers(conn: sqlite3.Connection, start: date, end: date) -> dict[str, list[dict[str, Any]]]:
    """Pour le planning : événements de chaque jour de la période."""
    marks: dict[str, list[dict[str, Any]]] = {}
    for o in occurrences(conn, start, end):
        d, last = date.fromisoformat(o["start"]), date.fromisoformat(o["end"])
        n = (last - d).days + 1
        i = 0
        while d <= last:
            if start <= d <= end:
                marks.setdefault(d.isoformat(), []).append(
                    {"event_id": o["event_id"], "name": o["name"], "color": o["color"],
                     "day": i + 1, "days": n, "first": i == 0})
            d += timedelta(days=1)
            i += 1
    return marks


def notifications(conn: sqlite3.Connection, ref: date | None = None) -> list[dict[str, Any]]:
    """Événements à venir dans leur délai de préavis (1 ou 2 mois…) et événements en cours."""
    ref = ref or date.today()
    out = []
    for o in occurrences(conn, ref, ref + timedelta(days=400)):
        first, last = date.fromisoformat(o["start"]), date.fromisoformat(o["end"])
        days = (first - ref).days
        if first <= ref <= last:
            o.update(level="now", days_left=0, message=f"En cours jusqu'au {last.strftime('%d/%m/%Y')}")
        elif 0 < days <= o["notice_days"]:
            o.update(level="soon" if days <= 30 else "notice", days_left=days,
                     message=f"Dans {days} j — le {first.strftime('%d/%m/%Y')}"
                             + (" (date estimée, à confirmer)" if o["kind"] == "HIJRI" and not o["corrected"] else ""))
        else:
            continue
        out.append(o)
    return sorted(out, key=lambda o: o["days_left"])


def hijri_label(d: date) -> str:
    y, m, dd = date_to_hijri(d)
    return f"{dd} {config.HIJRI_MONTHS[m - 1]} {y}"
