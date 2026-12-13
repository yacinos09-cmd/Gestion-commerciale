"""Configuration : chemins, port, constantes métier."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "STC 3.0"  # Service Technico-Commercial
APP_VERSION = "3.0.1"


def _base_dir() -> Path:
    """Dossier de l'exécutable (version compilée) ou racine du projet."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _resource_dir() -> Path:
    """Dossier des ressources embarquées (fichiers statiques)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "app"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent


BASE_DIR = _base_dir()
STATIC_DIR = _resource_dir() / "static"
DATA_DIR = Path(os.environ.get("REGIE_DATA_DIR", BASE_DIR / "data")).resolve()
DB_PATH = Path(os.environ.get("REGIE_DB_PATH", DATA_DIR / "regie.db")).resolve()
BACKUP_DIR = DATA_DIR / "backups"
MAIL_DIR = Path(os.environ.get("REGIE_MAIL_DIR", DATA_DIR / "courrier")).resolve()

HOST = os.environ.get("REGIE_HOST", "0.0.0.0")
PORT = int(os.environ.get("REGIE_PORT", "8000"))

SESSION_HOURS = int(os.environ.get("REGIE_SESSION_HOURS", "12"))
BACKUPS_TO_KEEP = 14

ROLES = ("admin", "commercial", "production", "lecture")
ROLE_LABELS = {
    "admin": "Administrateur",
    "commercial": "Commercial / Régie",
    "production": "Production",
    "lecture": "Lecture seule / Direction",
}

# Supports, catégories d'écran, formats, langues de voix off et intitulés de poste sont des
# listes de référence modifiables par l'administrateur (table ref_items). Valeurs initiales :
DEFAULT_SUPPORTS = (("TV", "Télévision", "#2563eb"), ("RADIO", "Radio", "#7c3aed"))
DEFAULT_SLOT_CATEGORIES = (("AVANT_JT", "Avant les Journaux", "TV"), ("APRES_JT", "Après les Journaux", "TV"),
                           ("PROGRAMME", "Dans les programmes", "TV"), ("RADIO", "Écran radio", "RADIO"))
DEFAULT_FORMATS = (("Spot 15 s", 15), ("Spot 20 s", 20), ("Spot 30 s", 30), ("Spot 45 s", 45), ("Spot 60 s", 60),
                   ("Jingle", 10), ("Billboard / parrainage", 10), ("Publireportage", 120))
DEFAULT_JOB_TITLES = ("Directeur commercial", "Chef de publicité", "Commercial terrain", "Assistant(e) commercial(e)",
                      "Chargé(e) de production", "Réalisateur / monteur", "Direction")
REF_KINDS = {
    "supports": "Supports de diffusion",
    "slot_categories": "Catégories d'écran",
    "formats": "Formats",
    "voice_langs": "Langues de voix off",
    "job_titles": "Intitulés de poste",
}

# Droits dans l'application, cochables par personne par l'administrateur.
# Le rôle (profil) ne sert plus qu'à proposer des droits par défaut ; l'administrateur a tous les droits.
PERMISSIONS = {
    "clients": "Clients et campagnes : créer, modifier",
    "productions": "Productions : créer, modifier, étapes, voix off",
    "diffusion": "Programmation de la diffusion : dates, jours, créneaux",
    "prospection": "Planning de prospection : avoir et gérer ses rendez-vous",
    "courrier": "Courrier arrivé : enregistrer, traiter, archiver",
    "evenements": "Événements annuels du planning : créer, corriger les dates",
    "reunions": "Réunions : lancer une réunion et consulter les comptes rendus (PDF)",
}
ROLE_DEFAULT_PERMISSIONS = {
    "admin": tuple(PERMISSIONS),
    "commercial": ("clients", "productions", "diffusion", "prospection", "courrier", "reunions"),
    "production": ("productions", "courrier"),
    "lecture": (),
}

STAGES = ("BRIEF", "TOURNAGE", "MONTAGE", "VALIDATION", "PRET")
STAGE_LABELS = {
    "BRIEF": "Brief validé",
    "TOURNAGE": "Tournage / Enregistrement",
    "MONTAGE": "Montage / Mixage",
    "VALIDATION": "Validation client",
    "PRET": "Prêt antenne",
}

# Statut de diffusion d'une production (calculé à partir de l'étape et des dates)
DIFFUSION_LABELS = {
    "NON_PROGRAMMEE": "Non programmée",
    "EN_PRODUCTION": "Programmée, pas prête",
    "PROGRAMMEE": "Programmée",
    "A_L_ANTENNE": "À l'antenne",
    "TERMINEE": "Diffusion terminée",
}

# Mois du calendrier hégirien
HIJRI_MONTHS = ("Mouharram", "Safar", "Rabi al-awwal", "Rabi ath-thani", "Joumada al-oula", "Joumada ath-thania",
                "Rajab", "Chaabane", "Ramadan", "Chawwal", "Dhou al-qi'da", "Dhou al-hijja")

# Couleurs distinctes attribuées aux commerciaux (planning de prospection).
# Le vert, l'orange et le rouge sont réservés aux résultats des rendez-vous.
USER_COLORS = (
    "#2563eb", "#db2777", "#7c3aed", "#0891b2", "#4f46e5", "#c026d3",
    "#475569", "#0369a1", "#9333ea", "#be185d", "#1e3a8a", "#6d28d9",
)

VISIT_STATUSES = ("PREVUE", "REALISEE", "ANNULEE")
VISIT_RESULTS = ("BON", "PROMESSE", "MAUVAIS")
VISIT_RESULT_LABELS = {
    "BON": "Bon résultat",
    "PROMESSE": "Promesse sans engagement",
    "MAUVAIS": "Mauvais résultat",
}

DEFAULT_VOICE_LANGS = (("AF", "Afar"), ("FR", "Français"), ("AR", "Arabe"), ("SO", "Somali"), ("EN", "Anglais"))

# Courrier papier arrivé : étapes de traitement (progression)
MAIL_STAGES = ("RECU", "ATTRIBUE", "EN_COURS", "ATTENTE", "TRAITE")
MAIL_STAGE_LABELS = {
    "RECU": "Reçu / enregistré",
    "ATTRIBUE": "Attribué",
    "EN_COURS": "En traitement",
    "ATTENTE": "En attente de retour",
    "TRAITE": "Traité / classé",
}
MAIL_PRIORITIES = ("NORMALE", "URGENTE")
MAIL_MAX_FILE_MB = 25
CHAT_DIR = Path(os.environ.get("REGIE_CHAT_DIR", DATA_DIR / "messagerie")).resolve()
MEETING_DIR = DATA_DIR / "reunions"
CHAT_MAX_FILE_MB = 0  # taille maximale par défaut des pièces jointes (0 = sans limite, réglable par l'administrateur)
AVATAR_DIR = DATA_DIR / "avatars"
MEETING_DEFAULT_MIN = 60
MEETING_TITLE = "Réunion du service commercial"
MAIL_ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".pdf", ".txt"}
