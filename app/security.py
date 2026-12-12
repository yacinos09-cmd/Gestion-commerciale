"""Mots de passe, sessions, contrôle d'accès par rôle et journal d'audit."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable

from fastapi import Depends, Header, HTTPException, Query, status

from . import config
from .db import get_db

PBKDF2_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations))
        return hmac.compare_digest(dk.hex(), digest)
    except (ValueError, AttributeError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now()
    conn.execute(
        "INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)",
        (_token_hash(token), user_id, now.isoformat(), (now + timedelta(hours=config.SESSION_HOURS)).isoformat()),
    )
    conn.execute("UPDATE users SET last_login = ? WHERE id = ?", (now.strftime("%Y-%m-%d %H:%M:%S"), user_id))
    conn.commit()
    return token


def delete_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
    conn.commit()


def user_from_token(conn: sqlite3.Connection, token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    r = conn.execute(
        "SELECT u.id, u.username, u.full_name, u.role, u.active, u.must_change_password, u.permissions,"
        " u.job_title_id, u.color, s.expires_at"
        " FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
        (_token_hash(token),),
    ).fetchone()
    if not r or not r["active"] or r["expires_at"] < datetime.now().isoformat():
        return None
    user = dict(r)
    user.pop("expires_at", None)
    user["perms"] = user_perms(user)
    return user


def user_perms(u: dict[str, Any]) -> list[str]:
    """Droits effectifs : l'administrateur a tout, les autres ce que l'administrateur a coché."""
    if u.get("role") == "admin":
        return list(config.PERMISSIONS)
    return [p for p in (u.get("permissions") or "").split(",") if p in config.PERMISSIONS]


def has_perm(u: dict[str, Any], perm: str) -> bool:
    return perm in user_perms(u)


def _extract_token(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def current_user(
    authorization: str | None = Header(default=None),
    token: str | None = Query(default=None, include_in_schema=False),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    user = user_from_token(conn, _extract_token(authorization) or token)
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expirée ou invalide")
    return user


def require_roles(*roles: str) -> Callable[..., dict[str, Any]]:
    def checker(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if user["role"] not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Droits insuffisants pour cette action")
        return user

    return checker


def require_perm(perm: str) -> Callable[..., dict[str, Any]]:
    label = config.PERMISSIONS[perm].split(":")[0]

    def checker(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if perm not in user["perms"]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Droits insuffisants : « {label} » n'est pas autorisé "
                                                           "pour votre compte (voir l'administrateur)")
        return user

    return checker


# Raccourcis : rôles et droits
ANY_ROLE = current_user  # tout utilisateur connecté, quel que soit son profil
ADMIN = require_roles("admin")
CAN_CLIENTS = require_perm("clients")
CAN_PRODUCTIONS = require_perm("productions")
CAN_DIFFUSION = require_perm("diffusion")
CAN_PROSPECTION = require_perm("prospection")
CAN_COURRIER = require_perm("courrier")
CAN_EVENTS = require_perm("evenements")
CAN_REUNIONS = require_perm("reunions")


def audit(conn: sqlite3.Connection, user: dict[str, Any] | None, action: str, entity: str,
          entity_id: int | None = None, details: str = "") -> None:
    conn.execute(
        "INSERT INTO audit_log(user_id, username, action, entity, entity_id, details) VALUES (?,?,?,?,?,?)",
        (user["id"] if user else None, user["username"] if user else "", action, entity, entity_id, details[:500]),
    )


class LoginThrottle:
    """Limite les tentatives de connexion (5 échecs / 5 min par identifiant + IP)."""

    def __init__(self, max_failures: int = 5, window_sec: int = 300) -> None:
        self.max_failures = max_failures
        self.window = window_sec
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str) -> list[float]:
        now = time.monotonic()
        lst = [t for t in self._fails.get(key, []) if now - t < self.window]
        self._fails[key] = lst
        return lst

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._recent(key)) >= self.max_failures

    def fail(self, key: str) -> None:
        with self._lock:
            self._recent(key).append(time.monotonic())

    def reset(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)


throttle = LoginThrottle()
