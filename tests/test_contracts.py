"""Tests des contrats annuels : création, alerte de renouvellement, renouvellement, droits."""
from __future__ import annotations

import os
import tempfile
from datetime import date, timedelta

import pytest

os.environ.setdefault("REGIE_DATA_DIR", tempfile.mkdtemp(prefix="regie-test-ct-"))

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


def test_contracts_alert_and_renewal(client):
    admin = login(client, "admin", "admin")
    cl = client.post("/api/clients", headers=admin, json={"name": "Client sous contrat", "contact_name": "M. Omar",
                                                         "phone": "+253 77 00 00 00"}).json()
    # fin vide = un an moins un jour
    r = client.post("/api/contracts", headers=admin, json={"client_id": cl["id"], "reference": "CA-1", "start_date": "2027-01-01"})
    assert r.status_code == 201 and r.json()["end_date"] == "2027-12-31" and r.json()["status"] == "A_VENIR"
    # dates incohérentes refusées
    assert client.post("/api/contracts", headers=admin, json={"client_id": cl["id"], "start_date": d(5),
                                                             "end_date": d(1)}).status_code == 422

    # contrat qui se termine dans 20 jours, préavis 60 j : à renouveler, signalé sur le tableau de bord
    c = client.post("/api/contracts", headers=admin, json={"client_id": cl["id"], "reference": "CA-2", "start_date": d(-345),
                                                          "end_date": d(20), "amount": 1200000, "notice_days": 60}).json()
    assert c["status"] == "A_RENOUVELER" and c["days_left"] == 20 and c["level"] == "warning"
    far = client.post("/api/contracts", headers=admin, json={"client_id": cl["id"], "start_date": d(-10),
                                                            "end_date": d(200)}).json()
    assert far["status"] == "EN_COURS"
    alerts = client.get("/api/contracts/alerts", headers=admin).json()
    a = next(x for x in alerts if x["id"] == c["id"])
    assert a["contact_name"] == "M. Omar" and a["phone"] and a["days_left"] == 20
    assert all(x["id"] != far["id"] for x in alerts)
    # expire bientôt (≤ 15 j) : critique ; expiré depuis peu : toujours signalé
    soon = client.put(f"/api/contracts/{c['id']}", headers=admin, json={**{k: c[k] for k in ("client_id", "reference", "amount",
                                                                                               "notice_days")},
                                                                        "start_date": d(-355), "end_date": d(5)}).json()
    assert soon["level"] == "critical"
    old = client.post("/api/contracts", headers=admin, json={"client_id": cl["id"], "start_date": d(-370), "end_date": d(-3)}).json()
    assert old["status"] == "EXPIRE"
    assert any(x["id"] == old["id"] for x in client.get("/api/contracts/alerts", headers=admin).json())

    # renouvellement : nouveau contrat du lendemain, un an ; l'ancien ne déclenche plus d'alerte
    r = client.post(f"/api/contracts/{c['id']}/renew", headers=admin, json={"amount": 1500000})
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["start_date"] == d(6) and new["amount"] == 1500000 and new["previous"][0]["id"] == c["id"]
    assert client.get(f"/api/contracts/{c['id']}", headers=admin).json()["status"] == "RENOUVELE"
    assert all(x["id"] != c["id"] for x in client.get("/api/contracts/alerts", headers=admin).json())
    assert client.post(f"/api/contracts/{c['id']}/renew", headers=admin, json={}).status_code == 409
    lst = client.get(f"/api/contracts?client_id={cl['id']}&status=RENOUVELE", headers=admin).json()
    assert [x["id"] for x in lst] == [c["id"]]

    # droits : la lecture seule consulte mais ne crée pas ; seul l'administrateur supprime
    client.post("/api/users", headers=admin, json={"username": "lect-ct", "role": "lecture", "password": "secret1"})
    client.post("/api/users", headers=admin, json={"username": "com-ct", "role": "commercial", "password": "secret1"})
    lect, com = login(client, "lect-ct", "secret1"), login(client, "com-ct", "secret1")
    assert client.get("/api/contracts/alerts", headers=lect).status_code == 200
    assert client.post("/api/contracts", headers=lect, json={"client_id": cl["id"], "start_date": d(0)}).status_code == 403
    assert client.post("/api/contracts", headers=com, json={"client_id": cl["id"], "start_date": d(0)}).status_code == 201
    assert client.delete(f"/api/contracts/{old['id']}", headers=com).status_code == 403
    assert client.delete(f"/api/contracts/{old['id']}", headers=admin).status_code == 200
