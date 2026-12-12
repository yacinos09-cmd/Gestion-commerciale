# RégieMédia

Logiciel de **gestion de production audiovisuelle et de programmation publicitaire** pour la régie / le service commercial d'un média **TV & Radio**. Il fonctionne en **réseau local** : un poste (Windows ou macOS) fait office de serveur, tous les autres postes y accèdent avec un simple navigateur, et les données se mettent à jour en temps réel sur tous les écrans.

## Fonctionnalités

- **Tableau de bord** : productions à l'antenne (par support) avec leur **date de sortie d'antenne** et des alertes (expiré, aujourd'hui, ≤ 3 jours, ≤ 7 jours), productions en cours avec leur avancement (*Brief validé → Tournage/Enregistrement → Montage/Mixage → Validation client → Prêt antenne*), productions en retard, alertes de programmation, **notifications des événements annuels** qui approchent. Filtres par support, client et urgence.
- **Planning prévisionnel** jour / semaine / mois, par créneau : *Avant les Journaux*, *Après les Journaux*, *Dans les programmes* (TV), tranches radio et tout autre support ajouté par l'administrateur (Web, affichage…). Les **événements annuels** (fête nationale du 27 juin, Ramadan, Aïd…) sont marqués sur les jours concernés. Calcul de la saturation de chaque écran (secondes programmées / capacité). **Historique conservé** : chaque jour passé est figé tel qu'il était programmé ; on peut remonter dans le temps et retrouver les anciennes semaines même si une production a été modifiée, archivée ou supprimée depuis (l'administrateur peut recalculer une période pour corriger une erreur de saisie).
- **Impression du planning du jour** : un récapitulatif en tableau par catégorie d'écran (*Avant les Journaux*, *Après les Journaux*, *Dans les programmes*, radio…) avec client, nom de la vidéo, écrans, date de début, date de sortie d'antenne, durée, passages et **durée totale** ; sous chaque catégorie, le **total de la catégorie**, et en bas la **durée totale par catégorie** et de la journée. Ce récapitulatif remplace la grille dans le PDF du jour.
- **Contrôles automatiques** : période invalide, production programmée mais pas encore « Prêt antenne », écran incompatible avec le support, écran saturé, dates hors campagne.
- **Clients et campagnes** : fiche client avec ses productions, campagnes, rendez-vous et courriers.
- **Contrats annuels** : pour chaque client sous contrat, une référence, un objet, une **date de début et une date de fin** (un an par défaut), un montant et un préavis (2 mois par défaut). Dès qu'un contrat entre dans son préavis, il est **signalé en haut du tableau de bord** avec le **nombre de jours restants avant l'expiration**, le contact du client (téléphone, e-mail) et la suggestion de l'appeler pour le renouveler ; boutons « Renouveler » (crée le contrat de l'année suivante) et « Planifier un rendez-vous » (planning de prospection). Rappel à la connexion à moins de 15 jours, compteur dans le menu, contrats visibles sur la fiche client.
- **Productions & diffusion** (un seul élément depuis la v1.4 : il n'y a plus de « spot » séparé) : la production garde toutes ses propriétés — support, format, durée, référence antenne, responsable, échéance, brief, livrables, étapes (*Brief → … → Prêt antenne*) avec historique, **voix off** par langue — et porte sa **programmation à l'antenne** : période, jours actifs, écrans et nombre de passages par jour. Vue liste (diffusion) ou Kanban (étapes), arrêt anticipé de la diffusion, duplication. **Vidéos qui reviennent** : une production peut ne passer que **certains jours de chaque mois** (ex. du 15 au 20 de chaque mois, ou du 25 au 5 à cheval sur deux mois) ou **seulement pendant un événement annuel** (ex. chaque Ramadan, chaque fête nationale), dans sa période de diffusion.
- **Événements annuels** : dates fixes (fête nationale du 27 juin, 1er mai…) et fêtes du **calendrier hégirien** (Ramadan, Aïd el-Fitr, Aïd el-Adha, Mawlid…) calculées automatiquement chaque année, avec **correction de la date** par l'administrateur quand la date officielle est annoncée. **Notifications 1 ou 2 mois à l'avance** (préavis réglable par événement) en bas du tableau de bord (cartes avec date et compte à rebours), dans le menu et à la connexion. Depuis la page des événements, « ▶ Programmer une vidéo » fait passer une production pendant l'événement chaque année, et « ↻ Vidéo chaque mois » programme une vidéo mensuelle.
- **Planning de prospection** : chaque commercial planifie ses rendez-vous (client existant ou nouveau prospect, date, heure, lieu, objet), puis saisit le **compte rendu** après la réunion avec un résultat en couleur : 🟢 bon résultat, 🟠 promesse sans engagement, 🔴 mauvais résultat. Chaque commercial a sa propre couleur. Vues semaine, mois et liste détaillée, bilan par commercial, relance ajoutée automatiquement au planning, transformation d'un prospect en fiche client. **Historique conservé** : liste sur n'importe quelle période (« Tout l'historique », année, 3 derniers mois…) avec recherche dans les comptes rendus ; chaque rendez-vous garde la trace de ses reports, annulations et corrections de compte rendu ; un rendez-vous passé ne se supprime pas (on l'annule) ; les anciens commerciaux désactivés restent visibles avec leurs rendez-vous.
- **Courrier arrivé** : bouton « Nouveau courrier arrivé » (et bouton flottant sur téléphone). Le courrier papier est **photographié avec le téléphone** (plusieurs pages, lisibilité améliorée automatiquement) ou importé depuis un scanner (photos/PDF) ; à défaut d'original papier, on **colle le texte**. Chaque courrier reçoit une référence (`CR-2026-0001`), un expéditeur, un client, un objet, une description, des notes, une échéance, une priorité, **la personne chargée du suivi**, et peut être **lié à une campagne ou à une production**. Les scans sont rangés sur le serveur dans `data/courrier/AAAA/MM/JJ/REFERENCE/`. Progression en 5 étapes (*Reçu → Attribué → En traitement → En attente de retour → Traité*) avec historique ; recherche par texte, dates, client, personne, étape ; registre imprimable. Le tableau de bord affiche le traitement des derniers courriers. **Archives** : un courrier traité est classé aux archives (un par un ou « Archiver tous les traités ») ; l'onglet *Archives* et l'onglet *Tout l'historique* permettent de le retrouver avec la recherche et les filtres, scans compris. L'onglet **Dossier courrier** parcourt les fichiers du serveur par année › mois › jour › référence et ouvre ou télécharge chaque scan. La recherche globale (touche `/`) trouve aussi les courriers, archivés compris.
- **Utilisable sur téléphone et tablette** : menu latéral escamotable, fenêtres plein écran, champs adaptés au tactile. **Aucune barre de défilement horizontale** : sur téléphone, chaque ligne de tableau devient une fiche lisible (les colonnes secondaires sont masquées), la semaine du planning de diffusion affiche le nombre de vidéos par écran, le mois devient un calendrier, et la semaine de prospection un agenda jour par jour.
- **Impression** des plannings (diffusion et prospection) en A4 paysage, avec en-tête, période et couleurs ; « Enregistrer en PDF » depuis la fenêtre d'impression.
- **Fonctions et droits modifiables par l'administrateur** : chaque utilisateur a une **fonction** (intitulé de poste choisi dans une liste) et des **droits cochés un par un** (clients, productions, programmation de la diffusion, prospection, courrier, événements). Le profil (Administrateur, Commercial / Régie, Production, Lecture seule / Direction, ou **tout profil créé par l'administrateur**, ex. « Assistante », « Chef de chaîne ») ne fait que proposer des droits par défaut. L'administrateur **crée, modifie et supprime les profils** (à la suppression, il choisit le profil qui remplace celui de ses utilisateurs). Tout est contrôlé par le serveur.
- **Listes de référence modifiables** par l'administrateur : **supports** (renommer TV/Radio, ajouter Web, réseaux sociaux, affichage…), positions d'écran, **formats** (avec durée par défaut), langues de voix off, intitulés de poste.
- **Administration** : utilisateurs et droits, listes de référence, créneaux et capacités, seuils d'alerte, journal d'activité, sauvegardes automatiques et manuelles.
- **Recherche instantanée** (touche `/`) dans toute l'application.

L'architecture, le modèle de données et la feuille de route sont détaillés dans [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Démarrage rapide

### Option 1 — exécutable (sans Python)

Téléchargez l'archive de votre système dans l'onglet **Actions** (dernière exécution réussie → *Artifacts*) ou dans **Releases**, décompressez-la sur le poste serveur et lancez `RegieMedia` (`RegieMedia.exe` sous Windows). Les instructions sont dans le fichier `LISEZMOI.txt` de l'archive.

### Option 2 — depuis le code source (Python 3.11+)

| Système | Commande |
|---|---|
| Windows | double-clic sur `start-windows.bat` |
| macOS / Linux | `bash start-mac.command` dans un Terminal |

La première fois, le script crée un environnement Python et installe les dépendances (connexion Internet nécessaire une seule fois). Manuellement :

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows : .venv\Scripts\pip ...
.venv/bin/python run.py --demo                   # --demo : données d'exemple
```

### Accès depuis les autres postes

La fenêtre du serveur affiche l'adresse à utiliser, par exemple `http://192.168.1.20:8000`. Ouvrez-la dans le navigateur des autres postes.

- **Identifiant initial** : `admin` / `admin` (changement de mot de passe demandé à la première connexion).
- **Sur téléphone** : connectez le téléphone au Wi-Fi du bureau et ouvrez la même adresse dans Safari ou Chrome. Astuce : « Ajouter à l'écran d'accueil » pour l'ouvrir comme une application. Le bouton « Photographier une page » ouvre directement l'appareil photo.
- Avec `--demo` : comptes `regie`, `ahmed`, `fatouma` (commerciaux), `prod`, `direction` (mot de passe `demo123`).
- **Pare-feu Windows** : acceptez la demande au premier lancement (réseaux privés), ou exécutez `tools/ouvrir-pare-feu-windows.bat` en administrateur.
- **macOS** : acceptez « Autoriser les connexions entrantes » si le système le demande.
- Conseil : attribuez une **adresse IP fixe** au poste serveur (réservation DHCP dans la box/le routeur) pour que l'adresse ne change pas.

### Options du serveur

```
python run.py [--port 8000] [--host 0.0.0.0] [--data DOSSIER] [--demo] [--reset-admin] [--no-browser]
```

Variables d'environnement équivalentes : `REGIE_PORT`, `REGIE_HOST`, `REGIE_DATA_DIR`, `REGIE_SESSION_HOURS`.

## Sauvegarde et maintenance

- Toutes les données sont dans le dossier `data/` : la base `data/regie.db` (SQLite) et les scans du courrier dans `data/courrier/` (rangés par année/mois/jour). **Sauvegardez le dossier `data/` en entier** (disque externe ou NAS), car la sauvegarde automatique ne copie que la base. Un courrier supprimé voit ses scans déplacés dans `data/courrier/_corbeille/`, jamais effacés. Un courrier archivé reste à sa place dans `data/courrier/AAAA/MM/JJ/`.
- La base `data/regie.db` (SQLite). Une sauvegarde automatique est faite chaque jour au démarrage (`data/backups`, 14 conservées), et une sauvegarde manuelle est disponible dans *Paramètres & sauvegardes*.
- Pour restaurer : arrêtez le serveur, remplacez `data/regie.db` par la sauvegarde choisie, supprimez les fichiers `regie.db-wal` et `regie.db-shm`, puis relancez.
- Mot de passe administrateur perdu : `python run.py --reset-admin`.
- Documentation de l'API : `http://ADRESSE:8000/api/docs`.

## Développement

```bash
pip install -r requirements-dev.txt
python -m pytest -q                       # tests de l'API
pyinstaller --noconfirm RegieMedia.spec   # exécutable dans dist/
```

La compilation Windows et macOS (Apple Silicon) est faite automatiquement par GitHub Actions à chaque envoi sur `main`. Pour publier une version téléchargeable : créez un tag `v1.0.0` (`git tag v1.0.0 && git push --tags`).

```
app/
  config.py           chemins, constantes métier
  db.py               schéma SQLite (WAL), initialisation, sauvegardes
  security.py         mots de passe PBKDF2, sessions, droits, audit
  logic.py            statut de diffusion, alertes, planning, contrôles de cohérence
  events.py           événements annuels, calendrier hégirien, notifications
  routes_admin.py     authentification, utilisateurs, créneaux, paramètres
  routes_business.py  clients, campagnes, productions (voix off, diffusion), planning, tableau de bord
  routes_reference.py listes de référence (supports, formats…) et événements annuels
  routes_prospection.py  planning de prospection et comptes rendus
  routes_mail.py      courrier arrivé : scans, rangement par date, suivi, recherche
  contracts.py        contrats annuels : échéances, alertes de renouvellement, renouvellement
  realtime.py         diffusion temps réel (WebSocket)
  static/             interface web (HTML/CSS/JS, sans dépendance externe ; courrier.js et contracts.js = modules)
run.py                point d'entrée du serveur
tests/                tests automatisés
```
