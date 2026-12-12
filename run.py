"""Point d'entrée : lance le serveur STC 3.0 sur le réseau local.

Utilisation :
    python run.py                 # démarre sur le port 8000
    python run.py --port 8080     # autre port
    python run.py --demo          # ajoute des données d'exemple (si base vide)
    python run.py --reset-admin   # réinitialise le mot de passe du compte « admin »
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import webbrowser


def lan_addresses() -> list[str]:
    ips: set[str] = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # aucun paquet envoyé : sert à trouver l'interface principale
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def main() -> None:
    parser = argparse.ArgumentParser(description="Serveur STC 3.0 (LAN)")
    parser.add_argument("--host", default=os.environ.get("REGIE_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("REGIE_PORT", "8000")))
    parser.add_argument("--data", help="Dossier des données (base + sauvegardes)")
    parser.add_argument("--demo", action="store_true", help="Insérer des données de démonstration")
    parser.add_argument("--reset-admin", action="store_true", help="Remettre le mot de passe admin à « admin »")
    parser.add_argument("--no-browser", action="store_true", help="Ne pas ouvrir le navigateur")
    args = parser.parse_args()

    if args.data:
        os.environ["REGIE_DATA_DIR"] = os.path.abspath(args.data)

    # Les imports viennent après la lecture de --data pour que la configuration en tienne compte.
    import uvicorn

    from app import chat, config, contracts, db
    from app.main import app

    db.init_db()
    contracts.ensure_schema()
    chat.ensure_schema()
    if args.reset_admin:
        from app.security import hash_password
        with db.session() as conn:
            conn.execute("UPDATE users SET password_hash=?, must_change_password=1, active=1 WHERE username='admin'",
                         (hash_password("admin"),))
            if conn.total_changes == 0:
                conn.execute("INSERT INTO users(username, full_name, password_hash, role, must_change_password)"
                             " VALUES ('admin','Administrateur',?,'admin',1)", (hash_password("admin"),))
            conn.commit()
        print("Mot de passe du compte « admin » réinitialisé à : admin")
    if args.demo:
        from app.demo import seed_demo
        if seed_demo():
            contracts.seed_demo()
            print("Données de démonstration ajoutées (utilisateurs regie / prod / direction, mot de passe demo123).")

    line = "=" * 64
    print(line)
    print(f"  {config.APP_NAME} (version {config.APP_VERSION}) — serveur réseau local")
    print(f"  Base de données : {config.DB_PATH}")
    print(f"  Sur ce poste    : http://localhost:{args.port}")
    for ip in lan_addresses():
        print(f"  Autres postes   : http://{ip}:{args.port}")
    print("  Premier accès   : identifiant admin / mot de passe admin")
    print("  Arrêt           : fermez cette fenêtre ou Ctrl+C")
    print(line)

    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{args.port}")).start()

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", ws="auto")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
