"""Courrier papier arrivé : enregistrement, scans rangés par date, suivi du traitement."""
from __future__ import annotations

import re
import shutil
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from . import config, logic
from .db import get_db, one, rows
from .realtime import hub
from .schemas import MailIn, MailStageIn
from .security import ADMIN, ANY_ROLE, CAN_COURRIER, audit

router = APIRouter(prefix="/api/mails")

MAIL_SELECT = """
SELECT m.*, cl.name AS client_name, u.full_name AS assignee_name, u.username AS assignee_username,
       u.color AS assignee_color, ca.name AS campaign_name, pr.title AS production_title, pr.media AS production_media,
       cb.full_name AS created_by_name,
       (SELECT COUNT(*) FROM mail_files f WHERE f.mail_id = m.id) AS files_count
FROM mails m
LEFT JOIN clients cl ON cl.id = m.client_id
LEFT JOIN users u ON u.id = m.assignee_id
LEFT JOIN users cb ON cb.id = m.created_by
LEFT JOIN campaigns ca ON ca.id = m.campaign_id
LEFT JOIN productions pr ON pr.id = m.production_id
"""

MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
        ".heic": "image/heic", ".heif": "image/heif", ".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8"}


# ------------------------------------------------------------------ utilitaires

def _who(user: dict) -> str:
    return user.get("full_name") or user["username"]


def mail_alert(m: dict[str, Any], ref: Optional[date] = None) -> dict[str, Any]:
    ref = ref or logic.today()
    idx = config.MAIL_STAGES.index(m["stage"]) if m.get("stage") in config.MAIL_STAGES else 0
    progress = round(idx / (len(config.MAIL_STAGES) - 1) * 100)
    if m.get("stage") == "TRAITE":
        return {"progress": 100, "level": "done", "label": "Traité"}
    due = logic.parse_date(m.get("due_date"))
    if not due:
        return {"progress": progress, "level": "none", "label": "Sans échéance"}
    d = (due - ref).days
    if d < 0:
        return {"progress": progress, "level": "late", "label": f"En retard de {-d} j"}
    if d == 0:
        return {"progress": progress, "level": "today", "label": "À traiter aujourd'hui"}
    if d <= 2:
        return {"progress": progress, "level": "soon", "label": f"Échéance dans {d} j"}
    return {"progress": progress, "level": "ok", "label": f"Échéance le {due.strftime('%d/%m')}"}


def _enrich(m: dict[str, Any]) -> dict[str, Any]:
    m["alert"] = mail_alert(m)
    m["stage_label"] = config.MAIL_STAGE_LABELS.get(m["stage"], m["stage"])
    m["assignee"] = m.get("assignee_name") or m.get("assignee_username")
    m["target"] = m.get("client_name") or m.get("sender") or "—"
    return m


def _get(conn: sqlite3.Connection, mail_id: int) -> dict[str, Any]:
    m = one(conn, MAIL_SELECT + " WHERE m.id = ?", (mail_id,))
    if not m:
        raise HTTPException(404, "Courrier introuvable")
    return _enrich(m)


def _folder_for(received: str, reference: str) -> str:
    """Chemin relatif du dossier : AAAA/MM/JJ/REFERENCE."""
    y, mth, d = received[:10].split("-")
    return f"{y}/{mth}/{d}/{reference}"


def _abs(rel: str) -> Path:
    path = (config.MAIL_DIR / rel).resolve()
    if config.MAIL_DIR.resolve() not in path.parents and path != config.MAIL_DIR.resolve():
        raise HTTPException(400, "Chemin de fichier invalide")
    return path


def _next_reference(conn: sqlite3.Connection, received: str) -> str:
    year = received[:4]
    r = conn.execute("SELECT MAX(CAST(substr(reference, 9) AS INTEGER)) FROM mails WHERE reference LIKE ?",
                     (f"CR-{year}-%",)).fetchone()[0]
    return f"CR-{year}-{(r or 0) + 1:04d}"


def _write_text(conn: sqlite3.Connection, m: dict[str, Any]) -> None:
    """Pour un courrier saisi en texte, garde une copie .txt dans son dossier."""
    folder = _abs(m["folder"])
    folder.mkdir(parents=True, exist_ok=True)
    txt = folder / "texte-du-courrier.txt"
    header = (f"Courrier {m['reference']} — reçu le {m['received_date']}\n"
              f"Expéditeur : {m.get('sender') or '—'}\nObjet : {m['subject']}\n\n")
    txt.write_text(header + (m.get("text_content") or ""), encoding="utf-8")
    rel = f"{m['folder']}/{txt.name}"
    if not one(conn, "SELECT id FROM mail_files WHERE mail_id = ? AND path = ?", (m["id"], rel)):
        conn.execute("INSERT INTO mail_files(mail_id, path, original_name, mime, size, uploaded_by) VALUES (?,?,?,?,?,?)",
                     (m["id"], rel, txt.name, MIME[".txt"], txt.stat().st_size, "texte collé"))
    else:
        conn.execute("UPDATE mail_files SET size = ? WHERE mail_id = ? AND path = ?", (txt.stat().st_size, m["id"], rel))


def _validate_links(conn: sqlite3.Connection, data: MailIn) -> None:
    """Contrôle et complète client / campagne / production pour qu'ils soient cohérents."""
    if data.client_id and not one(conn, "SELECT id FROM clients WHERE id = ?", (data.client_id,)):
        raise HTTPException(422, "Client inexistant")
    if data.production_id:
        pr = one(conn, "SELECT campaign_id, client_id FROM productions WHERE id = ?", (data.production_id,))
        if not pr:
            raise HTTPException(422, "Production inexistante")
        if data.campaign_id and pr["campaign_id"] and data.campaign_id != pr["campaign_id"]:
            raise HTTPException(422, "Cette production n'appartient pas à la campagne choisie")
        if data.client_id and data.client_id != pr["client_id"]:
            raise HTTPException(422, "Cette production appartient à un autre client")
        data.campaign_id = data.campaign_id or pr["campaign_id"]
        data.client_id = pr["client_id"]
    if data.campaign_id:
        ca = one(conn, "SELECT client_id FROM campaigns WHERE id = ?", (data.campaign_id,))
        if not ca:
            raise HTTPException(422, "Campagne inexistante")
        if data.client_id and data.client_id != ca["client_id"]:
            raise HTTPException(422, "La campagne choisie appartient à un autre client")
        data.client_id = ca["client_id"]
    if data.assignee_id:
        u = one(conn, "SELECT active FROM users WHERE id = ?", (data.assignee_id,))
        if not u or not u["active"]:
            raise HTTPException(422, "La personne chargée du suivi est inconnue ou désactivée")


def _history(conn: sqlite3.Connection, mail_id: int, user: dict, from_stage: Optional[str], to_stage: str,
             comment: str) -> None:
    conn.execute("INSERT INTO mail_history(mail_id, user_id, from_stage, to_stage, comment) VALUES (?,?,?,?,?)",
                 (mail_id, user["id"], from_stage, to_stage, comment))


def _done(conn: sqlite3.Connection, user: dict, action: str, m: dict[str, Any], details: str = "",
          assigned: bool = False) -> None:
    audit(conn, user, action, "courrier", m["id"], f"{m['reference']} {details}".strip())
    conn.commit()
    extra = {"mail_id": m["id"], "reference": m["reference"], "subject": m["subject"]}
    if assigned and m.get("assignee_id"):
        extra["assigned_to"] = m["assignee_id"]
    hub.notify("mails", _who(user), extra)


# ------------------------------------------------------------------ lecture / recherche

@router.get("")
def list_mails(q: str = "", start: Optional[date] = None, end: Optional[date] = None,
               client_id: Optional[int] = None, assignee_id: Optional[int] = None, stage: Optional[str] = None,
               campaign_id: Optional[int] = None, production_id: Optional[int] = None, status: str = "",
               archived: str = "false", limit: int = 300, user: dict = Depends(ANY_ROLE),
               conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Recherche : texte libre (référence, expéditeur, objet, description, notes, texte, client), dates, client,
    personne en charge, étape, campagne, production. status = « ouverts » | « mes » | « retard ».
    archived = « false » (courrier en cours), « true » (archives) ou « all » (tout l'historique)."""
    sql = MAIL_SELECT + " WHERE 1 = 1"
    params: list[Any] = []
    if archived.lower() in ("true", "1"):
        sql += " AND m.archived = 1"
    elif archived.lower() != "all":
        sql += " AND m.archived = 0"
    if q.strip():
        like = f"%{q.strip()}%"
        sql += (" AND (m.reference LIKE ? OR m.sender LIKE ? OR m.subject LIKE ? OR m.description LIKE ?"
                " OR m.notes LIKE ? OR m.text_content LIKE ? OR cl.name LIKE ?)")
        params += [like] * 7
    for col, val in (("m.received_date >=", start), ("m.received_date <=", end)):
        if val:
            sql += f" AND {col} ?"
            params.append(val.isoformat())
    for col, val in (("m.client_id", client_id), ("m.assignee_id", assignee_id),
                     ("m.campaign_id", campaign_id), ("m.production_id", production_id)):
        if val:
            sql += f" AND {col} = ?"
            params.append(val)
    if stage in config.MAIL_STAGES:
        sql += " AND m.stage = ?"
        params.append(stage)
    if status in ("ouverts", "mes", "retard"):
        sql += " AND m.stage != 'TRAITE'"
    if status == "mes":
        sql += " AND m.assignee_id = ?"
        params.append(user["id"])
    if status == "retard":
        sql += " AND m.due_date IS NOT NULL AND m.due_date < ?"
        params.append(logic.today().isoformat())
    total = conn.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0]
    items = rows(conn.execute(sql + " ORDER BY m.received_date DESC, m.id DESC LIMIT ?",
                              params + [min(max(limit, 1), 1000)]))
    return {"total": total, "items": [_enrich(m) for m in items]}


@router.get("/people")
def people(_: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    """Personnes actives pouvant suivre un courrier."""
    return rows(conn.execute("SELECT id, username, full_name, role, color FROM users WHERE active = 1"
                             " ORDER BY full_name COLLATE NOCASE, username"))


@router.get("/summary")
def summary(user: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    today = logic.today().isoformat()
    r = conn.execute(
        "SELECT SUM(stage != 'TRAITE'), SUM(stage != 'TRAITE' AND assignee_id = ?),"
        " SUM(stage != 'TRAITE' AND due_date IS NOT NULL AND due_date < ?), SUM(stage = 'RECU'),"
        " SUM(received_date = ?) FROM mails WHERE archived = 0", (user["id"], today, today)).fetchone()
    a = conn.execute("SELECT COUNT(*), SUM(stage = 'TRAITE') FROM mails WHERE archived = 1").fetchone()
    t = conn.execute("SELECT COUNT(*) FROM mails WHERE archived = 0 AND stage = 'TRAITE'").fetchone()[0]
    return {"open": r[0] or 0, "mine": r[1] or 0, "late": r[2] or 0, "unassigned": r[3] or 0, "today": r[4] or 0,
            "archived": a[0] or 0, "treated_not_archived": t or 0}


# ------------------------------------------------------------------ dossier courrier (fichiers du serveur)

def _visible(rel: str, user: dict) -> bool:
    return not rel.startswith("_corbeille") or user["role"] == "admin"


def _norm(path: str) -> str:
    """Chemin relatif normalisé à l'intérieur du dossier courrier (refuse toute sortie du dossier)."""
    rel = path.strip().strip("/")
    if not rel:
        return ""
    return _abs(rel).relative_to(config.MAIL_DIR.resolve()).as_posix()


@router.get("/browse")
def browse(path: str = "", user: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Parcours du dossier courrier du serveur : années → mois → jours → courriers → fichiers."""
    rel = _norm(path)
    if not _visible(rel, user):
        raise HTTPException(403, "Corbeille réservée à l'administrateur")
    base = _abs(rel) if rel else config.MAIL_DIR.resolve()
    if not base.exists() or not base.is_dir():
        raise HTTPException(404, "Dossier introuvable")
    # fiches courrier par dossier (pour afficher référence / objet / état d'archivage)
    by_folder = {m["folder"]: m for m in rows(conn.execute(
        "SELECT m.id, m.reference, m.subject, m.sender, m.archived, m.stage, m.folder, cl.name AS client_name"
        " FROM mails m LEFT JOIN clients cl ON cl.id = m.client_id WHERE m.folder LIKE ?", (f"{rel}%",)))}
    folders, files = [], []
    depth = len(rel.split("/")) if rel else 0
    # années, mois et jours : du plus récent au plus ancien ; courriers et fichiers : dans l'ordre
    children = sorted(base.iterdir(), key=lambda p: p.name, reverse=depth < 3)
    children.sort(key=lambda p: p.name.startswith("_"))
    for child in children:
        crel = f"{rel}/{child.name}" if rel else child.name
        if child.name.startswith(".") or not _visible(crel, user):
            continue
        if child.is_dir():
            n_mails = sum(1 for f in by_folder if f == crel or f.startswith(crel + "/"))
            n_files = sum(1 for p in child.rglob("*") if p.is_file())
            folders.append({"name": child.name, "path": crel, "mails": n_mails, "files": n_files,
                            "mail": by_folder.get(crel)})
        else:
            st = child.stat()
            files.append({"name": child.name, "path": crel, "size": st.st_size,
                          "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                          "mime": MIME.get(child.suffix.lower(), "")})
    crumbs = []
    acc = ""
    for part in [p for p in rel.split("/") if p]:
        acc = f"{acc}/{part}" if acc else part
        crumbs.append({"name": part, "path": acc})
    return {"path": rel, "crumbs": crumbs, "folders": folders, "files": files, "mail": by_folder.get(rel),
            "server_path": str(base)}


@router.get("/raw")
def raw_file(path: str, download: bool = False, user: dict = Depends(ANY_ROLE)) -> FileResponse:
    """Ouvre un fichier du dossier courrier par son chemin (lecture seule, sans sortir du dossier)."""
    rel = _norm(path)
    if not rel or not _visible(rel, user):
        raise HTTPException(403, "Accès refusé")
    p = _abs(rel)
    if not p.is_file():
        raise HTTPException(404, "Fichier introuvable")
    return FileResponse(p, media_type=MIME.get(p.suffix.lower()) or None, filename=p.name,
                        content_disposition_type="attachment" if download else "inline")


@router.post("/archive-treated")
def archive_treated(before: Optional[date] = None, user: dict = Depends(CAN_COURRIER),
                    conn: sqlite3.Connection = Depends(get_db)) -> dict[str, int]:
    """Classe aux archives tous les courriers « traités » (reçus avant une date, si précisée)."""
    sql = "SELECT id FROM mails WHERE archived = 0 AND stage = 'TRAITE'"
    params: list[Any] = []
    if before:
        sql += " AND received_date < ?"
        params.append(before.isoformat())
    ids = [r[0] for r in conn.execute(sql, params)]
    for mid in ids:
        _set_archived(conn, mid, True, user)
    if ids:
        audit(conn, user, "archivage groupé", "courrier", None, f"{len(ids)} courrier(s) traité(s)")
        conn.commit()
        hub.notify("mails", _who(user))
    return {"archived": len(ids)}


@router.get("/files/{file_id}")
def get_file(file_id: int, download: bool = False, _: dict = Depends(ANY_ROLE),
             conn: sqlite3.Connection = Depends(get_db)) -> FileResponse:
    f = one(conn, "SELECT * FROM mail_files WHERE id = ?", (file_id,))
    if not f:
        raise HTTPException(404, "Fichier introuvable")
    path = _abs(f["path"])
    if not path.exists():
        raise HTTPException(404, "Fichier absent du dossier courrier du serveur")
    return FileResponse(path, media_type=f["mime"] or None, filename=f["original_name"] or path.name,
                        content_disposition_type="attachment" if download else "inline")


@router.get("/{mail_id}")
def get_mail(mail_id: int, _: dict = Depends(ANY_ROLE), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    m = _get(conn, mail_id)
    m["files"] = rows(conn.execute("SELECT * FROM mail_files WHERE mail_id = ? ORDER BY id", (mail_id,)))
    m["history"] = rows(conn.execute(
        "SELECT h.*, u.full_name, u.username FROM mail_history h LEFT JOIN users u ON u.id = h.user_id"
        " WHERE h.mail_id = ? ORDER BY h.id DESC", (mail_id,)))
    m["server_folder"] = str(config.MAIL_DIR / m["folder"])
    return m


# ------------------------------------------------------------------ écriture

@router.post("", status_code=201)
def create_mail(data: MailIn, user: dict = Depends(CAN_COURRIER), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    _validate_links(conn, data)
    received = data.received_date.isoformat()
    stage = "ATTRIBUE" if data.assignee_id else "RECU"
    for _ in range(5):  # référence unique, même si deux postes enregistrent en même temps
        ref = _next_reference(conn, received)
        try:
            cur = conn.execute(
                "INSERT INTO mails(reference, received_date, sender, client_id, subject, description, notes, source_type,"
                " text_content, priority, stage, assignee_id, due_date, campaign_id, production_id, folder, created_by)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ref, received, data.sender.strip(), data.client_id, data.subject.strip(), data.description, data.notes,
                 data.source_type, data.text_content if data.source_type == "TEXTE" else "", data.priority, stage,
                 data.assignee_id, data.due_date.isoformat() if data.due_date else None, data.campaign_id, data.production_id,
                 _folder_for(received, ref), user["id"]))
            break
        except sqlite3.IntegrityError:
            continue
    else:
        raise HTTPException(409, "Impossible d'attribuer une référence, réessayez")
    mail_id = cur.lastrowid
    _history(conn, mail_id, user, None, "RECU", "Courrier enregistré" + (" (texte collé)" if data.source_type == "TEXTE" else ""))
    if stage == "ATTRIBUE":
        assignee = one(conn, "SELECT full_name, username FROM users WHERE id = ?", (data.assignee_id,)) or {}
        _history(conn, mail_id, user, "RECU", "ATTRIBUE", f"Suivi confié à {assignee.get('full_name') or assignee.get('username')}")
    m = _get(conn, mail_id)
    _abs(m["folder"]).mkdir(parents=True, exist_ok=True)
    if data.source_type == "TEXTE":
        _write_text(conn, m)
    _done(conn, user, "création", m, data.subject, assigned=bool(data.assignee_id))
    return get_mail(mail_id, user, conn)


@router.put("/{mail_id}")
def update_mail(mail_id: int, data: MailIn, user: dict = Depends(CAN_COURRIER),
                conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    old = _get(conn, mail_id)
    _validate_links(conn, data)
    received = data.received_date.isoformat()
    folder = old["folder"]
    if received != old["received_date"]:  # la date change : on déplace le dossier pour garder le rangement par date
        new_folder = _folder_for(received, old["reference"])
        src, dst = _abs(folder), _abs(new_folder)
        if src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
        conn.execute("UPDATE mail_files SET path = ? || substr(path, ?) WHERE mail_id = ?",
                     (new_folder, len(folder) + 1, mail_id))
        folder = new_folder
    stage = old["stage"]
    assigned = bool(data.assignee_id) and data.assignee_id != old["assignee_id"]
    if assigned and stage == "RECU":
        stage = "ATTRIBUE"
    conn.execute(
        "UPDATE mails SET received_date=?, sender=?, client_id=?, subject=?, description=?, notes=?, source_type=?,"
        " text_content=?, priority=?, stage=?, assignee_id=?, due_date=?, campaign_id=?, production_id=?, folder=?,"
        " updated_at=datetime('now','localtime') WHERE id=?",
        (received, data.sender.strip(), data.client_id, data.subject.strip(), data.description, data.notes,
         data.source_type, data.text_content if data.source_type == "TEXTE" else "", data.priority, stage,
         data.assignee_id, data.due_date.isoformat() if data.due_date else None, data.campaign_id, data.production_id,
         folder, mail_id))
    if assigned:
        a = one(conn, "SELECT full_name, username FROM users WHERE id = ?", (data.assignee_id,)) or {}
        _history(conn, mail_id, user, old["stage"], stage, f"Suivi confié à {a.get('full_name') or a.get('username')}")
    m = _get(conn, mail_id)
    if data.source_type == "TEXTE":
        _write_text(conn, m)
    _done(conn, user, "modification", m, data.subject, assigned=assigned)
    return get_mail(mail_id, user, conn)


@router.post("/{mail_id}/stage")
def set_stage(mail_id: int, data: MailStageIn, user: dict = Depends(CAN_COURRIER),
              conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    m = _get(conn, mail_id)
    if m["stage"] != data.stage or data.comment.strip():
        conn.execute("UPDATE mails SET stage = ?, updated_at = datetime('now','localtime') WHERE id = ?", (data.stage, mail_id))
        _history(conn, mail_id, user, m["stage"], data.stage, data.comment.strip())
        _done(conn, user, "étape", m, f"{config.MAIL_STAGE_LABELS[m['stage']]} → {config.MAIL_STAGE_LABELS[data.stage]}")
    return get_mail(mail_id, user, conn)


def _safe_name(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(name).stem)[:40].strip("-.") or "fichier"
    return stem


@router.post("/{mail_id}/files")
async def upload_files(mail_id: int, files: list[UploadFile] = File(...), user: dict = Depends(CAN_COURRIER),
                       conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Pages scannées (photos du téléphone) ou PDF, rangées dans courrier/AAAA/MM/JJ/REFERENCE/."""
    m = _get(conn, mail_id)
    folder = _abs(m["folder"])
    folder.mkdir(parents=True, exist_ok=True)
    n = conn.execute("SELECT COUNT(*) FROM mail_files WHERE mail_id = ? AND path NOT LIKE '%.txt'", (mail_id,)).fetchone()[0]
    saved = []
    limit = config.MAIL_MAX_FILE_MB * 1024 * 1024
    for up in files:
        ext = Path(up.filename or "").suffix.lower() or {"image/jpeg": ".jpg", "image/png": ".png",
                                                         "application/pdf": ".pdf"}.get(up.content_type or "", "")
        if ext not in config.MAIL_ALLOWED_EXT or ext == ".txt":
            raise HTTPException(422, f"Type de fichier refusé : {up.filename} (photos JPG/PNG/HEIC ou PDF)")
        n += 1
        name = f"page-{n:02d}{ext}" if ext != ".pdf" else f"document-{n:02d}-{_safe_name(up.filename or '')}.pdf"
        dest = folder / name
        size = 0
        with dest.open("wb") as out:
            while chunk := await up.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    out.close()
                    dest.unlink(missing_ok=True)
                    raise HTTPException(413, f"Fichier trop volumineux (maximum {config.MAIL_MAX_FILE_MB} Mo)")
                out.write(chunk)
        rel = f"{m['folder']}/{name}"
        conn.execute("INSERT INTO mail_files(mail_id, path, original_name, mime, size, uploaded_by) VALUES (?,?,?,?,?,?)",
                     (mail_id, rel, up.filename or name, MIME.get(ext, up.content_type or ""), size, _who(user)))
        saved.append(name)
    if saved:
        _history(conn, mail_id, user, m["stage"], m["stage"], f"{len(saved)} page(s) scannée(s) ajoutée(s)")
        _done(conn, user, "scan", m, ", ".join(saved))
    return get_mail(mail_id, user, conn)


@router.delete("/{mail_id}/files/{file_id}")
def delete_file(mail_id: int, file_id: int, user: dict = Depends(CAN_COURRIER),
                conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    m = _get(conn, mail_id)
    if user["role"] != "admin" and m["created_by"] != user["id"]:
        raise HTTPException(403, "Seul l'auteur de l'enregistrement ou un administrateur peut retirer un scan")
    f = one(conn, "SELECT * FROM mail_files WHERE id = ? AND mail_id = ?", (file_id, mail_id))
    if not f:
        raise HTTPException(404, "Fichier introuvable")
    _abs(f["path"]).unlink(missing_ok=True)
    conn.execute("DELETE FROM mail_files WHERE id = ?", (file_id,))
    _history(conn, mail_id, user, m["stage"], m["stage"], f"Scan retiré : {Path(f['path']).name}")
    _done(conn, user, "retrait scan", m, Path(f["path"]).name)
    return get_mail(mail_id, user, conn)


def _set_archived(conn: sqlite3.Connection, mail_id: int, archived: bool, user: dict) -> None:
    m = one(conn, "SELECT stage FROM mails WHERE id = ?", (mail_id,))
    if archived:
        conn.execute("UPDATE mails SET archived = 1, archived_at = datetime('now','localtime'), archived_by = ?"
                     " WHERE id = ?", (_who(user), mail_id))
    else:
        conn.execute("UPDATE mails SET archived = 0, archived_at = NULL, archived_by = '' WHERE id = ?", (mail_id,))
    _history(conn, mail_id, user, m["stage"], m["stage"],
             "Classé aux archives" if archived else "Sorti des archives (repris en traitement)")


@router.post("/{mail_id}/archive")
def archive_mail(mail_id: int, archived: bool = True, user: dict = Depends(CAN_COURRIER),
                 conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    """Archive / désarchive. Un courrier non traité ne peut être archivé que par un administrateur."""
    m = _get(conn, mail_id)
    if archived and m["stage"] != "TRAITE" and user["role"] != "admin":
        raise HTTPException(409, "Passez d'abord le courrier à l'étape « Traité » avant de l'archiver")
    if bool(m["archived"]) != archived:
        _set_archived(conn, mail_id, archived, user)
        _done(conn, user, "archivage" if archived else "désarchivage", m)
    return {"ok": True}


@router.delete("/{mail_id}")
def delete_mail(mail_id: int, user: dict = Depends(ADMIN), conn: sqlite3.Connection = Depends(get_db)) -> dict[str, bool]:
    """Supprime la fiche ; les scans sont déplacés dans courrier/_corbeille (jamais effacés)."""
    m = _get(conn, mail_id)
    src = _abs(m["folder"])
    if src.exists():
        trash = config.MAIL_DIR / "_corbeille" / f"{m['reference']}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
        trash.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(trash))
    conn.execute("DELETE FROM mails WHERE id = ?", (mail_id,))
    _done(conn, user, "suppression", m)
    return {"ok": True}
