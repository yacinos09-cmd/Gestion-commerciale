#!/bin/bash
# Démarrage du serveur RégieMédia sur macOS (ou Linux).
# Double-clic possible après : chmod +x start-mac.command
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERREUR] Python 3 n'est pas installé."
  echo "Installez-le depuis https://www.python.org/downloads/ puis relancez ce script."
  read -r -p "Appuyez sur Entrée pour fermer..."
  exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "Première installation : création de l'environnement..."
  python3 -m venv .venv && .venv/bin/python -m pip install --upgrade pip >/dev/null \
    && .venv/bin/python -m pip install -r requirements.txt || {
      echo "[ERREUR] Installation impossible (connexion Internet requise la première fois)."
      read -r -p "Appuyez sur Entrée pour fermer..."
      exit 1
    }
fi

.venv/bin/python run.py "$@"
