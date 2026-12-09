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
