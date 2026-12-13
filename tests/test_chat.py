"""Tests de la messagerie (messages, fichiers, non lus) et des réunions (durée, fin, PDF, droits)."""
from __future__ import annotations

import os
import sqlite3
import tempfile
from datetime import date, datetime, timedelta

import pytest

os.environ.setdefault("REGIE_DATA_DIR", tempfile.mkdtemp(prefix="regie-test-chat-"))

from fastapi.testclient import TestClient  # noqa: E402

from app import chat, config, db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def team(client):
    admin = login(client, "admin", "admin")
    ids = {}
    for name, role in (("chat-a", "commercial"), ("chat-b", "commercial"), ("chat-c", "production")):
        r = client.post("/api/users", headers=admin, json={"username": name, "full_name": name.upper(), "role": role,
                                                           "password": "secret1"})
        ids[name] = r.json()["id"]
    return admin, ids, {n: login(client, n, "secret1") for n in ids}


def test_direct_messages_and_files(client, team):
    admin, ids, h = team
    a, b, c = h["chat-a"], h["chat-b"], h["chat-c"]
    r = client.post(f"/api/chat/dm/{ids['chat-b']}", headers=a, data={"body": "Bonjour B"})
    assert r.status_code == 201, r.text
    r = client.post(f"/api/chat/dm/{ids['chat-b']}", headers=a, data={"body": ""},
                    files={"file": ("devis client.pdf", b"%PDF-1.4 test", "application/pdf")})
    assert r.status_code == 201 and r.json()["has_file"] and r.json()["file_name"] == "devis client.pdf"
    fid = r.json()["id"]
    assert client.post(f"/api/chat/dm/{ids['chat-b']}", headers=a, data={"body": "  "}).status_code == 422
    # B voit 2 messages non lus, la conversation et le fichier
    assert client.get("/api/chat/unread", headers=b).json()["messages"] == 2
    conv = client.get("/api/chat/conversations", headers=b).json()
    assert conv[0]["user_id"] == ids["chat-a"] and conv[0]["unread"] == 2
    t = client.get(f"/api/chat/dm/{ids['chat-a']}", headers=b).json()
    assert [m["body"] for m in t["messages"]] == ["Bonjour B", ""]
    assert client.get("/api/chat/unread", headers=b).json()["messages"] == 0
    f = client.get(f"/api/chat/files/{fid}", headers=b)
    assert f.status_code == 200 and f.content == b"%PDF-1.4 test"
    # un tiers ne peut ni lire le fichier ni la conversation
    assert client.get(f"/api/chat/files/{fid}", headers=c).status_code == 403
    assert client.post(f"/api/chat/read?conv=dm:{min(ids['chat-a'], ids['chat-b'])}:{max(ids['chat-a'], ids['chat-b'])}",
                       headers=c).status_code == 403
    users = client.get("/api/chat/users", headers=c).json()
    assert {u["id"] for u in users} >= {ids["chat-a"], ids["chat-b"]} and ids["chat-c"] not in {u["id"] for u in users}


def test_meeting_duration_end_and_pdf(client, team):
    admin, ids, h = team
    a, b, c = h["chat-a"], h["chat-b"], h["chat-c"]
    # un utilisateur sans le droit « réunions » ne lance pas de réunion
    assert client.post("/api/meetings", headers=c, json={"member_ids": [ids["chat-a"]]}).status_code == 403
    # un commercial lance la réunion : durée par défaut (seul l'administrateur la fixe)
    r = client.post("/api/meetings", headers=a, json={"agenda": "Bilan de la semaine", "member_ids": [ids["chat-b"]],
                                                       "duration_min": 15})
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["duration_min"] == config.MEETING_DEFAULT_MIN and m["present"] == 1 and m["status"] == "EN_COURS"
    mid = m["id"]
    assert client.get(f"/api/meetings/{mid}", headers=c).status_code == 403
    # B rejoint (présent), écrit et envoie un fichier
    room = client.get(f"/api/meetings/{mid}", headers=b).json()
    assert room["present"] == 2
    assert client.post(f"/api/meetings/{mid}/messages", headers=b, data={"body": "Ventes en hausse de 12 %"}).status_code == 201
    assert client.post(f"/api/meetings/{mid}/messages", headers=b, data={"body": "Le tableau"},
                       files={"file": ("ventes.xlsx", b"xlsx", "application/vnd.ms-excel")}).status_code == 201
    # durée et fin : administrateur seulement
    assert client.put(f"/api/meetings/{mid}/duration", headers=a, json={"duration_min": 90}).status_code == 403
    r = client.put(f"/api/meetings/{mid}/duration", headers=admin, json={"duration_min": 90})
    assert r.status_code == 200 and r.json()["duration_min"] == 90
    assert client.get(f"/api/meetings/{mid}/pdf", headers=a).status_code == 409
    assert client.post(f"/api/meetings/{mid}/end", headers=a).status_code == 403
    r = client.post(f"/api/meetings/{mid}/end", headers=admin)
    assert r.status_code == 200 and r.json()["status"] == "TERMINEE"
    assert client.post(f"/api/meetings/{mid}/messages", headers=b, data={"body": "trop tard"}).status_code == 409
    pdf = client.get(f"/api/meetings/{mid}/pdf", headers=b)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and len(pdf.content) > 2000
    # les comptes rendus : participants et titulaires du droit « réunions » ; pas les autres
    assert client.get(f"/api/meetings/{mid}/pdf", headers=c).status_code == 403
    past = client.get("/api/meetings", headers=c).json()["past"]
    assert all(p["id"] != mid for p in past)
    admin_list = client.get("/api/meetings", headers=admin).json()
    assert any(p["id"] == mid and p["present"] == 2 for p in admin_list["past"])


def test_meeting_closes_when_time_is_over(client, team):
    admin, ids, h = team
    r = client.post("/api/meetings", headers=admin, json={"member_ids": [ids["chat-c"]], "duration_min": 5})
    mid = r.json()["id"]
    assert r.json()["duration_min"] == 5
    past = (datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
    with db.session() as conn:
        conn.execute("UPDATE meetings SET ends_at = ? WHERE id = ?", (past, mid))
        conn.commit()
        assert chat.finalize_due(conn) == 1
    m = client.get(f"/api/meetings/{mid}", headers=h["chat-c"]).json()
    assert m["status"] == "TERMINEE" and m["ended_by"] == "durée écoulée" and m["has_pdf"]
    assert client.get(f"/api/meetings/{mid}/pdf", headers=h["chat-c"]).status_code == 200


def test_monthly_video_shows_days_left_this_month(client, team):
    admin, ids, h = team
    cl = client.post("/api/clients", headers=admin, json={"name": "Client mensuel"}).json()
    slot = client.get("/api/slots", headers=admin).json()[0]
    p = client.post("/api/productions", headers=admin, json={"client_id": cl["id"], "title": "Spot du mois", "media": slot["media"],
                                                             "duration_sec": 30, "stage": "PRET"}).json()
    t = date.today()
    first, last = max(1, t.day - 2), min(28, t.day + 2)
    if last < t.day:
        first, last = t.day, t.day
    r = client.put(f"/api/productions/{p['id']}/diffusion", headers=admin, json={
        "start_date": (t - timedelta(days=40)).isoformat(), "end_date": (t + timedelta(days=300)).isoformat(),
        "active_days": "1111111", "recur_kind": "MENSUEL", "recur_from": first, "recur_to": last,
        "placements": [{"slot_id": slot["id"], "passages_per_day": 1}]})
    assert r.status_code == 200, r.text
    e = client.get(f"/api/productions/{p['id']}", headers=admin).json()["expiry"]
    assert e["cycle"] and e["cycle_left"] == last - t.day + 1 and "ce mois" in e["label"] or "Dernier jour" in e["label"]
    assert e["real"]["days_left"] == 300


def test_attachment_limit_set_by_admin(client, team):
    admin, ids, h = team
    a = h["chat-a"]
    big = b"x" * (2 * 1024 * 1024)
    # par défaut : aucune limite de taille
    assert client.get("/api/chat/settings", headers=a).json()["max_file_mb"] == 0
    r = client.post(f"/api/chat/dm/{ids['chat-b']}", headers=a, data={"body": ""}, files={"file": ("video.mp4", big, "video/mp4")})
    assert r.status_code == 201 and r.json()["file_size"] == len(big)
    # l'administrateur fixe 1 Mo : refusé au-delà ; seul l'administrateur peut régler
    assert client.put("/api/chat/settings", headers=a, json={"max_file_mb": 1}).status_code == 403
    assert client.put("/api/chat/settings", headers=admin, json={"max_file_mb": 1}).status_code == 200
    r = client.post(f"/api/chat/dm/{ids['chat-b']}", headers=a, data={"body": ""}, files={"file": ("video.mp4", big, "video/mp4")})
    assert r.status_code == 413 and "1 Mo" in r.json()["detail"]
    assert client.put("/api/chat/settings", headers=admin, json={"max_file_mb": 0}).status_code == 200


def test_profile_photo_and_initials(client, team):
    admin, ids, h = team
    a, b = h["chat-a"], h["chat-b"]
    assert client.get("/api/profile/me", headers=a).json()["avatar"] is None
    assert client.post("/api/profile/avatar", headers=a, files={"file": ("x.txt", b"hello", "text/plain")}).status_code == 422
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 200
    r = client.post("/api/profile/avatar", headers=a, files={"file": ("moi.jpg", jpeg, "image/jpeg")})
    assert r.status_code == 200 and r.json()["avatar"]
    img = client.get(f"/api/avatars/{ids['chat-a']}", headers=b)
    assert img.status_code == 200 and img.content == jpeg
    users = {u["id"]: u for u in client.get("/api/chat/users", headers=b).json()}
    assert users[ids["chat-a"]]["avatar"] and users[ids["chat-c"]]["avatar"] is None  # sans photo : initiales
    # un utilisateur ne change pas la photo d'un autre ; l'administrateur peut
    assert client.post(f"/api/profile/avatar?user_id={ids['chat-b']}", headers=a, files={"file": ("p.jpg", jpeg, "image/jpeg")}).status_code == 403
    assert client.post(f"/api/profile/avatar?user_id={ids['chat-b']}", headers=admin, files={"file": ("p.jpg", jpeg, "image/jpeg")}).status_code == 200
    assert client.delete("/api/profile/avatar", headers=a).json()["avatar"] is None
    assert client.get(f"/api/avatars/{ids['chat-a']}", headers=b).status_code == 404


def test_messages_waiting_for_offline_user_and_read_receipt(client, team):
    admin, ids, h = team
    a, c = h["chat-a"], h["chat-c"]
    # C n'est pas connecté : les messages l'attendent
    client.post(f"/api/chat/dm/{ids['chat-c']}", headers=a, data={"body": "Tu passes au studio ?"})
    client.post(f"/api/chat/dm/{ids['chat-c']}", headers=a, data={"body": "Réponds quand tu arrives"})
    pend = client.get("/api/chat/pending", headers=c).json()
    conv = next(x for x in pend["conversations"] if x["user_id"] == ids["chat-a"])
    assert conv["unread"] == 2 and conv["last"]["body"] == "Réponds quand tu arrives"
    # A voit que ses messages ne sont pas encore lus, puis lus quand C ouvre la conversation
    t = client.get(f"/api/chat/dm/{ids['chat-c']}", headers=a).json()
    last_id = t["messages"][-1]["id"]
    assert t["read_by_other"] < last_id
    client.get(f"/api/chat/dm/{ids['chat-a']}", headers=c)
    assert client.get(f"/api/chat/dm/{ids['chat-c']}", headers=a).json()["read_by_other"] >= last_id
    assert not [x for x in client.get("/api/chat/pending", headers=c).json()["conversations"] if x["user_id"] == ids["chat-a"]]
