import logging

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConnectionManager:
    def __init__(self):
        # A member may have more than one browser tab open.
        self.active_connections: dict[int, dict[WebSocket, int]] = {}
        self.room_states: dict[int, dict] = {}

    async def connect(self, websocket: WebSocket, room_id: int, user_id: int):
        await websocket.accept()
        self.active_connections.setdefault(room_id, {})[websocket] = user_id
        if room_id in self.room_states:
            await websocket.send_json(self.room_states[room_id])

    def is_connected(self, websocket: WebSocket, room_id: int) -> bool:
        return websocket in self.active_connections.get(room_id, {})

    def disconnect(self, websocket: WebSocket, room_id: int):
        connections = self.active_connections.get(room_id)
        if connections is None:
            return
        connections.pop(websocket, None)
        if not connections:
            self.active_connections.pop(room_id, None)
            self.room_states.pop(room_id, None)

    async def close_member(self, room_id: int, user_id: int):
        sockets = [ws for ws, uid in self.active_connections.get(room_id, {}).items() if uid == user_id]
        # Remove every tab before yielding so a concurrent broadcast skips them all.
        for ws in sockets:
            self.disconnect(ws, room_id)
        for ws in sockets:
            await self._close(ws, 4003, "Membership ended")

    async def close_room(self, room_id: int):
        self.room_states.pop(room_id, None)
        sockets = self.active_connections.pop(room_id, {})
        for ws in sockets:
            await self._close(ws, 4004, "Room deleted")

    @staticmethod
    async def _close(websocket: WebSocket, code: int, reason: str):
        try:
            await websocket.close(code=code, reason=reason)
        except (OSError, RuntimeError):
            logger.debug("Socket already closed", exc_info=True)

    async def broadcast_to_room(self, room_id: int, message: dict):
        for connection in list(self.active_connections.get(room_id, {})):
            if not self.is_connected(connection, room_id):
                continue
            try:
                await connection.send_json(message)
            except Exception:
                logger.warning("Failed to send WebSocket message in room %s", room_id, exc_info=True)
                self.disconnect(connection, room_id)

    def update_room_state(self, room_id: int, state: dict):
        self.room_states[room_id] = state


manager = ConnectionManager()
