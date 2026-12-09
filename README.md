# RégieMédia

Logiciel de **gestion de production audiovisuelle et de programmation publicitaire** pour la régie / le service commercial d'un média **TV & Radio**. Il fonctionne en **réseau local** : un poste (Windows ou macOS) fait office de serveur, tous les autres postes y accèdent avec un simple navigateur, et les données se mettent à jour en temps réel sur tous les écrans.

## Fonctionnalités

- **Tableau de bord** : spots à l'antenne (TV / Radio) avec leur **date de sortie d'antenne** et des alertes (expiré, aujourd'hui, ≤ 3 jours, ≤ 7 jours), productions en cours avec leur avancement (*Brief validé → Tournage/Enregistrement → Montage/Mixage → Validation client → Prêt antenne*), productions en retard, alertes de programmation. Filtres par support, client et urgence.
- **Planning prévisionnel** jour / semaine / mois, par créneau : *Avant les Journaux*, *Après les Journaux*, *Dans les programmes* (TV) et tranches radio. Calcul de la saturation de chaque écran (secondes programmées / capacité).
- **Contrôles automatiques** : période invalide, spot programmé mais non validé, production liée pas prête à antenne, créneau incompatible avec le support, écran saturé, dates hors campagne.
- **Clients, campagnes, spots** : fiche client avec historique, spots TV/Radio (durée, référence, période, jours actifs, rotation par créneau, statut, lien avec la fiche de production).
- **Productions** : tableau Kanban par étape, brief, livrables, responsable, échéance, historique des étapes, et **suivi des voix off** par langue (afar, français, arabe, somali, anglais) avec cases à cocher « prévue » / « enregistrée ».
- **Planning de prospection** : chaque commercial planifie ses rendez-vous (client existant ou nouveau prospect, date, heure, lieu, objet), puis saisit le **compte rendu** après la réunion avec un résultat en couleur : 🟢 bon résultat, 🟠 promesse sans engagement, 🔴 mauvais résultat. Chaque commercial a sa propre couleur. Vues semaine, mois et liste détaillée, bilan par commercial, relance ajoutée automatiquement au planning, transformation d'un prospect en fiche client.
- **Impression** des plannings (diffusion et prospection) en A4 paysage, avec en-tête, période et couleurs ; « Enregistrer en PDF » depuis la fenêtre d'impression.
- **Rôles** : Administrateur, Commercial / Régie, Production, Lecture seule / Direction — contrôlés par le serveur.
- **Administration** : utilisateurs, créneaux et capacités, seuils d'alerte, journal d'activité, sauvegardes automatiques et manuelles.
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

- Toutes les données sont dans `data/regie.db` (SQLite). Une sauvegarde automatique est faite chaque jour au démarrage (`data/backups`, 14 conservées), et une sauvegarde manuelle est disponible dans *Paramètres & sauvegardes*.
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
  security.py         mots de passe PBKDF2, sessions, rôles, audit
  logic.py            statuts, alertes, planning, contrôles de cohérence
  routes_admin.py     authentification, utilisateurs, créneaux, paramètres
  routes_business.py  clients, campagnes, productions, voix off, spots, planning, tableau de bord
  routes_prospection.py  planning de prospection et comptes rendus
  realtime.py         diffusion temps réel (WebSocket)
  static/             interface web (HTML/CSS/JS, sans dépendance externe)
run.py                point d'entrée du serveur
tests/                tests automatisés
```
