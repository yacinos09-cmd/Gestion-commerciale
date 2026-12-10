# RégieMédia — Architecture, modèle de données et plan d'action

## 1. Architecture technique recommandée

```
            Réseau local (LAN, Wi-Fi ou câble)
 ┌──────────────────────────────────────────────────────────┐
 │                                                          │
 │   POSTE SERVEUR (Windows ou macOS)                       │
 │   ┌────────────────────────────────────────────────┐     │
 │   │ RegieMedia (exécutable unique ou Python)       │     │
 │   │  ├─ Serveur web Uvicorn  (0.0.0.0:8000)        │     │
 │   │  ├─ API REST FastAPI     (/api/...)            │     │
 │   │  ├─ WebSocket temps réel (/ws)                 │     │
 │   │  ├─ Interface web        (/ fichiers statiques)│     │
 │   │  └─ SQLite en mode WAL   (data/regie.db)       │     │
 │   │       + sauvegardes auto (data/backups/)       │     │
 │   └────────────────────────────────────────────────┘     │
 │          ▲             ▲              ▲                  │
 │   http://IP-serveur:8000 (navigateur Chrome/Edge/Safari) │
 │   Poste Régie (Win)  Poste Prod (Mac)  Direction (Win)   │
 └──────────────────────────────────────────────────────────┘
```

| Couche | Choix | Pourquoi |
|---|---|---|
| Serveur | **Python 3.11+ / FastAPI / Uvicorn** | Identique sur Windows et macOS, très peu de dépendances, API documentée automatiquement (`/docs`). |
| Base de données | **SQLite en mode WAL** | Aucun serveur de base à installer ni à administrer : un seul fichier. Le mode WAL permet des lectures simultanées pendant les écritures, largement suffisant pour une régie (quelques dizaines de postes). Sauvegarde = copier un fichier. |
| Temps réel | **WebSocket** | Chaque modification est diffusée à tous les postes connectés, qui se rafraîchissent en moins d'une seconde. |
| Interface | **Application web monopage en JavaScript natif** (aucun framework, aucun CDN) | Fonctionne hors Internet, rien à compiler côté client, les postes n'installent rien : un navigateur suffit. |
| Sécurité | Mots de passe PBKDF2-SHA256 (200 000 itérations, sel), jetons de session aléatoires stockés hachés, contrôle des rôles **côté serveur** sur chaque route, journal d'audit. | |
| Distribution | **PyInstaller via GitHub Actions** | Un exécutable autonome pour Windows (`.exe`) et macOS, sans Python à installer. |

**Pourquoi pas PostgreSQL ou Electron ?** PostgreSQL impose un service à installer, des mises à jour et des sauvegardes spécifiques : c'est utile au-delà de ~50 utilisateurs simultanés, inutile ici. Le passage reste possible plus tard car tout l'accès aux données est centralisé dans `app/db.py`. Electron/Tauri ajouterait une application à installer et maintenir sur chaque poste sans gain réel : le navigateur fait déjà office de client léger.

## 2. Modèle de données

```
users ──< sessions
users ──< audit_log
clients ──< campaigns ──< spots >── productions
clients ──< productions ──< production_history
spots ──< placements >── slots
productions ──< production_voiceovers   (une ligne par langue)
users (commercial) ──< prospect_visits >── clients (facultatif : prospect)
mails ──< mail_files      (pages scannées, rangées dans data/courrier/AAAA/MM/JJ/REF/)
mails ──< mail_history    (progression du traitement)
mails >── clients, campaigns, spots (liens facultatifs), users (personne chargée du suivi)
settings (clé/valeur)
```

| Table | Champs clés |
|---|---|
| `users` | id, username (unique), full_name, password_hash, role (`admin`, `commercial`, `production`, `lecture`), active, must_change_password, color (couleur du commercial) |
| `sessions` | token_hash (PK), user_id → users, created_at, expires_at |
| `clients` | id, name, contact_name, email, phone, sector, address, notes, archived |
| `campaigns` | id, client_id → clients, name, description, start_date, end_date, budget, archived |
| `productions` | id, client_id → clients, campaign_id → campaigns, title, media (`TV`/`RADIO`), format, responsible, deadline, stage (`BRIEF` → `TOURNAGE` → `MONTAGE` → `VALIDATION` → `PRET`), brief, deliverables, notes, archived |
| `production_history` | id, production_id, user_id, from_stage, to_stage, comment, created_at |
| `slots` (créneaux / écrans) | id, media, category (`AVANT_JT`, `APRES_JT`, `PROGRAMME`, `RADIO`), name, start_time, end_time, capacity_sec, active, sort_order |
| `spots` | id, campaign_id → campaigns, production_id → productions (facultatif), media, reference, title, duration_sec, status (`EN_PRODUCTION`, `VALIDE`, `EN_COURS`, `TERMINE`), start_date, end_date, active_days (7 caractères, lundi→dimanche, ex. `1111100`), notes, archived |
| `placements` | id, spot_id → spots, slot_id → slots, passages_per_day — **unique (spot, créneau)** |
| `production_voiceovers` | production_id, lang (`AF` afar, `FR`, `AR`, `SO` somali, `EN`), required, recorded, recorded_at, recorded_by |
| `prospect_visits` | id, user_id → users (commercial), client_id → clients ou prospect_name, contact_name, phone, visit_date, visit_time, location, objective, status (`PREVUE`, `REALISEE`, `ANNULEE`), result (`BON`, `PROMESSE`, `MAUVAIS`), summary, next_step, follow_up_date |
| `mails` | id, reference (`CR-AAAA-NNNN`), received_date, sender, client_id, subject, description, notes, source_type (`SCAN` / `TEXTE`), text_content, priority (`NORMALE` / `URGENTE`), stage (`RECU` → `ATTRIBUE` → `EN_COURS` → `ATTENTE` → `TRAITE`), assignee_id → users, due_date, campaign_id, spot_id, folder, created_by, archived |
| `mail_files` | id, mail_id, path (relatif au dossier courrier), original_name, mime, size, uploaded_by |
| `mail_history` | id, mail_id, user_id, from_stage, to_stage, comment, created_at |
| `audit_log` | id, user_id, action, entity, entity_id, details, created_at |
| `settings` | key, value (nom de la station, seuils d'alerte) |

**Règles calculées par le serveur**

- *Statut effectif d'un spot* : `TERMINE` si la date de fin est passée ; `EN_COURS` si validé et dans sa période ; sinon le statut saisi.
- *Alerte de sortie d'antenne* : `expire`, `aujourd'hui`, `≤ 3 j`, `≤ 7 j`, `ok` selon `end_date − aujourd'hui`.
- *Retard de production* : échéance dépassée et étape ≠ `PRET`, ou échéance ≤ 3 jours.
- *Voix off* : une production en « Prêt antenne » avec des voix off prévues mais non enregistrées déclenche une confirmation.
- *Prospection* : un rendez-vous passé sans compte rendu apparaît « Compte rendu à saisir » ; seul le commercial concerné (ou un administrateur) peut le compléter.
- *Courrier* : un courrier attribué passe automatiquement à l'étape « Attribué » et la personne reçoit une notification en temps réel ; échéance dépassée = « en retard ». Changer la date de réception déplace le dossier des scans pour respecter le rangement par date. Les photos prises au téléphone sont réduites (≈ 2200 px, JPEG) avant l'envoi pour rester légères sur le Wi-Fi.
- *Contrôles du planning* : période invalide (fin < début), spot programmé mais non validé, production liée pas prête à antenne, support du spot ≠ support du créneau, dépassement de la capacité d'un écran (secondes cumulées par jour).

## 3. Rôles et droits (RBAC)

| Action | Admin | Commercial | Production | Lecture |
|---|:-:|:-:|:-:|:-:|
| Tableau de bord, planning, consultations | ✔ | ✔ | ✔ | ✔ |
| Clients, campagnes, spots, programmation | ✔ | ✔ | – | – |
| Créer une fiche de production | ✔ | ✔ | ✔ | – |
| Avancer les étapes, brief, livrables | ✔ | ✔ | ✔ | – |
| Cocher les voix off enregistrées | ✔ | ✔ | ✔ | – |
| Planifier ses rendez-vous de prospection et saisir ses comptes rendus | ✔ (pour tous) | ✔ (les siens) | – | – |
| Consulter le planning de prospection | ✔ | ✔ | ✔ | ✔ |
| Enregistrer un courrier, ajouter des scans, faire avancer son traitement | ✔ | ✔ | ✔ | – |
| Consulter et rechercher le courrier | ✔ | ✔ | ✔ | ✔ |
| Archiver / supprimer | ✔ | – | – | – |
| Utilisateurs, créneaux, paramètres, sauvegardes, journal | ✔ | – | – | – |

## 4. Plan d'action

1. **MVP (cette version)** — authentification et rôles, clients, campagnes, spots TV/Radio, créneaux (Avant JT, Après JT, Dans les programmes, tranches radio), productions avec étapes, tableau de bord avec alertes, planning jour/semaine/mois, détection des incohérences, temps réel, sauvegardes automatiques, exécutables Windows/macOS.
2. **V1.1 (livrée)** — planning de prospection avec comptes rendus et code couleur, couleur par commercial, suivi des voix off en 5 langues, impression des plannings.
3. **V1.2 (livrée)** — gestion du courrier arrivé (scan au téléphone ou texte collé, rangement par date, suivi, liens campagne/spot), interface utilisable sur téléphone.
4. **V1.3** — journal de diffusion réelle (spot diffusé / non diffusé par écran, import des conducteurs d'antenne), export PDF/Excel du planning et des ordres de passage.
5. **V1.4** — facturation : tarifs par écran, devis, bons de commande, état de facturation par campagne.
6. **V1.5** — pièces jointes (briefs, fichiers audio/vidéo de validation), notifications de renouvellement par e-mail.
7. **Au-delà** — passage à PostgreSQL si le nombre de postes dépasse ~50, HTTPS avec certificat interne, annuaire LDAP/Active Directory.
