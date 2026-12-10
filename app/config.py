"""Configuration : chemins, port, constantes métier."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "RégieMédia"
APP_VERSION = "1.3.0"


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

MEDIA = ("TV", "RADIO")

STAGES = ("BRIEF", "TOURNAGE", "MONTAGE", "VALIDATION", "PRET")
STAGE_LABELS = {
    "BRIEF": "Brief validé",
    "TOURNAGE": "Tournage / Enregistrement",
    "MONTAGE": "Montage / Mixage",
    "VALIDATION": "Validation client",
    "PRET": "Prêt antenne",
}

SPOT_STATUSES = ("EN_PRODUCTION", "VALIDE", "EN_COURS", "TERMINE")
SPOT_STATUS_LABELS = {
    "EN_PRODUCTION": "En production",
    "VALIDE": "Validé / Bon à diffuser",
    "EN_COURS": "En cours",
    "TERMINE": "Terminé",
}

SLOT_CATEGORIES = ("AVANT_JT", "APRES_JT", "PROGRAMME", "RADIO")
SLOT_CATEGORY_LABELS = {
    "AVANT_JT": "Avant les Journaux",
    "APRES_JT": "Après les Journaux",
    "PROGRAMME": "Dans les programmes",
    "RADIO": "Écran radio",
}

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

VOICE_LANGS = ("AF", "FR", "AR", "SO", "EN")
VOICE_LANG_LABELS = {"AF": "Afar", "FR": "Français", "AR": "Arabe", "SO": "Somali", "EN": "Anglais"}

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
MAIL_ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".pdf", ".txt"}
