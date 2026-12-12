"""Diffusion temps réel des modifications à tous les postes connectés (WebSocket)."""
from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

from fastapi import WebSocket


class Hub:
    def __init__(self) -> None:
        self._clients: dict[WebSocket, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self.loop: asyncio.AbstractEventLoop | None = None

    async def connect(self, ws: WebSocket, user: dict[str, Any]) -> None:
        await ws.accept()
        self.loop = asyncio.get_running_loop()
        with self._lock:
            self._clients[ws] = user
        await self.broadcast({"type": "presence", "online": self.online()})

    async def disconnect(self, ws: WebSocket) -> None:
        with self._lock:
            self._clients.pop(ws, None)
        await self.broadcast({"type": "presence", "online": self.online()})

    def online(self) -> list[str]:
        with self._lock:
            return sorted({u["full_name"] or u["username"] for u in self._clients.values()})

    async def broadcast(self, message: dict[str, Any]) -> None:
        data = json.dumps(message)
        with self._lock:
            targets = list(self._clients)
        for ws in targets:
            try:
                await ws.send_text(data)
            except Exception:  # client parti
                with self._lock:
                    self._clients.pop(ws, None)

    async def _send_users(self, user_ids: set[int], message: dict[str, Any]) -> None:
        data = json.dumps(message)
        with self._lock:
            targets = [ws for ws, u in self._clients.items() if u.get("id") in user_ids]
        for ws in targets:
            try:
                await ws.send_text(data)
            except Exception:
                with self._lock:
                    self._clients.pop(ws, None)

    def push(self, user_ids: set[int] | list[int], message: dict[str, Any]) -> None:
        """Message privé (messagerie, réunion) envoyé seulement aux postes des utilisateurs concernés."""
        if self.loop is None or self.loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self._send_users(set(user_ids), message), self.loop)
        except RuntimeError:
            pass

    def online_ids(self) -> set[int]:
        with self._lock:
            return {u.get("id") for u in self._clients.values()}

    def notify(self, entity: str, by: str = "", extra: dict[str, Any] | None = None) -> None:
        """Appelable depuis une route synchrone (thread) : planifie la diffusion."""
        if self.loop is None or self.loop.is_closed():
            return
        msg = {"type": "change", "entity": entity, "by": by, **(extra or {})}
        try:
            asyncio.run_coroutine_threadsafe(self.broadcast(msg), self.loop)
        except RuntimeError:
            pass


hub = Hub()
