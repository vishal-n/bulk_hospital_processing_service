"""WebSocket connection manager for real-time progress updates."""

import asyncio
import logging
from collections import defaultdict
from typing import Dict, List

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConnectionManager:
    def __init__(self):
        self._connections: Dict[str, List[WebSocket]] = defaultdict(list)

    async def connect(self, batch_id: str, websocket: WebSocket):
        await websocket.accept()
        self._connections[batch_id].append(websocket)
        logger.info("WS client connected to batch %s", batch_id)

    def disconnect(self, batch_id: str, websocket: WebSocket):
        connections = self._connections.get(batch_id, [])
        if websocket in connections:
            connections.remove(websocket)
        logger.info("WS client disconnected from batch %s", batch_id)

    async def broadcast(self, batch_id: str, data: dict):
        connections = self._connections.get(batch_id, [])
        dead = []
        for ws in connections:
            try:
                await ws.send_json(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            if ws in connections:
                connections.remove(ws)
