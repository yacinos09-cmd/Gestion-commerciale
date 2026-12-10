"""Tests de l'API : authentification, droits, règles métier et planning."""
from __future__ import annotations

import os
import tempfile
from datetime import date, timedelta

import pytest

_tmp = tempfile.mkdtemp(prefix="regie-test-")
os.environ["REGIE_DATA_DIR"] = _tmp

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def d(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def admin(client):
    return login(client, "admin", "admin")


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/").status_code == 200


def test_auth_required(client):
    assert client.get("/api/dashboard").status_code == 401
    r = client.post("/api/auth/login", json={"username": "admin", "password": "faux"})
    assert r.status_code == 401


def test_default_slots(client, admin):
    slots = client.get("/api/slots", headers=admin).json()
    cats = {s["category"] for s in slots}
    assert {"AVANT_JT", "APRES_JT", "PROGRAMME", "RADIO"} <= cats


def test_rbac(client, admin):
    for u, role in (("com1", "commercial"), ("prod1", "production"), ("dir1", "lecture")):
        r = client.post("/api/users", headers=admin,
                        json={"username": u, "full_name": u, "role": role, "password": "secret1"})
        assert r.status_code == 201, r.text
    com, prod, lect = login(client, "com1", "secret1"), login(client, "prod1", "secret1"), login(client, "dir1", "secret1")

    assert client.post("/api/clients", headers=lect, json={"name": "X"}).status_code == 403
    assert client.post("/api/clients", headers=prod, json={"name": "X"}).status_code == 403
    assert client.get("/api/users", headers=com).status_code == 403
    assert client.get("/api/dashboard", headers=lect).status_code == 200

    cl = client.post("/api/clients", headers=com, json={"name": "Client Test", "sector": "Test"}).json()
    assert client.delete(f"/api/clients/{cl['id']}", headers=com).status_code == 403
    p = client.post("/api/productions", headers=prod,
                    json={"client_id": cl["id"], "title": "Prod", "media": "TV", "deadline": d(-1)})
    assert p.status_code == 201, p.text
    assert p.json()["alert"]["level"] == "late"


def test_spot_rules_and_planning(client, admin):
    slots = client.get("/api/slots", headers=admin).json()
    tv_slot = next(s for s in slots if s["media"] == "TV")
    radio_slot = next(s for s in slots if s["media"] == "RADIO")
    cl = client.post("/api/clients", headers=admin, json={"name": "Annonceur"}).json()
    camp = client.post("/api/campaigns", headers=admin,
                       json={"client_id": cl["id"], "name": "Camp", "start_date": d(-5), "end_date": d(10)}).json()

    # période invalide
    r = client.post("/api/spots", headers=admin, json={
        "campaign_id": camp["id"], "media": "TV", "title": "Bad", "start_date": d(5), "end_date": d(1)})
    assert r.status_code == 422

    # créneau radio sur spot TV refusé
    r = client.post("/api/spots", headers=admin, json={
        "campaign_id": camp["id"], "media": "TV", "title": "Bad", "start_date": d(0), "end_date": d(3),
        "placements": [{"slot_id": radio_slot["id"]}]})
    assert r.status_code == 422

    # spot non validé déjà programmé → erreur
    r = client.post("/api/spots", headers=admin, json={
        "campaign_id": camp["id"], "media": "TV", "title": "Non validé", "duration_sec": 30,
        "start_date": d(0), "end_date": d(2), "status": "EN_PRODUCTION",
        "placements": [{"slot_id": tv_slot["id"], "passages_per_day": 1}]})
    assert r.status_code == 201, r.text
    assert any(i["level"] == "error" for i in r.json()["issues"])

    # spot validé en cours, expire dans 2 jours, surcharge de l'écran
    r = client.post("/api/spots", headers=admin, json={
        "campaign_id": camp["id"], "media": "TV", "title": "Gros spot", "duration_sec": 60,
        "start_date": d(-1), "end_date": d(2), "status": "VALIDE",
        "placements": [{"slot_id": tv_slot["id"], "passages_per_day": 10}]})
    spot = r.json()
    assert spot["effective_status"] == "EN_COURS"
    assert spot["expiry"]["level"] == "critical"

    plan = client.get(f"/api/planning?start={d(0)}&end={d(6)}", headers=admin).json()
    assert len(plan["days"]) == 7
    assert plan["overloads"], "la surcharge de l'écran doit être détectée"
    cell = next(e for e in plan["entries"] if e["date"] == d(0) and e["slot_id"] == tv_slot["id"])
    assert len(cell["items"]) == 2

    dash = client.get("/api/dashboard", headers=admin).json()
    assert dash["kpi"]["on_air"] >= 1
    assert dash["kpi"]["issues"] >= 1

    # suppression du client refusée (il a des campagnes) mais archivage possible
    assert client.delete(f"/api/clients/{cl['id']}", headers=admin).status_code == 409
    assert client.post(f"/api/clients/{cl['id']}/archive", headers=admin).status_code == 200


def test_production_stage_history(client, admin):
    cl = client.post("/api/clients", headers=admin, json={"name": "Studio client"}).json()
    p = client.post("/api/productions", headers=admin,
                    json={"client_id": cl["id"], "title": "P", "media": "RADIO"}).json()
    r = client.post(f"/api/productions/{p['id']}/stage", headers=admin, json={"stage": "PRET", "comment": "OK"})
    body = r.json()
    assert body["stage"] == "PRET" and body["alert"]["progress"] == 100
    assert len(body["history"]) == 2


def test_last_admin_protected(client, admin):
    me = client.get("/api/auth/me", headers=admin).json()
    r = client.put(f"/api/users/{me['id']}", headers=admin,
                   json={"username": "admin", "full_name": "A", "role": "lecture", "active": True})
    assert r.status_code == 400


def test_websocket_requires_token(client, admin):
    token = admin["Authorization"].split()[1]
    with client.websocket_connect(f"/ws?token={token}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "presence"


def test_backup(client, admin):
    r = client.post("/api/backups", headers=admin)
    assert r.status_code == 200
    name = r.json()["name"]
    assert client.get(f"/api/backups/{name}", headers=admin).status_code == 200
    assert client.get("/api/backups/..%2Fregie.db", headers=admin).status_code == 404


def test_user_colors_distinct(client, admin):
    users = client.get("/api/users", headers=admin).json()
    colors = [u["color"] for u in users]
    assert all(colors) and len(set(colors)) == len(colors)
    for forbidden in ("#16a34a", "#dc2626", "#ea580c"):  # couleurs réservées aux résultats
        assert forbidden not in colors


def test_prospection_flow(client, admin):
    client.post("/api/users", headers=admin,
                json={"username": "vend1", "full_name": "Vendeur Un", "role": "commercial", "password": "secret1"})
    client.post("/api/users", headers=admin,
                json={"username": "vend2", "full_name": "Vendeur Deux", "role": "commercial", "password": "secret1"})
    v1, v2 = login(client, "vend1", "secret1"), login(client, "vend2", "secret1")
    lect = login(client, "dir1", "secret1")

    # nom du prospect obligatoire si aucun client
    assert client.post("/api/prospection/visits", headers=v1, json={"visit_date": d(1)}).status_code == 422
    r = client.post("/api/prospection/visits", headers=v1,
                    json={"prospect_name": "Garage Central", "visit_date": d(-1), "visit_time": "10:00"})
    assert r.status_code == 201, r.text
    visit = r.json()
    assert visit["commercial"] == "Vendeur Un" and visit["commercial_color"]
    assert visit["report_due"] is True  # date passée sans compte rendu

    # un autre commercial ou la direction ne peuvent pas modifier
    rep = {"result": "PROMESSE", "summary": "Intéressé, rappelle après budget"}
    assert client.post(f"/api/prospection/visits/{visit['id']}/report", headers=v2, json=rep).status_code == 403
    assert client.post(f"/api/prospection/visits/{visit['id']}/report", headers=lect, json=rep).status_code == 403
    r = client.post(f"/api/prospection/visits/{visit['id']}/report", headers=v1, json=rep)
    assert r.status_code == 200 and r.json()["status"] == "REALISEE" and r.json()["result"] == "PROMESSE"

    lst = client.get(f"/api/prospection/visits?start={d(-7)}&end={d(7)}", headers=lect).json()
    st = next(s for s in lst["stats"] if s["commercial"] == "Vendeur Un")
    assert st["PROMESSE"] == 1 and st["realisees"] == 1

    # conversion du prospect en client
    r = client.post(f"/api/prospection/visits/{visit['id']}/create-client", headers=v1)
    assert r.status_code == 200 and r.json()["client_name"] == "Garage Central"
    cl = client.get(f"/api/clients/{r.json()['client_id']}", headers=admin).json()
    assert len(cl["visits"]) == 1

    # l'administrateur peut planifier pour un commercial
    me2 = client.get("/api/auth/me", headers=v2).json()
    r = client.post("/api/prospection/visits", headers=admin,
                    json={"user_id": me2["id"], "client_id": cl["id"], "visit_date": d(2)})
    assert r.json()["user_id"] == me2["id"]
    assert client.get("/api/prospection/commercials", headers=lect).status_code == 200


def test_voiceovers(client, admin):
    cl = client.post("/api/clients", headers=admin, json={"name": "VO client"}).json()
    p = client.post("/api/productions", headers=admin, json={
        "client_id": cl["id"], "title": "Spot 5 langues", "media": "TV",
        "voiceovers": [{"lang": "AF", "required": True}, {"lang": "FR", "required": True},
                       {"lang": "SO", "required": True}]}).json()
    assert [v["lang"] for v in p["voiceovers"]] == ["AF", "FR", "AR", "SO", "EN"]
    assert p["vo_missing"] == ["Afar", "Français", "Somali"]

    prod = login(client, "prod1", "secret1")
    r = client.put(f"/api/productions/{p['id']}/voiceovers", headers=prod,
                   json={"items": [{"lang": "FR", "recorded": True}, {"lang": "AR", "recorded": True}]})
    body = r.json()
    assert r.status_code == 200
    assert body["vo_missing"] == ["Afar", "Somali"]
    fr = next(v for v in body["voiceovers"] if v["lang"] == "FR")
    assert fr["recorded"] and fr["recorded_at"] and fr["recorded_by"] == "prod1"
    assert any("voix off" in h["comment"].lower() for h in body["history"])

    lect = login(client, "dir1", "secret1")
    assert client.put(f"/api/productions/{p['id']}/voiceovers", headers=lect,
                      json={"items": [{"lang": "EN", "recorded": True}]}).status_code == 403


def test_mail_flow(client, admin):
    from app import config
    cl = client.post("/api/clients", headers=admin, json={"name": "Client Courrier"}).json()
    camp = client.post("/api/campaigns", headers=admin, json={"client_id": cl["id"], "name": "Camp courrier"}).json()
    other = client.post("/api/clients", headers=admin, json={"name": "Autre client"}).json()
    prod = login(client, "prod1", "secret1")
    lect = login(client, "dir1", "secret1")
    me_prod = client.get("/api/auth/me", headers=prod).json()

    # la lecture seule ne peut pas enregistrer de courrier
    assert client.post("/api/mails", headers=lect, json={"received_date": d(0), "subject": "X"}).status_code == 403
    # campagne d'un autre client refusée
    r = client.post("/api/mails", headers=admin, json={"received_date": d(0), "subject": "X",
                                                     "client_id": other["id"], "campaign_id": camp["id"]})
    assert r.status_code == 422
    # texte collé obligatoire en mode texte
    r = client.post("/api/mails", headers=admin, json={"received_date": d(0), "subject": "X", "source_type": "TEXTE"})
    assert r.status_code == 422

    # courrier scanné, lié à une campagne (le client est déduit), attribué → étape « Attribué »
    r = client.post("/api/mails", headers=admin, json={
        "received_date": "2026-12-10", "sender": "Banque X", "subject": "Bon de commande décembre",
        "campaign_id": camp["id"], "assignee_id": me_prod["id"], "due_date": d(-1), "priority": "URGENTE"})
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["reference"] == "CR-2026-0001" and m["client_id"] == cl["id"]
    assert m["stage"] == "ATTRIBUE" and m["alert"]["level"] == "late"
    assert m["folder"] == "2026/12/10/CR-2026-0001"

    # envoi de 2 pages scannées → rangées dans courrier/2026/12/10/CR-2026-0001/
    files = [("files", ("IMG_001.jpg", b"\xff\xd8fakejpeg1", "image/jpeg")),
             ("files", ("IMG_002.jpg", b"\xff\xd8fakejpeg2", "image/jpeg"))]
    r = client.post(f"/api/mails/{m['id']}/files", headers=prod, files=files)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [f["path"] for f in body["files"]] == ["2026/12/10/CR-2026-0001/page-01.jpg", "2026/12/10/CR-2026-0001/page-02.jpg"]
    assert (config.MAIL_DIR / "2026/12/10/CR-2026-0001/page-02.jpg").read_bytes() == b"\xff\xd8fakejpeg2"
    bad = client.post(f"/api/mails/{m['id']}/files", headers=prod, files=[("files", ("virus.exe", b"MZ", "application/octet-stream"))])
    assert bad.status_code == 422
    fid = body["files"][0]["id"]
    token = admin["Authorization"].split()[1]
    assert client.get(f"/api/mails/files/{fid}?token={token}").content == b"\xff\xd8fakejpeg1"

    # courrier en texte collé : copie .txt dans le dossier
    r = client.post("/api/mails", headers=admin, json={"received_date": "2026-12-11", "subject": "Réclamation",
                                                     "source_type": "TEXTE", "text_content": "Bonjour, le spot..."})
    t = r.json()
    assert t["reference"] == "CR-2026-0002"
    assert "Bonjour, le spot" in (config.MAIL_DIR / t["folder"] / "texte-du-courrier.txt").read_text(encoding="utf-8")

    # progression + historique
    r = client.post(f"/api/mails/{m['id']}/stage", headers=prod, json={"stage": "TRAITE", "comment": "Devis envoyé"})
    assert r.json()["alert"]["progress"] == 100 and r.json()["history"][0]["comment"] == "Devis envoyé"

    # changement de date : le dossier suit le rangement par date
    upd = {k: m[k] for k in ("sender", "subject", "description", "notes", "priority", "campaign_id")}
    r = client.put(f"/api/mails/{m['id']}", headers=admin, json={**upd, "received_date": "2026-12-09",
                                                                 "assignee_id": me_prod["id"]})
    moved = r.json()
    assert moved["folder"] == "2026/12/09/CR-2026-0001"
    assert (config.MAIL_DIR / "2026/12/09/CR-2026-0001/page-01.jpg").exists()

    # recherche
    assert client.get("/api/mails?q=commande", headers=lect).json()["total"] == 1
    assert client.get(f"/api/mails?client_id={cl['id']}", headers=lect).json()["total"] == 1
    assert client.get("/api/mails?q=spot", headers=lect).json()["total"] == 1   # cherche aussi dans le texte
    assert client.get("/api/mails?start=2026-12-11&end=2026-12-11", headers=lect).json()["total"] == 1
    assert client.get(f"/api/mails?campaign_id={camp['id']}", headers=lect).json()["total"] == 1
    assert client.get("/api/mails/summary", headers=prod).json()["mine"] == 0

    # suppression : la fiche disparaît, les scans vont à la corbeille
    assert client.delete(f"/api/mails/{m['id']}", headers=prod).status_code == 403
    assert client.delete(f"/api/mails/{m['id']}", headers=admin).status_code == 200
    assert any((config.MAIL_DIR / "_corbeille").iterdir())


def test_diffusion_history_is_kept(client, admin):
    slots = client.get("/api/slots", headers=admin).json()
    radio = next(s for s in slots if s["media"] == "RADIO")
    cl = client.post("/api/clients", headers=admin, json={"name": "Client Historique"}).json()
    camp = client.post("/api/campaigns", headers=admin, json={"client_id": cl["id"], "name": "Camp hist"}).json()
    sp = client.post("/api/spots", headers=admin, json={
        "campaign_id": camp["id"], "media": "RADIO", "title": "Ancien titre", "duration_sec": 20,
        "start_date": d(-5), "end_date": d(5), "status": "VALIDE",
        "placements": [{"slot_id": radio["id"], "passages_per_day": 2}]}).json()

    def cell(day, spot_id=None):
        plan = client.get(f"/api/planning?start={d(-6)}&end={d(2)}&client_id={cl['id']}", headers=admin).json()
        e = next((e for e in plan["entries"] if e["date"] == day and e["slot_id"] == radio["id"]), None)
        return plan, [i for i in (e["items"] if e else []) if spot_id is None or i["spot_id"] == spot_id]

    plan, items = cell(d(-2), sp["id"])
    assert d(-2) in plan["history_days"] and d(0) not in plan["history_days"]
    assert items and items[0]["history"] and items[0]["title"] == "Ancien titre"

    # modification : le passé garde l'ancienne programmation, l'avenir prend la nouvelle
    upd = {"campaign_id": camp["id"], "media": "RADIO", "title": "Nouveau titre", "duration_sec": 20,
           "start_date": d(0), "end_date": d(5), "status": "VALIDE",
           "placements": [{"slot_id": radio["id"], "passages_per_day": 1}]}
    assert client.put(f"/api/spots/{sp['id']}", headers=admin, json=upd).status_code == 200
    _, items = cell(d(-2), sp["id"])
    assert items[0]["title"] == "Ancien titre" and items[0]["passages"] == 2
    _, items = cell(d(1), sp["id"])
    assert items[0]["title"] == "Nouveau titre" and not items[0].get("history")
    assert client.get(f"/api/spots/{sp['id']}", headers=admin).json()["history"]["days"] >= 5

    # suppression : l'historique des jours passés reste
    assert client.delete(f"/api/spots/{sp['id']}", headers=admin).status_code == 200
    _, items = cell(d(-2), sp["id"])
    assert items and items[0]["title"] == "Ancien titre"
    _, items = cell(d(1), sp["id"])
    assert not items

    # spot saisi après coup avec des dates passées : ajouté à l'historique
    late = client.post("/api/spots", headers=admin, json={**upd, "title": "Saisi en retard", "start_date": d(-3)}).json()
    _, items = cell(d(-3), late["id"])
    assert items and items[0]["history"]

    # recalcul par l'administrateur (le spot supprimé disparaît du passé), interdit aux autres rôles
    lect = login(client, "dir1", "secret1")
    assert client.post(f"/api/planning/history/rebuild?start={d(-6)}&end={d(-1)}", headers=lect).status_code == 403
    assert client.post(f"/api/planning/history/rebuild?start={d(-6)}&end={d(-1)}", headers=admin).json()["days"] == 6
    _, items = cell(d(-2), sp["id"])
    assert not items


def test_mail_archives_and_folder(client, admin):
    prod = login(client, "prod1", "secret1")
    lect = login(client, "dir1", "secret1")
    m = client.post("/api/mails", headers=prod, json={"received_date": "2026-11-03", "subject": "Facture novembre",
                                                    "sender": "Imprimerie Sud"}).json()
    client.post(f"/api/mails/{m['id']}/files", headers=prod,
                files=[("files", ("scan.jpg", b"\xff\xd8archive", "image/jpeg"))])
    # pas d'archivage avant traitement (sauf administrateur)
    assert client.post(f"/api/mails/{m['id']}/archive", headers=prod).status_code == 409
    client.post(f"/api/mails/{m['id']}/stage", headers=prod, json={"stage": "TRAITE"})
    assert client.post(f"/api/mails/{m['id']}/archive", headers=prod).status_code == 200
    got = client.get(f"/api/mails/{m['id']}", headers=lect).json()
    assert got["archived"] == 1 and got["archived_at"] and got["archived_by"] == "prod1"
    assert got["history"][0]["comment"] == "Classé aux archives"

    # listes : en cours / archives / tout l'historique, avec la recherche
    assert client.get("/api/mails?q=Facture novembre", headers=lect).json()["total"] == 0
    assert client.get("/api/mails?q=Facture novembre&archived=true", headers=lect).json()["total"] == 1
    assert client.get("/api/mails?q=Imprimerie&archived=all", headers=lect).json()["total"] == 1
    assert client.get("/api/mails/summary", headers=lect).json()["archived"] >= 1
    found = client.get("/api/search?q=Facture novembre", headers=lect).json()
    assert any(r["type"] == "courrier" and r["id"] == m["id"] and "archivé" in r["sub"] for r in found)

    # dossier courrier : année › mois › jour › référence › fichiers
    root = client.get("/api/mails/browse", headers=lect).json()
    assert "2026" in [f["name"] for f in root["folders"]]
    assert "_corbeille" not in [f["name"] for f in root["folders"]]
    day = client.get("/api/mails/browse?path=2026/11/03", headers=lect).json()
    folder = next(f for f in day["folders"] if f["name"] == m["reference"])
    assert folder["mail"]["archived"] == 1 and folder["files"] == 1
    inside = client.get(f"/api/mails/browse?path={folder['path']}", headers=lect).json()
    assert inside["mail"]["id"] == m["id"] and [f["name"] for f in inside["files"]] == ["page-01.jpg"]
    token = lect["Authorization"].split()[1]
    assert client.get(f"/api/mails/raw?path={folder['path']}/page-01.jpg&token={token}").content == b"\xff\xd8archive"
    assert client.get("/api/mails/raw?path=../regie.db", headers=lect).status_code == 400
    assert client.get("/api/mails/browse?path=2026/../_corbeille", headers=lect).status_code in (403, 404)

    # archivage groupé des courriers traités, puis sortie des archives
    m2 = client.post("/api/mails", headers=prod, json={"received_date": d(0), "subject": "Accusé"}).json()
    client.post(f"/api/mails/{m2['id']}/stage", headers=prod, json={"stage": "TRAITE"})
    assert client.post("/api/mails/archive-treated", headers=prod).json()["archived"] >= 1
    assert client.post(f"/api/mails/{m2['id']}/archive?archived=false", headers=prod).status_code == 200
    assert client.get(f"/api/mails/{m2['id']}", headers=prod).json()["archived"] == 0


def test_prospection_history_kept(client, admin):
    client.post("/api/users", headers=admin,
                json={"username": "vend3", "full_name": "Vendeur Trois", "role": "commercial", "password": "secret1"})
    v3 = login(client, "vend3", "secret1")
    r = client.post("/api/prospection/visits", headers=v3,
                    json={"prospect_name": "Pharmacie du Port", "visit_date": d(1), "visit_time": "09:00"})
    vid = r.json()["id"]
    body = {"prospect_name": "Pharmacie du Port", "visit_date": d(-2), "visit_time": "11:00", "objective": "Présentation"}
    client.put(f"/api/prospection/visits/{vid}", headers=v3, json=body)
    client.post(f"/api/prospection/visits/{vid}/report", headers=v3, json={"result": "BON", "summary": "Commande radio"})
    client.post(f"/api/prospection/visits/{vid}/report", headers=v3, json={"result": "PROMESSE", "summary": "Finalement à confirmer"})
    v = client.get(f"/api/prospection/visits/{vid}", headers=admin).json()
    actions = [h["action"] for h in v["history"]]
    assert actions[-1] == "Rendez-vous planifié" and "Rendez-vous déplacé" in actions
    assert actions[0] == "Compte rendu modifié" and "Commande radio" in v["history"][0]["details"]

    # un rendez-vous passé / avec compte rendu ne se supprime pas (on l'annule)
    assert client.delete(f"/api/prospection/visits/{vid}", headers=v3).status_code == 409
    # recherche dans tout l'historique
    res = client.get(f"/api/prospection/visits?start=2000-01-01&end={d(30)}&q=confirmer", headers=admin).json()
    assert [x["id"] for x in res["visits"]] == [vid]

    # commercial désactivé : son historique reste dans le planning
    me = client.get("/api/auth/me", headers=v3).json()
    client.put(f"/api/users/{me['id']}", headers=admin,
               json={"username": "vend3", "full_name": "Vendeur Trois", "role": "commercial", "active": False})
    sales = client.get("/api/prospection/commercials", headers=admin).json()
    assert any(u["id"] == me["id"] and u["active"] == 0 for u in sales)
    res = client.get(f"/api/prospection/visits?start={d(-7)}&end={d(7)}&user_id={me['id']}", headers=admin).json()
    assert len(res["visits"]) == 1
