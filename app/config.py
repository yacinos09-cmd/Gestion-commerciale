"""Configuration : chemins, port, constantes métier."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "RégieMédia"
APP_VERSION = "1.0.0"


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
