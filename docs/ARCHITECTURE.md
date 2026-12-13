# STC 3.0 (Service Technico-Commercial) — Architecture, modèle de données et plan d'action

## 1. Architecture technique recommandée

```
            Réseau local (LAN, Wi-Fi ou câble)
 ┌──────────────────────────────────────────────────────────┐
 │                                                          │
 │   POSTE SERVEUR (Windows ou macOS)                       │
 │   ┌────────────────────────────────────────────────┐     │
 │   │ STC 3.0 (exécutable unique ou Python)          │     │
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
| Temps réel | **WebSocket** | Chaque modification est diffusée à tous les postes connectés, qui se rafraîchissent en moins d'une seconde. Les messages privés et les réunions ne sont envoyés qu'à leurs destinataires. |
| Comptes rendus PDF | **ReportLab** | Génération côté serveur, polices du système (accents et caractères non latins). |
| Interface | **Application web monopage en JavaScript natif** (aucun framework, aucun CDN) | Fonctionne hors Internet, rien à compiler côté client, les postes n'installent rien : un navigateur suffit. |
| Sécurité | Mots de passe PBKDF2-SHA256 (200 000 itérations, sel), jetons de session aléatoires stockés hachés, contrôle des rôles **côté serveur** sur chaque route, journal d'audit. | |
| Distribution | **PyInstaller via GitHub Actions** | Un exécutable autonome pour Windows (`.exe`) et macOS, sans Python à installer. |

**Pourquoi pas PostgreSQL ou Electron ?** PostgreSQL impose un service à installer, des mises à jour et des sauvegardes spécifiques : c'est utile au-delà de ~50 utilisateurs simultanés, inutile ici. Le passage reste possible plus tard car tout l'accès aux données est centralisé dans `app/db.py`. Electron/Tauri ajouterait une application à installer et maintenir sur chaque poste sans gain réel : le navigateur fait déjà office de client léger.

## 2. Modèle de données

```
users ──< sessions
users >── profiles (role = code du profil)
users ──< chat_messages (conv = dm:<id1>:<id2> ou m:<réunion>) ; chat_reads (dernier message lu par conversation)
meetings ──< meeting_members >── users (joined_at = présent) ; meetings ──< chat_messages (conv m:<id>)
users ──< audit_log
clients ──< campaigns ──< productions (campagne facultative)
clients ──< annual_contracts ──> annual_contracts (renewed_by_id : contrat qui le renouvelle)
clients ──< productions ──< production_history
productions ──< placements >── slots      (programmation à l'antenne)
productions ──< production_voiceovers   (une ligne par langue)
users (commercial) ──< prospect_visits >── clients (facultatif : prospect)
mails ──< mail_files      (pages scannées, rangées dans data/courrier/AAAA/MM/JJ/REF/)
mails ──< mail_history    (progression du traitement)
mails >── clients, campaigns, productions (liens facultatifs), users (personne chargée du suivi)
diffusion_days ──< diffusion_log   (historique figé du planning : jour × écran × production)
prospect_visits ──< visit_history  (reports, annulations, comptes rendus successifs)
ref_items          (listes de référence : supports, slot_categories, formats, voice_langs, job_titles)
users >── ref_items (job_titles)
annual_events ──< event_overrides  (dates corrigées par année)
settings (clé/valeur)
```

| Table | Champs clés |
|---|---|
| `users` | id, username (unique), full_name, password_hash, avatar (photo de profil, fichier dans data/avatars ; vide = initiales), role (code du profil : `admin`, `commercial`, `production`, `lecture` ou profil créé par l'administrateur), permissions (droits cochés, ex. `clients,diffusion,prospection`), job_title_id → ref_items (fonction), active, must_change_password, color (couleur du commercial) |
| `profiles` | code (PK, stable), name (modifiable), permissions (droits proposés par défaut), builtin (profil d'origine), sort_order |
| `chat_messages` | id, conv (`dm:<id1>:<id2>` ou `m:<id réunion>`), sender_id → users, kind (`msg` / `system`), body, file_path (relatif à data/messagerie), file_name, file_mime, file_size, created_at |
| `chat_reads` | user_id, conv, last_id (dernier message lu : compteur de non lus) |
| `meetings` | id, title (« Réunion du service commercial »), agenda, created_by, started_at, duration_min, ends_at, ended_at, ended_by, status (`EN_COURS` / `TERMINEE`), pdf_path (relatif à data/reunions) |
| `meeting_members` | meeting_id, user_id, joined_at (présent : a ouvert la réunion ou écrit pendant la réunion) |
| `sessions` | token_hash (PK), user_id → users, created_at, expires_at |
| `clients` | id, name, contact_name, email, phone, sector, address, notes, archived |
| `campaigns` | id, client_id → clients, name, description, start_date, end_date, budget, archived |
| `annual_contracts` | id, client_id → clients, reference, title, start_date, end_date, amount, notice_days (préavis d'alerte, 60 j par défaut), notes, renewed_by_id → annual_contracts, archived |
| `productions` | id, client_id → clients, campaign_id → campaigns, title, media (code d'un support), format, duration_sec, reference, responsible, deadline, stage (`BRIEF` → `TOURNAGE` → `MONTAGE` → `VALIDATION` → `PRET`), brief, deliverables, notes, **diffusion** : start_date, end_date, active_days (7 caractères, lundi→dimanche, ex. `1111100`), diffusion_notes, **répétition** : recur_kind (`''` tous les jours, `MENSUEL`, `EVENEMENT`), recur_from / recur_to (jours du mois), recur_event_id → annual_events ; archived |
| `production_history` | id, production_id, user_id, from_stage, to_stage, comment, created_at |
| `slots` (créneaux / écrans) | id, media (code support), category (code de position : `AVANT_JT`, `APRES_JT`, `PROGRAMME`, `RADIO`…), name, start_time, end_time, capacity_sec, active, sort_order |
| `placements` | id, production_id → productions, slot_id → slots, passages_per_day — **unique (production, créneau)** |
| `production_voiceovers` | production_id, lang (code de langue : `AF` afar, `FR`, `AR`, `SO` somali, `EN`…), required, recorded, recorded_at, recorded_by |
| `prospect_visits` | id, user_id → users (commercial), client_id → clients ou prospect_name, contact_name, phone, visit_date, visit_time, location, objective, status (`PREVUE`, `REALISEE`, `ANNULEE`), result (`BON`, `PROMESSE`, `MAUVAIS`), summary, next_step, follow_up_date |
| `mails` | id, reference (`CR-AAAA-NNNN`), received_date, sender, client_id, subject, description, notes, source_type (`SCAN` / `TEXTE`), text_content, priority (`NORMALE` / `URGENTE`), stage (`RECU` → `ATTRIBUE` → `EN_COURS` → `ATTENTE` → `TRAITE`), assignee_id → users, due_date, campaign_id, production_id, folder, created_by, archived, archived_at, archived_by |
| `mail_files` | id, mail_id, path (relatif au dossier courrier), original_name, mime, size, uploaded_by |
| `mail_history` | id, mail_id, user_id, from_stage, to_stage, comment, created_at |
| `diffusion_log` | day, slot_id + copie du créneau (nom, support, horaire, capacité), production_id + copie de la production (titre, référence, client, campagne, durée), passages, statut — une ligne par jour passé, écran et production |
| `diffusion_days` | day (jours déjà figés), frozen_at |
| `visit_history` | id, visit_id, user_id, action, details, created_at |
| `ref_items` | id, kind (`supports`, `slot_categories`, `formats`, `voice_langs`, `job_titles`), code (stable, sert de clé), name (modifiable), parent (support d'une position d'écran), duration_sec (format), color (support), sort_order, active |
| `annual_events` | id, name, kind (`FIXE` grégorien / `HIJRI`), month, day, duration_days, notice_days (préavis de notification), color, active, notes |
| `event_overrides` | event_id, occ_year (année grégorienne ou hégirienne), start_date corrigée, note, updated_by |
| `audit_log` | id, user_id, action, entity, entity_id, details, created_at |
| `settings` | key, value (nom de la station, seuils d'alerte, `chat_max_file_mb` : taille maximale d'une pièce jointe, 0 = sans limite) |

**Règles calculées par le serveur**

- *Statut de diffusion d'une production* (calculé) : `NON_PROGRAMMEE` sans période ; `TERMINEE` si la date de fin est passée ; `EN_PRODUCTION` si programmée mais pas à l'étape « Prêt antenne » ; `PROGRAMMEE` si prête et pas encore commencée ; `A_L_ANTENNE` sinon. « Prêt antenne » = bon à diffuser.
- *Événements annuels* : les fêtes hégiriennes sont calculées avec le calendrier hégirien arithmétique (cycle de 30 ans) ; une correction par année (`event_overrides`) remplace la date calculée. Une notification apparaît quand l'événement entre dans son préavis (`notice_days`, ex. 30 ou 60 jours) ou est en cours.
- *Diffusion répétée* : un jour est diffusé s'il est dans la période, que son jour de la semaine est coché et, selon la répétition, qu'il tombe entre recur_from et recur_to du mois (31 = dernier jour ; « du 25 au 5 » chevauche deux mois) ou pendant une occurrence de l'événement lié (dates corrigées comprises). Entre deux passages, la production est « en pause » et figure dans les prochaines entrées à l'antenne. Modifier ou corriger un événement fige d'abord l'historique ; un événement utilisé par une diffusion en cours ne peut pas être supprimé.
- *Contrats annuels* (calculé) : `A_VENIR`, `EN_COURS`, `A_RENOUVELER` (fin dans moins de `notice_days` jours), `EXPIRE`, `RENOUVELE`. Le tableau de bord affiche les contrats à renouveler et ceux expirés depuis moins de 30 jours sans renouvellement, avec les jours restants et le contact du client ; « Renouveler » crée le contrat suivant (du lendemain de la fin, pour un an) et arrête l'alerte.
- *Vidéos qui reviennent (échéance)* : pour une diffusion mensuelle, l'échéance affichée est le nombre de jours de passage restants dans la fenêtre du mois en cours (aujourd'hui compris), ou « Reprend le … » entre deux fenêtres ; même principe pendant un événement annuel. La vraie date de fin reste affichée dès qu'elle entre dans le seuil d'alerte, et ces vidéos ne comptent pas dans « Sortent d'antenne ≤ 7 j ».
- *Messagerie* : une conversation privée n'est lisible que par ses deux membres (messages et fichiers, contrôlé par le serveur) ; les messages sont poussés en temps réel aux seuls destinataires (WebSocket ciblé). Tous les messages sont enregistrés en base : un destinataire hors ligne les retrouve à sa connexion (`GET /api/chat/pending`, fenêtre « Pendant votre absence ») ; le poste vérifie aussi toutes les 30 s les messages arrivés pendant une coupure. Accusés de lecture à partir de `chat_reads` (dernier message lu par l'autre membre). Taille des pièces jointes : `chat_max_file_mb` (0 = sans limite), contrôlée par le serveur pendant l'envoi.
- *Réunions* : lancées par un utilisateur ayant le droit `reunions` ; la durée est fixée par l'administrateur (sinon 60 min par défaut) qui peut la modifier ou terminer la réunion ; le serveur termine automatiquement les réunions dont la durée est écoulée (vérification toutes les 15 s). À la fin, le compte rendu PDF est créé (présents = participants ayant rejoint la réunion). Il est lisible par les participants, l'administrateur et les titulaires du droit `reunions`.
- *Listes de référence* : un élément utilisé ne peut pas être supprimé (on le désactive) ; renommer un format met à jour les productions ; le code d'un support ne change jamais.
- *Alerte de sortie d'antenne* : `expire`, `aujourd'hui`, `≤ 3 j`, `≤ 7 j`, `ok` selon `end_date − aujourd'hui`.
- *Retard de production* : échéance dépassée et étape ≠ `PRET`, ou échéance ≤ 3 jours.
- *Voix off* : une production en « Prêt antenne » avec des voix off prévues mais non enregistrées déclenche une confirmation.
- *Prospection* : un rendez-vous passé sans compte rendu apparaît « Compte rendu à saisir » ; seul le commercial concerné (ou un administrateur) peut le compléter.
- *Courrier* : un courrier attribué passe automatiquement à l'étape « Attribué » et la personne reçoit une notification en temps réel ; échéance dépassée = « en retard ». Changer la date de réception déplace le dossier des scans pour respecter le rangement par date. Les photos prises au téléphone sont réduites (≈ 2200 px, JPEG) avant l'envoi pour rester légères sur le Wi-Fi.
- *Historique du planning de diffusion* : à chaque consultation du planning et avant toute modification d'une production (fiche, étape, diffusion, archivage, suppression) ou d'un créneau, les jours passés pas encore figés sont recopiés dans `diffusion_log` (noms compris). Les jours passés s'affichent ensuite depuis cet historique, les jours à venir sont calculés en direct. Une programmation saisie après coup avec des dates passées est ajoutée à l'historique ; l'administrateur peut recalculer une période passée (`POST /api/planning/history/rebuild`).
- *Historique de prospection* : chaque création, déplacement, annulation, changement de commercial ou correction de compte rendu est noté dans `visit_history` (l'ancien compte rendu y est conservé). Un rendez-vous passé, annulé ou avec compte rendu ne peut pas être supprimé, sauf par un administrateur.
- *Archives du courrier* : un courrier n'est archivé qu'une fois « Traité » (l'administrateur peut tout archiver) ; il reste consultable, cherchable et ses fichiers restent dans leur dossier daté. L'explorateur `/api/mails/browse` et `/api/mails/raw` lisent le dossier courrier sans jamais en sortir ; la corbeille n'est visible que par l'administrateur.
- *Contrôles du planning* : période invalide (fin < début), production programmée mais pas « Prêt antenne », support de la production ≠ support de l'écran, dépassement de la capacité d'un écran (secondes cumulées par jour).

## 3. Fonctions et droits

Depuis la v1.4, l'administrateur attribue à chaque personne une **fonction** (intitulé de poste, liste modifiable) et **coche ses droits** un par un. Le profil ne fait que proposer des droits par défaut ; le serveur contrôle le droit à chaque action (`require_perm`). Depuis la v1.7, l'administrateur crée ses propres profils (table `profiles`) et peut supprimer tout profil sauf Administrateur : si des utilisateurs l'ont, il choisit le profil de remplacement (leurs droits cochés sont conservés).

| Droit (`permissions`) | Ce qu'il autorise | Défaut Commercial | Défaut Production |
|---|---|:-:|:-:|
| `clients` | créer / modifier clients et campagnes | ✔ | – |
| `productions` | créer / modifier les productions, étapes, voix off | ✔ | ✔ |
| `diffusion` | programmer la diffusion (période, jours, écrans), l'arrêter | ✔ | – |
| `prospection` | avoir un planning de prospection, gérer ses rendez-vous et comptes rendus | ✔ | – |
| `courrier` | enregistrer, traiter et archiver le courrier arrivé | ✔ | ✔ |
| `evenements` | gérer les événements annuels et corriger leurs dates | – | – |
| `reunions` | lancer une réunion par chat, consulter tous les comptes rendus PDF | ✔ | – |

- **Administrateur** : tous les droits, plus utilisateurs, listes de référence, créneaux, paramètres, sauvegardes, journal, archivage / suppression, recalcul de l'historique du planning.
- **Lecture seule / Direction** : consultation de tout, aucun droit de modification.
- Tout le monde consulte le tableau de bord, les plannings, les productions, le courrier et les événements.

## 4. Plan d'action

1. **MVP (v1.0)** — authentification et rôles, clients, campagnes, spots TV/Radio, créneaux (Avant JT, Après JT, Dans les programmes, tranches radio), productions avec étapes, tableau de bord avec alertes, planning jour/semaine/mois, détection des incohérences, temps réel, sauvegardes automatiques, exécutables Windows/macOS.
2. **V1.1 (livrée)** — planning de prospection avec comptes rendus et code couleur, couleur par commercial, suivi des voix off en 5 langues, impression des plannings.
3. **V1.2 (livrée)** — gestion du courrier arrivé (scan au téléphone ou texte collé, rangement par date, suivi, liens campagne/production), interface utilisable sur téléphone.
4. **V1.3 (livrée)** — archives du courrier consultables (liste, recherche, explorateur du dossier courrier), historique figé du planning de diffusion, historique complet du planning de prospection.
5. **V1.4 (livrée)** — fusion spot / production (la production porte sa programmation à l'antenne), événements annuels (dates fixes et calendrier hégirien, corrections, notifications 1 à 2 mois avant), fonctions et droits par personne modifiables par l'administrateur, listes de référence (supports, positions d'écran, formats, langues, intitulés de poste). Les bases existantes sont converties automatiquement au premier démarrage (chaque spot rejoint sa production ou en devient une).
6. **V1.5 (livrée)** — vidéos qui reviennent : diffusion certains jours de chaque mois ou pendant un événement annuel ; événements à venir présentés en cartes en bas du tableau de bord.
7. **V1.6 (livrée)** — contrats annuels des clients avec alerte de renouvellement sur le tableau de bord.
8. **V1.7 (livrée)** — impression du planning du jour en tableau récapitulatif (client, vidéo, début, sortie d'antenne, durée totale, totaux par catégorie d'écran), affichage sur téléphone sans défilement horizontal, profils créés et supprimés par l'administrateur.
9. **STC 3.0 (livrée)** — nouveau nom et logo STC, messagerie entre utilisateurs avec fichiers, réunions par chat (durée et fin par l'administrateur, compte rendu PDF), échéance mensuelle des vidéos qui reviennent.
10. **3.1** — journal de diffusion réelle (diffusé / non diffusé par écran, import des conducteurs d'antenne), export PDF/Excel du planning et des ordres de passage.
11. **3.2** — facturation : tarifs par écran, devis, bons de commande, état de facturation par campagne.
12. **3.3** — pièces jointes (briefs, fichiers audio/vidéo de validation), notifications de renouvellement par e-mail.
13. **Au-delà** — passage à PostgreSQL si le nombre de postes dépasse ~50, HTTPS avec certificat interne, annuaire LDAP/Active Directory.
