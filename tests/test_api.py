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
