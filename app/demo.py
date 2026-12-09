"""Données de démonstration (option --demo) pour tester immédiatement l'application."""
from __future__ import annotations

from datetime import date, timedelta

from . import db
from .security import hash_password


def seed_demo() -> bool:
    """Insère des données d'exemple si la base ne contient encore aucun client."""
    with db.session() as conn:
        if conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]:
            return False
        t = date.today()

        def d(n: int) -> str:
            return (t + timedelta(days=n)).isoformat()

        users = [("regie", "Sarah Commerciale", "commercial"), ("ahmed", "Ahmed Daoud", "commercial"),
                 ("fatouma", "Fatouma Ibrahim", "commercial"), ("prod", "Karim Monteur", "production"),
                 ("direction", "Directeur Général", "lecture")]
        used = {r[0] for r in conn.execute("SELECT color FROM users")}
        for u, n, r in users:
            conn.execute("INSERT OR IGNORE INTO users(username, full_name, password_hash, role, color) VALUES (?,?,?,?,?)",
                         (u, n, hash_password("demo123"), r, db.next_color(used)))
        uid = {r["username"]: r["id"] for r in conn.execute("SELECT id, username FROM users")}

        clients = [
            ("Banque Horizon", "M. Ali Hassan", "contact@horizon.dj", "+253 21 00 00 01", "Banque / Finance"),
            ("TeleMobile", "Mme Amina Omar", "marketing@telemobile.dj", "+253 21 00 00 02", "Télécoms"),
            ("SuperMarché Plus", "M. Idriss Farah", "pub@smplus.dj", "+253 21 00 00 03", "Grande distribution"),
            ("Eau Pure", "Mme Hodan Ali", "info@eaupure.dj", "+253 21 00 00 04", "Agroalimentaire"),
            ("Ministère de la Santé", "Service communication", "com@sante.gov.dj", "", "Institutionnel"),
        ]
        cids = []
        for c in clients:
            cur = conn.execute("INSERT INTO clients(name, contact_name, email, phone, sector) VALUES (?,?,?,?,?)", c)
            cids.append(cur.lastrowid)

        camps = [
            (cids[0], "Crédit Habitat Hiver", d(-30), d(30)),
            (cids[1], "Forfait 5G Illimité", d(-20), d(5)),
            (cids[2], "Promos de fin d'année", d(-10), d(20)),
            (cids[3], "Été hydraté", d(-60), d(2)),
            (cids[4], "Campagne vaccination", d(5), d(60)),
        ]
        kids = []
        for c in camps:
            cur = conn.execute("INSERT INTO campaigns(client_id, name, start_date, end_date) VALUES (?,?,?,?)", c)
            kids.append(cur.lastrowid)

        prods = [
            (cids[0], kids[0], "Spot TV Crédit Habitat 30s", "TV", "30s", "Karim", d(-12), "PRET"),
            (cids[1], kids[1], "Jingle radio 5G", "RADIO", "20s", "Studio B", d(-8), "PRET"),
            (cids[2], kids[2], "Spot Noël 45s", "TV", "45s", "Karim", d(2), "MONTAGE"),
            (cids[4], kids[4], "Spot vaccination TV", "TV", "30s", "Équipe réalisation", d(-1), "TOURNAGE"),
            (cids[4], kids[4], "Message radio vaccination", "RADIO", "30s", "Studio A", d(6), "BRIEF"),
            (cids[3], kids[3], "Habillage radio Eau Pure", "RADIO", "15s", "Studio A", d(10), "VALIDATION"),
        ]
        pids = []
        for p in prods:
            cur = conn.execute(
                "INSERT INTO productions(client_id, campaign_id, title, media, format, responsible, deadline, stage,"
                " brief) VALUES (?,?,?,?,?,?,?,?, 'Brief transmis par la régie commerciale.')", p)
            pids.append(cur.lastrowid)
            conn.execute("INSERT INTO production_history(production_id, user_id, to_stage, comment) VALUES (?,1,?,?)",
                         (cur.lastrowid, p[7], "Import démo"))

        slot = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM slots")}
        spots = [
            # campaign, prod, media, ref, title, dur, status, start, end, days, placements
            (kids[0], pids[0], "TV", "BH-TV-01", "Crédit Habitat — 30s", 30, "EN_COURS", d(-30), d(30), "1111111",
             [("Avant JT 20h", 1), ("Après JT 13h", 1)]),
            (kids[1], None, "TV", "TM-TV-01", "5G Illimité — 30s", 30, "EN_COURS", d(-20), d(5), "1111111",
             [("Avant JT 20h", 2), ("Coupure prime time", 2)]),
            (kids[1], pids[1], "RADIO", "TM-RD-01", "5G Illimité — jingle", 20, "EN_COURS", d(-20), d(0), "1111100",
             [("Matinale", 3), ("Drive time", 3)]),
            (kids[3], None, "RADIO", "EP-RD-01", "Été hydraté — 15s", 15, "EN_COURS", d(-60), d(2), "1111111",
             [("Mi-journée", 2)]),
            (kids[2], pids[2], "TV", "SM-TV-01", "Promos Noël — 45s", 45, "VALIDE", d(-2), d(20), "1111111",
             [("Après JT 20h", 2), ("Avant JT 20h", 2)]),
            (kids[2], None, "RADIO", "SM-RD-01", "Promos Noël — radio", 30, "EN_COURS", d(-10), d(20), "0000011",
             [("Matinale", 2), ("Soirée", 1)]),
            (kids[4], pids[3], "TV", "MS-TV-01", "Vaccination — 30s", 30, "EN_PRODUCTION", d(5), d(60), "1111111",
             [("Avant JT 13h", 1)]),
            (kids[0], None, "RADIO", "BH-RD-00", "Crédit Auto — ancienne campagne", 30, "EN_COURS", d(-40), d(-3),
             "1111111", [("Drive time", 1)]),
        ]
        for s in spots:
            cur = conn.execute(
                "INSERT INTO spots(campaign_id, production_id, media, reference, title, duration_sec, status, start_date,"
                " end_date, active_days) VALUES (?,?,?,?,?,?,?,?,?,?)", s[:10])
            for name, n in s[10]:
                conn.execute("INSERT INTO placements(spot_id, slot_id, passages_per_day) VALUES (?,?,?)",
                             (cur.lastrowid, slot[name], n))
        # Planning de prospection : rendez-vous passés (avec compte rendu) et à venir
        visits = [
            ("regie", cids[0], "", d(-6), "10:00", "Siège Banque Horizon", "Renouvellement campagne habitat",
             "BON", "Accord pour 4 semaines supplémentaires en TV, bon de commande attendu.", "Envoyer le devis"),
            ("regie", None, "Hôtel Kempinski", d(-4), "15:30", "Hôtel, salle de réunion", "Présentation offre radio",
             "PROMESSE", "Intéressés par la matinale, réponse après validation du budget 2027.", "Relancer dans 15 jours"),
            ("ahmed", cids[3], "", d(-3), "09:00", "Usine Eau Pure", "Campagne été 2027",
             "MAUVAIS", "Budget publicitaire gelé pour le premier semestre.", "Reprendre contact en mai"),
            ("ahmed", None, "Auto Plus Djibouti", d(-1), "11:00", "Concession", "Lancement nouveau modèle",
             None, "", ""),
            ("fatouma", cids[1], "", d(-2), "14:00", "TeleMobile, direction marketing", "Offre 5G fin d'année",
             "BON", "Prolongation de la campagne 5G validée, + spots radio.", "Créer les spots"),
            ("regie", None, "Pharmacie Centrale", d(0), "10:30", "Plateau du Serpent", "Première prise de contact",
             None, "", ""),
            ("ahmed", cids[2], "", d(1), "16:00", "SuperMarché Plus", "Promotions de janvier", None, "", ""),
            ("fatouma", None, "Air Djibouti", d(2), "09:30", "Aéroport", "Campagne nouvelles lignes", None, "", ""),
            ("regie", cids[4], "", d(3), "11:00", "Ministère", "Campagne de sensibilisation", None, "", ""),
            ("fatouma", None, "École Les Étoiles", d(5), "15:00", "Haramous", "Inscriptions rentrée", None, "", ""),
        ]
        for who, client, prospect, day, hour, place, obj, res, summary, nxt in visits:
            conn.execute(
                "INSERT INTO prospect_visits(user_id, client_id, prospect_name, visit_date, visit_time, location,"
                " objective, status, result, summary, next_step) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (uid[who], client, prospect, day, hour, place, obj, "REALISEE" if res else "PREVUE", res, summary, nxt))

        # Voix off prévues / enregistrées sur quelques productions
        vo = [(pids[0], "FR", 1, 1), (pids[0], "AR", 1, 1), (pids[0], "SO", 1, 1), (pids[0], "AF", 1, 1),
              (pids[2], "FR", 1, 1), (pids[2], "SO", 1, 0), (pids[2], "AF", 1, 0),
              (pids[3], "FR", 1, 0), (pids[3], "AR", 1, 0), (pids[3], "SO", 1, 0), (pids[3], "AF", 1, 0),
              (pids[3], "EN", 1, 0)]
        for pid, lang, req, rec in vo:
            conn.execute("INSERT INTO production_voiceovers(production_id, lang, required, recorded, recorded_at,"
                         " recorded_by) VALUES (?,?,?,?,?,?)",
                         (pid, lang, req, rec, (t.isoformat() + " 10:00:00") if rec else None, "Studio A" if rec else ""))
        conn.commit()
    return True
