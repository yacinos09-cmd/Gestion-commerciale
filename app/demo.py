"""Données de démonstration (option --demo) pour tester immédiatement l'application."""
from __future__ import annotations

import struct
import zlib
from datetime import date, timedelta

from . import config, db
from .security import hash_password


def seed_demo() -> bool:
    """Insère des données d'exemple si la base ne contient encore aucun client."""
    with db.session() as conn:
        if conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]:
            return False
        t = date.today()

        def d(n: int) -> str:
            return (t + timedelta(days=n)).isoformat()

        jobs = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM ref_items WHERE kind = 'job_titles'")}
        users = [("regie", "Sarah Commerciale", "commercial", "Chef de publicité", None),
                 ("ahmed", "Ahmed Daoud", "commercial", "Commercial terrain", "clients,prospection,courrier"),
                 ("fatouma", "Fatouma Ibrahim", "commercial", "Commercial terrain", "clients,prospection,courrier"),
                 ("prod", "Karim Monteur", "production", "Réalisateur / monteur", None),
                 ("direction", "Directeur Général", "lecture", "Direction", None)]
        used = {r[0] for r in conn.execute("SELECT color FROM users")}
        for u, n, r, job, perms in users:
            conn.execute("INSERT OR IGNORE INTO users(username, full_name, password_hash, role, color, job_title_id,"
                         " permissions) VALUES (?,?,?,?,?,?,?)",
                         (u, n, hash_password("demo123"), r, db.next_color(used), jobs.get(job),
                          perms if perms is not None else ",".join(config.ROLE_DEFAULT_PERMISSIONS[r])))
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

        slot = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM slots")}
        prods = [
            # client, campagne, titre, support, format, responsable, échéance, étape, réf., durée,
            # début et fin de diffusion, jours, écrans (passages / jour)
            (cids[0], kids[0], "Crédit Habitat — 30s", "TV", "Spot 30 s", "Karim", d(-35), "PRET", "BH-TV-01", 30,
             d(-30), d(30), "1111111", [("Avant JT 20h", 1), ("Après JT 13h", 1)]),
            (cids[1], kids[1], "5G Illimité — 30s", "TV", "Spot 30 s", "Karim", d(-25), "PRET", "TM-TV-01", 30,
             d(-20), d(5), "1111111", [("Avant JT 20h", 2), ("Coupure prime time", 2)]),
            (cids[1], kids[1], "5G Illimité — jingle radio", "RADIO", "Jingle", "Studio B", d(-24), "PRET", "TM-RD-01", 20,
             d(-20), d(0), "1111100", [("Matinale", 3), ("Drive time", 3)]),
            (cids[3], kids[3], "Été hydraté — 15s", "RADIO", "Spot 15 s", "Studio A", d(-65), "PRET", "EP-RD-01", 15,
             d(-60), d(2), "1111111", [("Mi-journée", 2)]),
            (cids[2], kids[2], "Promos Noël — 45s", "TV", "Spot 45 s", "Karim", d(2), "MONTAGE", "SM-TV-01", 45,
             d(-2), d(20), "1111111", [("Après JT 20h", 2), ("Avant JT 20h", 2)]),
            (cids[2], kids[2], "Promos Noël — radio", "RADIO", "Spot 30 s", "Studio A", d(-12), "PRET", "SM-RD-01", 30,
             d(-10), d(20), "0000011", [("Matinale", 2), ("Soirée", 1)]),
            (cids[4], kids[4], "Vaccination — spot TV", "TV", "Spot 30 s", "Équipe réalisation", d(-1), "TOURNAGE",
             "MS-TV-01", 30, d(5), d(60), "1111111", [("Avant JT 13h", 1)]),
            (cids[4], kids[4], "Vaccination — message radio", "RADIO", "Spot 30 s", "Studio A", d(6), "BRIEF", "MS-RD-01",
             30, None, None, "1111111", []),
            (cids[3], kids[3], "Habillage radio Eau Pure", "RADIO", "Jingle", "Studio A", d(10), "VALIDATION", "", 10,
             None, None, "1111111", []),
            (cids[0], None, "Crédit Auto — ancienne campagne", "RADIO", "Spot 30 s", "Studio A", d(-45), "PRET",
             "BH-RD-00", 30, d(-40), d(-3), "1111111", [("Drive time", 1)]),
        ]
        pids = []
        for p in prods:
            cur = conn.execute(
                "INSERT INTO productions(client_id, campaign_id, title, media, format, responsible, deadline, stage,"
                " reference, duration_sec, start_date, end_date, active_days, brief)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'Brief transmis par la régie commerciale.')", p[:13])
            pids.append(cur.lastrowid)
            conn.execute("INSERT INTO production_history(production_id, user_id, to_stage, comment) VALUES (?,1,?,?)",
                         (cur.lastrowid, p[7], "Import démo"))
            for name, n in p[13]:
                conn.execute("INSERT INTO placements(production_id, slot_id, passages_per_day) VALUES (?,?,?)",
                             (cur.lastrowid, slot[name], n))
        # Vidéos qui reviennent : chaque mois du 15 au 20, et pendant le Ramadan chaque année
        ramadan = conn.execute("SELECT id FROM annual_events WHERE name = 'Ramadan'").fetchone()
        for client, title, media, ref, start, end, kind, rf, rt, ev, places in (
            (cids[0], "Virement des salaires — 20s", "TV", "BH-TV-02", d(-60), d(300), "MENSUEL", 15, 20, None,
             [("Après JT 13h", 1), ("Avant JT 20h", 1)]),
            (cids[2], "Offre spéciale Ramadan — 30s", "TV", "SM-TV-02", d(0), d(500), "EVENEMENT", None, None,
             ramadan[0] if ramadan else None, [("Après JT 20h", 2)]),
        ):
            if kind == "EVENEMENT" and not ev:
                continue
            cur = conn.execute(
                "INSERT INTO productions(client_id, title, media, format, responsible, stage, reference, duration_sec,"
                " start_date, end_date, recur_kind, recur_from, recur_to, recur_event_id, brief)"
                " VALUES (?,?,?,?,?,'PRET',?,?,?,?,?,?,?,?, 'Vidéo récurrente demandée par le client.')",
                (client, title, media, "Spot 30 s", "Karim", ref, 30 if "30s" in title else 20, start, end, kind, rf, rt, ev))
            for name, n in places:
                conn.execute("INSERT INTO placements(production_id, slot_id, passages_per_day) VALUES (?,?,?)",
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
              (pids[4], "FR", 1, 1), (pids[4], "SO", 1, 0), (pids[4], "AF", 1, 0),
              (pids[6], "FR", 1, 0), (pids[6], "AR", 1, 0), (pids[6], "SO", 1, 0), (pids[6], "AF", 1, 0),
              (pids[6], "EN", 1, 0)]
        for pid, lang, req, rec in vo:
            conn.execute("INSERT INTO production_voiceovers(production_id, lang, required, recorded, recorded_at,"
                         " recorded_by) VALUES (?,?,?,?,?,?)",
                         (pid, lang, req, rec, (t.isoformat() + " 10:00:00") if rec else None, "Studio A" if rec else ""))
        # Courrier arrivé : quelques courriers scannés et un texte collé, à différentes étapes
        mails = [
            ("CR-{y}-0001", d(-41), "Banque Horizon", cids[0], "Contrat annuel d'espace publicitaire 2026",
             "Contrat signé, à classer.", "SCAN", "", "NORMALE", "TRAITE", "regie", d(-35), kids[0]),
            ("CR-{y}-0002", d(-26), "TeleMobile", cids[1], "Facture de diffusion — octobre",
             "Facture payée le 15.", "SCAN", "", "NORMALE", "TRAITE", "ahmed", d(-20), kids[1]),
            ("CR-{y}-0003", d(-12), "Association des radios", None, "Calendrier des écrans du Ramadan",
             "Information transmise à la programmation.", "TEXTE",
             "Le calendrier des écrans spéciaux est joint. Merci de confirmer vos réservations avant la fin du mois.",
             "NORMALE", "TRAITE", "prod", d(-8), None),
            ("CR-{y}-0004", d(-5), "Banque Horizon", cids[0], "Bon de commande — prolongation campagne habitat",
             "Commande de 4 semaines supplémentaires en TV.", "SCAN", "", "URGENTE", "TRAITE", "regie", d(-2), kids[0]),
            ("CR-{y}-0005", d(-3), "TeleMobile", cids[1], "Demande de visuels pour le spot 5G",
             "Le client demande une nouvelle version avec le logo 2027.", "SCAN", "", "NORMALE", "EN_COURS", "prod", d(1), kids[1]),
            ("CR-{y}-0006", d(-1), "Ministère de la Santé", cids[4], "Validation du message de vaccination",
             "Retour du ministère sur le script, à intégrer avant tournage.", "TEXTE",
             "Madame, Monsieur,\n\nNous validons le script du message de sensibilisation sous réserve de remplacer "
             "la dernière phrase par la mention officielle du ministère.\n\nCordialement,\nService communication",
             "URGENTE", "ATTRIBUE", "prod", d(0), kids[4]),
            ("CR-{y}-0007", d(0), "Hôtel Kempinski", None, "Invitation — soirée des annonceurs",
             "Invitation pour la direction commerciale.", "SCAN", "", "NORMALE", "RECU", None, None, None),
        ]
        stages = ["RECU", "ATTRIBUE", "EN_COURS", "ATTENTE", "TRAITE"]
        mail_prod = {"0005": pids[1], "0006": pids[6], "0004": pids[0]}
        for ref, day, sender, cl, subject, desc, src, text, prio, stage, who, due, camp in mails:
            ref = ref.format(y=day[:4])
            folder = f"{day[:4]}/{day[5:7]}/{day[8:10]}/{ref}"
            cur = conn.execute(
                "INSERT INTO mails(reference, received_date, sender, client_id, subject, description, source_type,"
                " text_content, priority, stage, assignee_id, due_date, campaign_id, production_id, folder, created_by)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                (ref, day, sender, cl, subject, desc, src, text, prio, stage, uid.get(who) if who else None, due, camp,
                 mail_prod.get(ref[-4:]), folder))
            mid = cur.lastrowid
            if ref.endswith(("0001", "0002", "0003")):  # anciens courriers traités : classés aux archives
                conn.execute("UPDATE mails SET archived = 1, archived_at = ?, archived_by = 'Administrateur' WHERE id = ?",
                             (f"{d(-5) if ref.endswith('0003') else d(-15)} 17:30:00", mid))
            for st in stages[: stages.index(stage) + 1]:
                conn.execute("INSERT INTO mail_history(mail_id, user_id, from_stage, to_stage, comment) VALUES (?,1,NULL,?,?)",
                             (mid, st, "Import démo"))
            path = config.MAIL_DIR / folder
            path.mkdir(parents=True, exist_ok=True)
            if src == "SCAN":
                for page in (1, 2) if stage != "RECU" else (1,):
                    f = path / f"page-{page:02d}.png"
                    f.write_bytes(_demo_page())
                    conn.execute("INSERT INTO mail_files(mail_id, path, original_name, mime, size, uploaded_by)"
                                 " VALUES (?,?,?,?,?,?)", (mid, f"{folder}/{f.name}", f.name, "image/png", f.stat().st_size, "démo"))
            else:
                f = path / "texte-du-courrier.txt"
                f.write_text(text, encoding="utf-8")
                conn.execute("INSERT INTO mail_files(mail_id, path, original_name, mime, size, uploaded_by)"
                             " VALUES (?,?,?,?,?,?)", (mid, f"{folder}/{f.name}", f.name, "text/plain; charset=utf-8",
                                                       f.stat().st_size, "texte collé"))
        conn.commit()
    return True


def _demo_page(w: int = 420, h: int = 594) -> bytes:
    """Petite image PNG imitant une page de courrier (en-tête et lignes de texte), sans dépendance."""
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            v = 255
            if 40 <= y < 70 and 40 <= x < 180:
                v = 40  # en-tête
            elif y > 120 and (y - 120) % 22 < 6 and 40 <= x < (w - 40 - ((y // 22) % 4) * 35):
                v = 150  # lignes de texte
            raw.append(v)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))
