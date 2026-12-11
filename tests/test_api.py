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


def make_prod(client, h, client_id, campaign_id=None, media="TV", title="Prod", stage="PRET", duration=30,
              start=None, end=None, placements=(), **extra):
    r = client.post("/api/productions", headers=h, json={"client_id": client_id, "campaign_id": campaign_id,
                                                         "title": title, "media": media, "stage": stage,
                                                         "duration_sec": duration, **extra})
    assert r.status_code == 201, r.text
    p = r.json()
    if start:
        r = client.put(f"/api/productions/{p['id']}/diffusion", headers=h, json={
            "start_date": start, "end_date": end, "placements": [{"slot_id": s, "passages_per_day": n}
                                                                 for s, n in placements]})
        assert r.status_code == 200, r.text
        p = r.json()
    return p


def test_production_diffusion_rules_and_planning(client, admin):
    slots = client.get("/api/slots", headers=admin).json()
    tv_slot = next(s for s in slots if s["media"] == "TV")
    radio_slot = next(s for s in slots if s["media"] == "RADIO")
    cl = client.post("/api/clients", headers=admin, json={"name": "Annonceur"}).json()
    camp = client.post("/api/campaigns", headers=admin,
                       json={"client_id": cl["id"], "name": "Camp", "start_date": d(-5), "end_date": d(10)}).json()
    p = make_prod(client, admin, cl["id"], camp["id"], title="Bad")
    assert p["diffusion_status"] == "NON_PROGRAMMEE"

    # période invalide, période incomplète
    url = f"/api/productions/{p['id']}/diffusion"
    assert client.put(url, headers=admin, json={"start_date": d(5), "end_date": d(1)}).status_code == 422
    assert client.put(url, headers=admin, json={"start_date": d(5)}).status_code == 422
    # écran radio sur une production TV refusé
    r = client.put(url, headers=admin, json={"start_date": d(0), "end_date": d(3),
                                            "placements": [{"slot_id": radio_slot["id"]}]})
    assert r.status_code == 422
    # support inconnu refusé
    assert client.post("/api/productions", headers=admin,
                       json={"client_id": cl["id"], "title": "X", "media": "CINEMA"}).status_code == 422

    # production pas prête déjà programmée → erreur
    nv = make_prod(client, admin, cl["id"], camp["id"], title="Non validé", stage="MONTAGE",
                   start=d(0), end=d(2), placements=[(tv_slot["id"], 1)])
    assert nv["diffusion_status"] == "EN_PRODUCTION"
    assert any(i["level"] == "error" for i in nv["issues"])

    # production prête à l'antenne, sort dans 2 jours, surcharge de l'écran
    big = make_prod(client, admin, cl["id"], camp["id"], title="Gros spot", duration=60,
                    start=d(-1), end=d(2), placements=[(tv_slot["id"], 10)])
    assert big["diffusion_status"] == "A_L_ANTENNE"
    assert big["expiry"]["level"] == "critical"
    # changer le support d'une production programmée sur un écran TV : refusé
    assert client.put(f"/api/productions/{big['id']}", headers=admin, json={
        "client_id": cl["id"], "title": "Gros spot", "media": "RADIO", "stage": "PRET"}).status_code == 422

    plan = client.get(f"/api/planning?start={d(0)}&end={d(6)}", headers=admin).json()
    assert len(plan["days"]) == 7
    assert plan["overloads"], "la surcharge de l'écran doit être détectée"
    cell = next(e for e in plan["entries"] if e["date"] == d(0) and e["slot_id"] == tv_slot["id"])
    assert len(cell["items"]) == 2
    assert {i["production_id"] for i in cell["items"]} == {nv["id"], big["id"]}

    dash = client.get("/api/dashboard", headers=admin).json()
    assert dash["kpi"]["on_air"] >= 1
    assert dash["kpi"]["issues"] >= 1
    assert any(p["id"] == big["id"] for p in dash["on_air"])

    # arrêt anticipé : dernier jour = hier
    st = client.post(f"/api/productions/{big['id']}/stop", headers=admin).json()
    assert st["end_date"] == d(-1) and st["diffusion_status"] == "TERMINEE"
    assert "arrêtée" in st["history"][0]["comment"]
    # le spot n'existe plus comme entité séparée
    assert client.get("/api/spots", headers=admin).status_code in (404, 405)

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
    sp = make_prod(client, admin, cl["id"], camp["id"], media="RADIO", title="Ancien titre", duration=20,
                   start=d(-5), end=d(5), placements=[(radio["id"], 2)])

    def cell(day, pid=None):
        plan = client.get(f"/api/planning?start={d(-6)}&end={d(2)}&client_id={cl['id']}", headers=admin).json()
        e = next((e for e in plan["entries"] if e["date"] == day and e["slot_id"] == radio["id"]), None)
        return plan, [i for i in (e["items"] if e else []) if pid is None or i["production_id"] == pid]

    plan, items = cell(d(-2), sp["id"])
    assert d(-2) in plan["history_days"] and d(0) not in plan["history_days"]
    assert items and items[0]["history"] and items[0]["title"] == "Ancien titre"

    # modification : le passé garde l'ancienne programmation, l'avenir prend la nouvelle
    assert client.put(f"/api/productions/{sp['id']}", headers=admin, json={
        "client_id": cl["id"], "campaign_id": camp["id"], "media": "RADIO", "title": "Nouveau titre",
        "duration_sec": 20, "stage": "PRET"}).status_code == 200
    r = client.put(f"/api/productions/{sp['id']}/diffusion", headers=admin, json={
        "start_date": d(0), "end_date": d(5), "placements": [{"slot_id": radio["id"], "passages_per_day": 1}]})
    assert r.status_code == 200 and "devient" in r.json()["history"][0]["comment"]
    _, items = cell(d(-2), sp["id"])
    assert items[0]["title"] == "Ancien titre" and items[0]["passages"] == 2
    _, items = cell(d(1), sp["id"])
    assert items[0]["title"] == "Nouveau titre" and not items[0].get("history")
    assert client.get(f"/api/productions/{sp['id']}", headers=admin).json()["broadcast_history"]["days"] >= 5

    # suppression : l'historique des jours passés reste
    assert client.delete(f"/api/productions/{sp['id']}", headers=admin).status_code == 200
    _, items = cell(d(-2), sp["id"])
    assert items and items[0]["title"] == "Ancien titre"
    _, items = cell(d(1), sp["id"])
    assert not items

    # programmation saisie après coup avec des dates passées : ajoutée à l'historique
    late = make_prod(client, admin, cl["id"], camp["id"], media="RADIO", title="Saisi en retard", duration=20,
                     start=d(-3), end=d(5), placements=[(radio["id"], 1)])
    _, items = cell(d(-3), late["id"])
    assert items and items[0]["history"]

    # recalcul par l'administrateur (la production supprimée disparaît du passé), interdit aux autres rôles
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


def test_permissions_and_job_titles(client, admin):
    ref = client.get("/api/reference", headers=admin).json()
    chef = next(j for j in ref["job_titles"] if j["name"] == "Chef de publicité")
    # l'administrateur ajoute un intitulé de poste
    r = client.post("/api/reference/job_titles", headers=admin, json={"name": "Responsable grands comptes"})
    assert r.status_code == 201
    new_job = r.json()
    # commercial sans le droit « diffusion » : il ne peut pas programmer
    r = client.post("/api/users", headers=admin, json={
        "username": "vend9", "full_name": "Vendeur Neuf", "role": "commercial", "password": "secret1",
        "job_title_id": new_job["id"], "permissions": ["clients", "prospection"]})
    assert r.status_code == 201, r.text
    assert set(r.json()["perms"]) == {"clients", "prospection"}
    v9 = login(client, "vend9", "secret1")
    me = client.get("/api/auth/me", headers=v9).json()
    assert me["job_title"] == "Responsable grands comptes"
    cl = client.post("/api/clients", headers=v9, json={"name": "Client vend9"}).json()
    assert client.post("/api/productions", headers=v9, json={"client_id": cl["id"], "title": "P",
                                                              "media": "TV"}).status_code == 403
    p = make_prod(client, admin, cl["id"])
    r = client.put(f"/api/productions/{p['id']}/diffusion", headers=v9, json={})
    assert r.status_code == 403 and "Programmation" in r.json()["detail"]
    # l'administrateur coche « diffusion » : autorisé
    users = client.get("/api/users", headers=admin).json()
    u = next(x for x in users if x["username"] == "vend9")
    assert u["job_title"] == "Responsable grands comptes"
    r = client.put(f"/api/users/{u['id']}", headers=admin, json={
        "username": "vend9", "full_name": "Vendeur Neuf", "role": "commercial", "active": True,
        "job_title_id": chef["id"], "permissions": ["clients", "prospection", "diffusion"]})
    assert r.status_code == 200
    assert client.put(f"/api/productions/{p['id']}/diffusion", headers=v9, json={}).status_code == 200
    # un intitulé utilisé ne peut pas être supprimé, un intitulé libre oui
    assert client.delete(f"/api/reference/job_titles/{chef['id']}", headers=admin).status_code == 409
    assert client.delete(f"/api/reference/job_titles/{new_job['id']}", headers=admin).status_code == 200
    # la prospection suit le droit coché
    names = [c["username"] for c in client.get("/api/prospection/commercials", headers=admin).json()]
    assert "vend9" in names and "prod1" not in names
    # un compte lecture seule ne peut pas recevoir de droits ; les non-admins ne gèrent pas les listes
    assert client.post("/api/users", headers=admin, json={
        "username": "lect9", "role": "lecture", "password": "secret1", "permissions": ["clients"]}).status_code == 422
    assert client.post("/api/reference/formats", headers=v9, json={"name": "X"}).status_code == 403


def test_reference_lists_supports_formats(client, admin):
    # nouveau support « Web » avec sa catégorie d'écran et un écran
    r = client.post("/api/reference/supports", headers=admin, json={"code": "web", "name": "Web", "color": "#0ea5e9"})
    assert r.status_code == 201 and r.json()["code"] == "WEB"
    assert client.post("/api/reference/supports", headers=admin, json={"code": "WEB", "name": "Web 2"}).status_code == 409
    cat = client.post("/api/reference/slot_categories", headers=admin,
                      json={"code": "PREROLL", "name": "Pré-roll vidéo", "parent": "WEB"}).json()
    # catégorie TV sur un écran Web : refusé
    assert client.post("/api/slots", headers=admin, json={"media": "WEB", "category": "AVANT_JT",
                                                          "name": "X"}).status_code == 422
    slot = client.post("/api/slots", headers=admin, json={"media": "WEB", "category": cat["code"],
                                                          "name": "Site — page d'accueil", "capacity_sec": 600}).json()
    cl = client.post("/api/clients", headers=admin, json={"name": "Client Web"}).json()
    p = make_prod(client, admin, cl["id"], media="WEB", title="Bannière vidéo", format="Spot 15 s", duration=15,
                  start=d(0), end=d(3), placements=[(slot["id"], 5)])
    assert p["media_label"] == "Web" and p["diffusion_status"] == "A_L_ANTENNE"
    plan = client.get(f"/api/planning?start={d(0)}&end={d(1)}&media=WEB", headers=admin).json()
    assert [s["name"] for s in plan["slots"]] == ["Site — page d'accueil"] and plan["entries"]
    # renommer TV en « Télévision nationale » : le code ne change pas
    tv = next(s for s in client.get("/api/reference", headers=admin).json()["supports"] if s["code"] == "TV")
    r = client.put(f"/api/reference/supports/{tv['id']}", headers=admin,
                   json={"code": "AUTRE", "name": "Télévision nationale", "color": "#2563eb", "sort_order": 10})
    assert r.status_code == 200 and r.json()["code"] == "TV"
    assert client.get("/api/meta", headers=admin).json()["ref"]["supports"][0]["name"] == "Télévision nationale"
    # renommer un format : les productions suivent
    fmt = next(f for f in client.get("/api/reference", headers=admin).json()["formats"] if f["name"] == "Spot 15 s")
    client.put(f"/api/reference/formats/{fmt['id']}", headers=admin, json={"name": "Spot 15 secondes",
                                                                           "duration_sec": 15, "sort_order": 10})
    assert client.get(f"/api/productions/{p['id']}", headers=admin).json()["format"] == "Spot 15 secondes"
    # support utilisé : suppression refusée, désactivation possible
    sup = next(s for s in client.get("/api/reference", headers=admin).json()["supports"] if s["code"] == "WEB")
    assert sup["used"] >= 2
    assert client.delete(f"/api/reference/supports/{sup['id']}", headers=admin).status_code == 409
    # nouvelle langue de voix off, proposée sur les productions
    client.post("/api/reference/voice_langs", headers=admin, json={"code": "AM", "name": "Amharique"})
    langs = [v["lang"] for v in client.get(f"/api/productions/{p['id']}", headers=admin).json()["voiceovers"]]
    assert langs[-1] == "AM" and "AF" in langs
    r = client.put(f"/api/productions/{p['id']}/voiceovers", headers=admin,
                   json={"items": [{"lang": "AM", "required": True}]})
    assert r.json()["vo_missing"] == ["Amharique"]


def test_annual_events_hijri_and_notifications(client, admin):
    from app import events
    from app.events import date_to_hijri, hijri_to_date
    assert hijri_to_date(1447, 9, 1) == date(2026, 2, 18)  # 1er Ramadan 1447
    assert date_to_hijri(date(2026, 3, 20)) == (1447, 10, 1)  # Aïd el-Fitr 1447
    evs = client.get("/api/events", headers=admin).json()
    names = {e["name"] for e in evs}
    assert {"Ramadan", "Fête nationale (Indépendance)", "Aïd el-Fitr", "Aïd el-Adha"} <= names
    fn = next(e for e in evs if e["name"].startswith("Fête nationale"))
    assert fn["next"]["start"][5:] == "06-27"
    # événement personnalisé dans 40 jours avec préavis de 2 mois : notifié ; préavis 1 mois : pas encore
    t = date.today() + timedelta(days=40)
    r = client.post("/api/events", headers=admin, json={"name": "Salon annonceurs", "month": t.month, "day": t.day,
                                                       "notice_days": 60, "duration_days": 3})
    assert r.status_code == 201
    ev = r.json()
    notes = client.get("/api/events/notifications", headers=admin).json()
    n = next(x for x in notes if x["event_id"] == ev["id"])
    assert n["days_left"] == 40 and n["level"] == "notice"
    assert any(x["event_id"] == ev["id"] for x in client.get("/api/dashboard", headers=admin).json()["events"])
    client.put(f"/api/events/{ev['id']}", headers=admin, json={"name": "Salon annonceurs", "month": t.month,
                                                               "day": t.day, "notice_days": 30, "duration_days": 3})
    assert not any(x["event_id"] == ev["id"] for x in client.get("/api/events/notifications", headers=admin).json())
    # marqueurs dans le planning (3 jours)
    plan = client.get(f"/api/planning?start={t.isoformat()}&end={(t + timedelta(days=3)).isoformat()}",
                      headers=admin).json()
    marked = [day for day, ms in plan["events"].items() if any(m["event_id"] == ev["id"] for m in ms)]
    assert len(marked) == 3 and plan["hijri"][t.isoformat()]
    # Ramadan : correction de la date d'une année (annonce officielle un jour plus tard)
    ram = next(e for e in evs if e["name"] == "Ramadan")
    hy = date_to_hijri(date.today())[0] + 1
    computed = hijri_to_date(hy, 9, 1)
    r = client.put(f"/api/events/{ram['id']}/override", headers=admin,
                   json={"occ_year": hy, "start_date": (computed + timedelta(days=1)).isoformat(), "note": "Annonce"})
    assert r.status_code == 200
    with __import__("app.db", fromlist=["x"]).session() as conn:
        occ = [o for o in events.occurrences(conn, computed - timedelta(days=5), computed + timedelta(days=40))
               if o["event_id"] == ram["id"]][0]
    assert occ["corrected"] and occ["start"] == (computed + timedelta(days=1)).isoformat()
    assert occ["end"] == (computed + timedelta(days=30)).isoformat()
    assert client.put(f"/api/events/{ram['id']}/override", headers=admin,
                      json={"occ_year": hy, "start_date": (computed + timedelta(days=90)).isoformat()}).status_code == 422
    client.put(f"/api/events/{ram['id']}/override", headers=admin, json={"occ_year": hy, "start_date": None})
    # droits : lecture seule ne gère pas les événements
    lect = login(client, "dir1", "secret1")
    assert client.post("/api/events", headers=lect, json={"name": "X", "month": 1, "day": 1}).status_code == 403
    assert client.post("/api/events", headers=admin, json={"name": "X", "month": 2, "day": 30}).status_code == 422


def test_migration_from_v13(tmp_path):
    """Une base v1.3 (spots séparés) est convertie : chaque spot devient / rejoint une production."""
    import sqlite3
    from app import config as cfg, db
    old = tmp_path / "old.db"
    c = sqlite3.connect(old)
    c.executescript("""
    CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, full_name TEXT DEFAULT '', password_hash TEXT,
        role TEXT, active INTEGER DEFAULT 1, must_change_password INTEGER DEFAULT 0, color TEXT DEFAULT '',
        created_at TEXT, last_login TEXT);
    CREATE TABLE clients (id INTEGER PRIMARY KEY, name TEXT, contact_name TEXT DEFAULT '', email TEXT DEFAULT '',
        phone TEXT DEFAULT '', sector TEXT DEFAULT '', address TEXT DEFAULT '', notes TEXT DEFAULT '',
        archived INTEGER DEFAULT 0, created_at TEXT, updated_at TEXT);
    CREATE TABLE campaigns (id INTEGER PRIMARY KEY, client_id INTEGER REFERENCES clients(id), name TEXT,
        description TEXT DEFAULT '', start_date TEXT, end_date TEXT, budget REAL, archived INTEGER DEFAULT 0,
        created_at TEXT, updated_at TEXT);
    CREATE TABLE productions (id INTEGER PRIMARY KEY AUTOINCREMENT, client_id INTEGER NOT NULL REFERENCES clients(id),
        campaign_id INTEGER, title TEXT NOT NULL, media TEXT NOT NULL CHECK (media IN ('TV','RADIO')),
        format TEXT NOT NULL DEFAULT '', responsible TEXT NOT NULL DEFAULT '', deadline TEXT,
        stage TEXT NOT NULL DEFAULT 'BRIEF', brief TEXT NOT NULL DEFAULT '', deliverables TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '');
    CREATE TABLE production_history (id INTEGER PRIMARY KEY AUTOINCREMENT,
        production_id INTEGER NOT NULL REFERENCES productions(id) ON DELETE CASCADE, user_id INTEGER,
        from_stage TEXT, to_stage TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT '');
    CREATE TABLE slots (id INTEGER PRIMARY KEY AUTOINCREMENT, media TEXT NOT NULL CHECK (media IN ('TV','RADIO')),
        category TEXT NOT NULL, name TEXT NOT NULL, start_time TEXT NOT NULL DEFAULT '', end_time TEXT NOT NULL DEFAULT '',
        capacity_sec INTEGER NOT NULL DEFAULT 180, active INTEGER NOT NULL DEFAULT 1, sort_order INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE spots (id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
        production_id INTEGER REFERENCES productions(id) ON DELETE SET NULL, media TEXT NOT NULL,
        reference TEXT NOT NULL DEFAULT '', title TEXT NOT NULL, duration_sec INTEGER NOT NULL DEFAULT 30,
        status TEXT NOT NULL DEFAULT 'EN_PRODUCTION', start_date TEXT NOT NULL, end_date TEXT NOT NULL,
        active_days TEXT NOT NULL DEFAULT '1111111', notes TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '');
    CREATE TABLE placements (id INTEGER PRIMARY KEY AUTOINCREMENT,
        spot_id INTEGER NOT NULL REFERENCES spots(id) ON DELETE CASCADE, slot_id INTEGER NOT NULL REFERENCES slots(id),
        passages_per_day INTEGER NOT NULL DEFAULT 1, UNIQUE (spot_id, slot_id));
    CREATE TABLE production_voiceovers (production_id INTEGER NOT NULL REFERENCES productions(id) ON DELETE CASCADE,
        lang TEXT NOT NULL CHECK (lang IN ('AF','FR','AR','SO','EN')), required INTEGER NOT NULL DEFAULT 0,
        recorded INTEGER NOT NULL DEFAULT 0, recorded_at TEXT, recorded_by TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (production_id, lang));
    CREATE TABLE mails (id INTEGER PRIMARY KEY AUTOINCREMENT, reference TEXT NOT NULL UNIQUE, received_date TEXT NOT NULL,
        sender TEXT NOT NULL DEFAULT '', client_id INTEGER, subject TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '', source_type TEXT NOT NULL DEFAULT 'SCAN', text_content TEXT NOT NULL DEFAULT '',
        priority TEXT NOT NULL DEFAULT 'NORMALE', stage TEXT NOT NULL DEFAULT 'RECU', assignee_id INTEGER, due_date TEXT,
        campaign_id INTEGER, spot_id INTEGER REFERENCES spots(id) ON DELETE SET NULL, folder TEXT NOT NULL DEFAULT '',
        created_by INTEGER, archived INTEGER NOT NULL DEFAULT 0, archived_at TEXT, archived_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '');
    CREATE TABLE mail_files (id INTEGER PRIMARY KEY AUTOINCREMENT, mail_id INTEGER NOT NULL REFERENCES mails(id)
        ON DELETE CASCADE, path TEXT NOT NULL);
    CREATE TABLE diffusion_log (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, slot_id INTEGER NOT NULL,
        slot_name TEXT DEFAULT '', slot_media TEXT DEFAULT '', slot_category TEXT DEFAULT '', slot_start TEXT DEFAULT '',
        slot_end TEXT DEFAULT '', slot_order INTEGER DEFAULT 0, capacity_sec INTEGER DEFAULT 0, spot_id INTEGER NOT NULL,
        title TEXT DEFAULT '', reference TEXT DEFAULT '', client_id INTEGER, client_name TEXT DEFAULT '',
        campaign_name TEXT DEFAULT '', duration_sec INTEGER DEFAULT 0, passages INTEGER DEFAULT 1, status TEXT DEFAULT '');
    CREATE INDEX idx_difflog_spot ON diffusion_log(spot_id);
    CREATE TABLE diffusion_days (day TEXT PRIMARY KEY, frozen_at TEXT);
    INSERT INTO users VALUES (1,'admin','Admin','x','admin',1,0,'#2563eb','',NULL), (2,'com','C','x','commercial',1,0,'',
        '',NULL), (3,'pr','P','x','production',1,0,'','',NULL);
    INSERT INTO clients(id, name) VALUES (1, 'Banque');
    INSERT INTO campaigns(id, client_id, name) VALUES (1, 1, 'Camp');
    INSERT INTO productions(id, client_id, campaign_id, title, media, stage, format) VALUES
        (1, 1, 1, 'Fiche TV', 'TV', 'PRET', '30s'), (2, 1, 1, 'Fiche partagée', 'RADIO', 'MONTAGE', '');
    INSERT INTO production_voiceovers VALUES (2, 'SO', 1, 1, NULL, 'Studio');
    INSERT INTO slots(id, media, category, name) VALUES (1, 'TV', 'AVANT_JT', 'Avant JT'), (2, 'RADIO', 'RADIO', 'Matinale');
    INSERT INTO spots(id, campaign_id, production_id, media, reference, title, duration_sec, status, start_date, end_date)
        VALUES (10, 1, 1, 'TV', 'R-1', 'Spot lié', 30, 'EN_COURS', '2026-01-01', '2026-01-31'),
               (11, 1, NULL, 'RADIO', 'R-2', 'Spot seul', 20, 'VALIDE', '2026-02-01', '2026-02-10'),
               (12, 1, 2, 'RADIO', 'R-3', 'Spot A de la fiche partagée', 20, 'EN_COURS', '2026-03-01', '2026-03-05'),
               (13, 1, 2, 'RADIO', 'R-4', 'Spot B de la fiche partagée', 25, 'EN_PRODUCTION', '2026-04-01', '2026-04-05');
    INSERT INTO placements(spot_id, slot_id, passages_per_day) VALUES (10, 1, 2), (11, 2, 1), (12, 2, 3), (13, 2, 1);
    INSERT INTO mails(id, reference, received_date, subject, spot_id) VALUES (1, 'CR-1', '2026-01-02', 'Objet', 11);
    INSERT INTO diffusion_log(day, slot_id, spot_id, title) VALUES ('2026-01-05', 1, 10, 'Spot lié'),
        ('2026-01-06', 1, 99, 'Spot supprimé');
    """)
    c.commit()
    c.close()
    saved = cfg.DB_PATH
    try:
        cfg.DB_PATH = old
        db.init_db()
        conn = db.connect(old)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "spots" not in tables and "ref_items" in tables and "annual_events" in tables
        prods = {r["title"]: dict(r) for r in conn.execute("SELECT * FROM productions")}
        assert len(prods) == 4
        assert prods["Fiche TV"]["reference"] == "R-1" and prods["Fiche TV"]["start_date"] == "2026-01-01"
        assert prods["Spot seul"]["stage"] == "PRET" and prods["Spot seul"]["media"] == "RADIO"
        assert prods["Fiche partagée"]["reference"] == "R-3"
        copy = prods["Spot B de la fiche partagée"]
        assert copy["stage"] == "MONTAGE" and copy["duration_sec"] == 25
        assert conn.execute("SELECT lang FROM production_voiceovers WHERE production_id = ?",
                            (copy["id"],)).fetchone()[0] == "SO"
        pl = {(r[0], r[1]): r[2] for r in conn.execute("SELECT production_id, slot_id, passages_per_day FROM placements")}
        assert pl[(prods["Fiche TV"]["id"], 1)] == 2 and pl[(prods["Fiche partagée"]["id"], 2)] == 3
        assert conn.execute("SELECT production_id FROM mails").fetchone()[0] == prods["Spot seul"]["id"]
        log = dict(conn.execute("SELECT title, production_id FROM diffusion_log").fetchall())
        assert log == {"Spot lié": prods["Fiche TV"]["id"], "Spot supprimé": 0}
        perms = dict(conn.execute("SELECT username, permissions FROM users").fetchall())
        assert "diffusion" in perms["com"] and perms["pr"] == "productions,courrier"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        # la migration ne repasse pas une deuxième fois
        conn.close()
        db.init_db()
    finally:
        cfg.DB_PATH = saved


def test_recurring_diffusion_monthly_and_event(client, admin):
    from app import logic
    assert logic._in_month_window(date(2027, 2, 28), 25, 31)       # 31 → dernier jour de février
    assert logic._in_month_window(date(2027, 3, 3), 25, 5)          # à cheval sur deux mois
    assert not logic._in_month_window(date(2027, 3, 10), 25, 5)
    slots = client.get("/api/slots", headers=admin).json()
    tv = next(s for s in slots if s["media"] == "TV")
    cl = client.post("/api/clients", headers=admin, json={"name": "Client mensuel"}).json()
    p = make_prod(client, admin, cl["id"], None, title="Vidéo mensuelle")
    url = f"/api/productions/{p['id']}/diffusion"
    start, end = date.today().replace(day=1), date.today().replace(day=1) + timedelta(days=95)
    base = {"start_date": start.isoformat(), "end_date": end.isoformat(), "placements": [{"slot_id": tv["id"]}]}
    # mensuelle sans jours : refusé
    assert client.put(url, headers=admin, json={**base, "recur_kind": "MENSUEL"}).status_code == 422
    r = client.put(url, headers=admin, json={**base, "recur_kind": "MENSUEL", "recur_from": 15, "recur_to": 20})
    assert r.status_code == 200, r.text
    pr = r.json()
    assert pr["recur"]["label"] == "Chaque mois, du 15 au 20" and pr["recur"]["days"] >= 18
    plan = client.get(f"/api/planning?start={start}&end={end}", headers=admin).json()
    days = sorted({e["date"] for e in plan["entries"] if any(i["production_id"] == p["id"] for i in e["items"])})
    assert days and all(15 <= int(x[8:]) <= 20 for x in days)
    assert all(x >= date.today().isoformat() for x in days)  # jours passés : historique figé, rien d'ajouté à tort

    # pendant un événement annuel : seulement les jours de l'événement
    t = date.today() + timedelta(days=10)
    ev = client.post("/api/events", headers=admin, json={"name": "Foire annuelle", "month": t.month, "day": t.day,
                                                          "duration_days": 3, "notice_days": 30}).json()
    r = client.put(url, headers=admin, json={**base, "end_date": d(60), "recur_kind": "EVENEMENT",
                                            "recur_event_id": ev["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["recur"]["days"] == 3 and r.json()["recur"]["next"] == t.isoformat()
    plan = client.get(f"/api/planning?start={d(0)}&end={d(30)}", headers=admin).json()
    days = sorted({e["date"] for e in plan["entries"] if any(i["production_id"] == p["id"] for i in e["items"])})
    assert days == [(t + timedelta(days=i)).isoformat() for i in range(3)]
    evs = client.get("/api/events", headers=admin).json()
    assert next(e for e in evs if e["id"] == ev["id"])["productions"] == 1
    # événement utilisé : suppression refusée
    assert client.delete(f"/api/events/{ev['id']}", headers=admin).status_code == 409
    # événement hors période : erreur signalée
    r = client.put(url, headers=admin, json={**base, "start_date": d(20), "end_date": d(25), "recur_kind": "EVENEMENT",
                                            "recur_event_id": ev["id"]})
    assert any("ne tombe jamais" in i["msg"] for i in r.json()["issues"])
