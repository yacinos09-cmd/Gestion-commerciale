"""Tests des profils créés et supprimés par l'administrateur, et des dates dans le planning."""
from __future__ import annotations

import os
import tempfile
from datetime import date, timedelta

import pytest

os.environ.setdefault("REGIE_DATA_DIR", tempfile.mkdtemp(prefix="regie-test-pf-"))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_profiles_create_use_delete(client):
    admin = login(client, "admin", "admin")
    # création d'un profil avec ses droits par défaut
    r = client.post("/api/profiles", headers=admin, json={"name": "Assistante courrier", "permissions": ["courrier", "clients"]})
    assert r.status_code == 201, r.text
    pf = r.json()
    assert pf["code"] == "assistante-courrier" and pf["permissions"] == ["clients", "courrier"] and pf["users"] == 0
    assert client.post("/api/profiles", headers=admin, json={"name": "assistante COURRIER"}).status_code == 409
    meta = client.get("/api/meta", headers=admin).json()
    assert meta["roles"][pf["code"]] == "Assistante courrier"
    assert meta["role_permissions"][pf["code"]] == ["clients", "courrier"]

    # un utilisateur de ce profil reçoit ses droits par défaut et peut se connecter / consulter
    r = client.post("/api/users", headers=admin, json={"username": "asst", "role": pf["code"], "password": "secret1"})
    assert r.status_code == 201, r.text
    assert r.json()["perms"] == ["clients", "courrier"]
    asst = login(client, "asst", "secret1")
    assert client.get("/api/dashboard", headers=asst).status_code == 200
    assert client.post("/api/clients", headers=asst, json={"name": "Client de l'assistante"}).status_code == 201
    assert client.get("/api/profiles", headers=asst).status_code == 403
    assert client.post("/api/users", headers=admin, json={"username": "x1", "role": "inconnu", "password": "secret1"}).status_code == 422

    # modification des droits du profil, appliquée aux utilisateurs
    r = client.put(f"/api/profiles/{pf['code']}", headers=admin,
                   json={"name": "Assistante", "permissions": ["courrier"], "apply_to_users": True})
    assert r.status_code == 200 and r.json()["users"] == 1
    assert client.get("/api/auth/me", headers=asst).json()["perms"] == ["courrier"]
    # le profil Administrateur garde tous les droits
    adm = client.put("/api/profiles/admin", headers=admin, json={"name": "Administrateur", "permissions": []}).json()
    assert len(adm["permissions"]) == 6
    assert client.delete("/api/profiles/admin", headers=admin).status_code == 400

    # suppression : refusée tant que des utilisateurs l'ont, sauf en choisissant le profil de remplacement
    assert client.delete(f"/api/profiles/{pf['code']}", headers=admin).status_code == 409
    r = client.delete(f"/api/profiles/{pf['code']}?replace_with=production", headers=admin)
    assert r.status_code == 200 and r.json()["moved"] == 1
    users = {u["username"]: u for u in client.get("/api/users", headers=admin).json()}
    assert users["asst"]["role"] == "production" and users["asst"]["perms"] == ["courrier"]
    assert pf["code"] not in client.get("/api/meta", headers=admin).json()["roles"]
    # un profil sans utilisateur se supprime directement
    vide = client.post("/api/profiles", headers=admin, json={"name": "Stagiaire"}).json()
    assert vide["permissions"] == [] and client.delete(f"/api/profiles/{vide['code']}", headers=admin).status_code == 200


def test_planning_items_have_diffusion_dates(client):
    admin = login(client, "admin", "admin")
    cl = client.post("/api/clients", headers=admin, json={"name": "Client planning"}).json()
    slot = client.get("/api/slots", headers=admin).json()[0]
    start, end = date.today(), date.today() + timedelta(days=10)
    p = client.post("/api/productions", headers=admin, json={
        "client_id": cl["id"], "title": "Vidéo test", "media": slot["media"], "duration_sec": 30, "stage": "PRET"}).json()
    r = client.put(f"/api/productions/{p['id']}/diffusion", headers=admin, json={
        "start_date": start.isoformat(), "end_date": end.isoformat(), "active_days": "1111111",
        "placements": [{"slot_id": slot["id"], "passages_per_day": 2}]})
    assert r.status_code == 200, r.text
    plan = client.get(f"/api/planning?start={start}&end={start}", headers=admin).json()
    item = next(i for e in plan["entries"] for i in e["items"] if i["production_id"] == p["id"])
    assert item["start_date"] == start.isoformat() and item["end_date"] == end.isoformat()
    assert item["duration_sec"] * item["passages"] == 60
