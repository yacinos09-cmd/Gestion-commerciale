"""Compte rendu PDF d'une réunion (ReportLab) : date, présents, absents et déroulé des échanges."""
from __future__ import annotations

import base64
import io
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

from . import config

BLUE, RED, GREEN = colors.HexColor("#3b7dc4"), colors.HexColor("#d0312d"), colors.HexColor("#2e7d3e")
INK, MUTED, LINE, SOFT = colors.HexColor("#0f172a"), colors.HexColor("#64748b"), colors.HexColor("#cbd5e1"), colors.HexColor("#f1f5f9")
DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]

# Polices avec accents et caractères non latins : celles du système (Windows, macOS, Linux), sinon Helvetica
FONT_CANDIDATES = [
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
]
_FONTS: tuple[str, str, bool] | None = None


def fonts() -> tuple[str, str, bool]:
    """(police normale, police grasse, unicode complet ?)"""
    global _FONTS
    if _FONTS is None:
        _FONTS = ("Helvetica", "Helvetica-Bold", False)
        for reg, bold in FONT_CANDIDATES:
            if Path(reg).exists() and Path(bold).exists():
                try:
                    pdfmetrics.registerFont(TTFont("STC", reg))
                    pdfmetrics.registerFont(TTFont("STC-Bold", bold))
                    _FONTS = ("STC", "STC-Bold", True)
                    break
                except Exception:
                    continue
    return _FONTS


def logo_bytes() -> bytes | None:
    """Le logo est un SVG contenant l'image JPEG en base64 (un seul fichier pour l'interface et les PDF)."""
    try:
        txt = (config.STATIC_DIR / "logo.svg").read_text(encoding="utf-8")
        m = re.search(r"base64,([A-Za-z0-9+/=\s]+)", txt)
        return base64.b64decode(re.sub(r"\s", "", m.group(1))) if m else None
    except (OSError, ValueError):
        return None


def _txt(s: str, unicode_ok: bool) -> str:
    s = escape(s or "").replace("\n", "<br/>")
    return s if unicode_ok else s.encode("cp1252", "replace").decode("cp1252")


def long_date(dt: datetime) -> str:
    return f"{DAYS[dt.weekday()].capitalize()} {dt.day} {MONTHS[dt.month - 1]} {dt.year}"


def _size(n: int | None) -> str:
    if not n:
        return ""
    return f"{n / 1024 / 1024:.1f} Mo" if n >= 1024 * 1024 else f"{max(1, round(n / 1024))} Ko"


def render_minutes(path: Path, m: dict[str, Any], messages: list[dict[str, Any]], station: str = "") -> Path:
    reg, bold, uni = fonts()
    T = lambda s: _txt(s, uni)  # noqa: E731
    st = {
        "title": ParagraphStyle("t", fontName=bold, fontSize=20, leading=24, textColor=INK, spaceAfter=2),
        "sub": ParagraphStyle("s", fontName=reg, fontSize=11.5, leading=15, textColor=MUTED),
        "h2": ParagraphStyle("h2", fontName=bold, fontSize=12.5, leading=16, textColor=INK, spaceBefore=12, spaceAfter=6),
        "cell": ParagraphStyle("c", fontName=reg, fontSize=9.5, leading=12.5, textColor=INK),
        "cellb": ParagraphStyle("cb", fontName=bold, fontSize=9.5, leading=12.5, textColor=INK),
        "muted": ParagraphStyle("m", fontName=reg, fontSize=9, leading=12, textColor=MUTED),
        "sys": ParagraphStyle("sy", fontName=reg, fontSize=8.8, leading=11.5, textColor=MUTED),
        "right": ParagraphStyle("r", fontName=reg, fontSize=9, leading=12, textColor=MUTED, alignment=TA_RIGHT),
        "brand": ParagraphStyle("b", fontName=bold, fontSize=11, leading=14, textColor=INK, alignment=TA_RIGHT),
    }
    start = datetime.fromisoformat(m["started_at"])
    end = datetime.fromisoformat(m["ended_at"]) if m.get("ended_at") else None
    real_min = max(1, round((end - start).total_seconds() / 60)) if end else None
    present = [x for x in m["members"] if x["joined_at"]]
    absent = [x for x in m["members"] if not x["joined_at"]]
    story: list[Any] = []

    # En-tête : logo + identité
    lg = logo_bytes()
    logo = Image(io.BytesIO(lg), width=38 * mm, height=38 * mm * 118 / 240) if lg else Paragraph("<b>STC</b>", st["title"])
    head = Table([[logo, [Paragraph(T(station or ""), st["brand"]),
                          Paragraph(T("STC 3.0 — Service Technico-Commercial"), st["right"])]]],
                 colWidths=[60 * mm, None])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(head)
    bar = Table([["", "", ""]], colWidths=["33.3%", "33.3%", "33.4%"], rowHeights=[2.2 * mm])
    bar.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), BLUE), ("BACKGROUND", (1, 0), (1, 0), RED),
                             ("BACKGROUND", (2, 0), (2, 0), GREEN)]))
    story += [Spacer(1, 3 * mm), bar, Spacer(1, 6 * mm)]

    story.append(Paragraph(T(m.get("title") or config.MEETING_TITLE), st["title"]))
    story.append(Paragraph(T(f"{long_date(start)} — de {start.strftime('%H:%M')} à {end.strftime('%H:%M') if end else '…'}"), st["sub"]))
    story.append(Spacer(1, 5 * mm))

    info = [
        ("Date", long_date(start)),
        ("Horaire", f"{start.strftime('%H:%M')} → {end.strftime('%H:%M') if end else 'en cours'}"),
        ("Durée", f"{real_min} min (prévue : {m['duration_min']} min)" if real_min else f"prévue : {m['duration_min']} min"),
        ("Organisée par", m.get("organizer") or "—"),
        ("Clôture", "Durée écoulée" if m.get("ended_by") == "durée écoulée" else (f"Par {m['ended_by']}" if m.get("ended_by") else "—")),
        ("Participants", f"{len(present)} présent(s) sur {len(m['members'])} invité(s)"),
    ]
    if m.get("agenda"):
        info.append(("Ordre du jour", m["agenda"]))
    t = Table([[Paragraph(T(k), st["cellb"]), Paragraph(T(v), st["cell"])] for k, v in info], colWidths=[38 * mm, None])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, -1), SOFT), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story.append(t)

    # Présents
    story.append(Paragraph(T(f"Personnes présentes ({len(present)})"), st["h2"]))
    rows = [[Paragraph(T("Nom"), st["cellb"]), Paragraph(T("Fonction"), st["cellb"]), Paragraph(T("Arrivée"), st["cellb"])]]
    for x in present:
        rows.append([Paragraph(T(x["name"]), st["cell"]), Paragraph(T(x.get("job_title") or "—"), st["cell"]),
                     Paragraph(T(x["joined_at"][11:16]), st["cell"])])
    if not present:
        rows.append([Paragraph(T("Aucun participant"), st["muted"]), "", ""])
    pt = Table(rows, colWidths=[70 * mm, 70 * mm, None], repeatRows=1)
    pt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
                            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                            ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(pt)
    if absent:
        story.append(Spacer(1, 2 * mm))
        story.append(Paragraph(T(f"Absents ({len(absent)}) : " + ", ".join(x["name"] for x in absent)), st["muted"]))

    # Déroulé
    story.append(Paragraph(T("Déroulé des échanges"), st["h2"]))
    rows = [[Paragraph(T("Heure"), st["cellb"]), Paragraph(T("Participant"), st["cellb"]), Paragraph(T("Message"), st["cellb"])]]
    sys_rows = []
    for msg in messages:
        hour = msg["created_at"][11:16]
        if msg["kind"] == "system":
            rows.append([Paragraph(T(hour), st["sys"]), Paragraph(T("—"), st["sys"]), Paragraph(f"<i>{T(msg['body'])}</i>", st["sys"])])
            sys_rows.append(len(rows) - 1)
            continue
        body = T(msg["body"])
        if msg.get("has_file"):
            body += ("<br/>" if body else "") + f"<font color='#2563eb'>{T('Pièce jointe : ' + (msg['file_name'] or ''))}</font>" \
                    + f" <font color='#64748b'>({_size(msg.get('file_size'))})</font>"
        rows.append([Paragraph(T(hour), st["cell"]), Paragraph(f"<font color='{msg['color']}'>■</font> {T(msg['sender'])}"
                                                               if uni else T(msg["sender"]), st["cellb"]), Paragraph(body, st["cell"])])
    if len(rows) == 1:
        rows.append([Paragraph("", st["cell"]), Paragraph("", st["cell"]), Paragraph(T("Aucun message échangé"), st["muted"])])
    dt = Table(rows, colWidths=[16 * mm, 42 * mm, None], repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")), ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
             ("BOX", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
    style += [("BACKGROUND", (0, r), (-1, r), colors.HexColor("#f8fafc")) for r in sys_rows]
    dt.setStyle(TableStyle(style))
    story.append(dt)
    story.append(Spacer(1, 8 * mm))
    story.append(KeepTogether([Paragraph(T(f"Compte rendu établi automatiquement par STC 3.0 le {long_date(datetime.now()).lower()} "
                                           f"à {datetime.now().strftime('%H:%M')}."), st["muted"])]))

    def footer(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont(reg, 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(18 * mm, 10 * mm, f"{config.MEETING_TITLE} — {start.strftime('%d/%m/%Y')}" if uni
                          else f"Reunion du service commercial - {start.strftime('%d/%m/%Y')}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=14 * mm,
                            bottomMargin=18 * mm, title=f"{config.MEETING_TITLE} du {start.strftime('%d/%m/%Y')}",
                            author="STC 3.0", subject="Compte rendu de réunion")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return path
