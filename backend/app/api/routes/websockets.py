# backend/app/api/routes/websockets.py

import json
import re
import logging
import jwt
from datetime import datetime, timedelta
from cachetools import TTLCache
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import desc
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

# Import dependencies
from app import database
from app.models import models
from app.schemas.schemas import ChatResponse
from app.ai import get_ai_dj_response, get_ai_welcome_message
from app.utils import process_music_addition
from app.core.websocket_manager import manager
from app.auth import decode_access_token
from app.core.membership import room_member

# Initialize Router
router = APIRouter()

# Configure Logging
logger = logging.getLogger(__name__)

# ---------------------------------------------------------
# Constants & Global Variables for WebSocket
# ---------------------------------------------------------
# Rate Limiting Setup (Prevent Spam)
user_last_dj_request = TTLCache(maxsize=10000, ttl=3600)
DJ_COOLDOWN_SECONDS = 10
BOT_USER_ID = 0
BOT_NAME = "🤖 VibeBot"
MAX_CHAT_LENGTH = 100


def save_chat(db: Session, room_id: int, user_id: int, username: str, message: str) -> dict:
    """Snapshot the HTTP chat representation before commit expires the row."""
    chat = models.ChatMessage(room_id=room_id, user_id=user_id, message=message)
    db.add(chat)
    db.flush()
    event = ChatResponse(
        id=chat.id, room_id=room_id, user_id=user_id, username=username,
        message=message, created_at=chat.created_at,
    ).model_dump(mode="json")
    db.commit()
    return {"type": "chat", **event}


# ---------------------------------------------------------
# WebSocket Endpoint
# ---------------------------------------------------------
@router.websocket("/ws/{room_code}")
async def websocket_endpoint(websocket: WebSocket, room_code: str):
    """
    Main WebSocket endpoint handling:
    1. Chat
    2. Playback Synchronization (Sync)
    3. AI DJ Requests (!dj)
    4. Music URL Sharing
    """

    # -----------------------------------------------------
    # 🔒 1. JWT Authentication (Security Layer)
    # -----------------------------------------------------
    token = websocket.query_params.get("token")

    if not token:
        await websocket.close(code=4001, reason="Missing token")
        return

    try:
        payload = decode_access_token(token)
        user_id = payload["user_id"]
        token_room_id = payload["room_id"]
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError):
        await websocket.close(code=4003, reason="Token Verification Failed")
        return

    db = database.SessionLocal()
    room_id = None

    try:
        # Find room by code
        room = db.query(models.Room).filter(models.Room.room_code == room_code).first()
        if not room:
            # If room code invalid, close connection
            await websocket.close(code=4004, reason="Invalid Room Code")
            return

        # A token is issued for exactly one room. Without this check, a user
        # who has joined any room could use that token to read and write chat
        # messages in another room by changing the WebSocket URL.
        if token_room_id != room.id:
            await websocket.close(code=4003, reason="Token is not valid for this room")
            return

        room_id = room.id
        host_id = room.host_id
        user = room_member(db, room, user_id)
        if not user:
            await websocket.close(code=4003, reason="User is not a room member")
            return
        username = user.username
        # Session.close() releases the transaction. The session can be reused
        # for later messages without reserving a connection for an idle socket.
        db.close()
        await manager.connect(websocket, room_id, user_id)

        # Broadcast Join
        await manager.broadcast_to_room(room_id, {
            "type": "system",
            "message": f"{username} has joined the room."
        })

        try:
            welcome_msg = await get_ai_welcome_message(username)
            if not manager.is_connected(websocket, room_id):
                return

            welcome = save_chat(db, room_id, BOT_USER_ID, BOT_NAME, welcome_msg)
            await manager.broadcast_to_room(room_id, welcome)
        except Exception as e:
            db.rollback()
            logger.error(f"Failed to send AI welcome message: {e}")

        # Regex for URL detection
        url_pattern = re.compile(r'(https?://\S+)')

        # Main Loop
        try:
            while manager.is_connected(websocket, room_id):
                raw_data = await websocket.receive_text()
                if not manager.is_connected(websocket, room_id):
                    break

                try:
                    payload = json.loads(raw_data)
                except json.JSONDecodeError:
                    # If not JSON, treat as legacy text chat
                    payload = {"type": "chat", "message": raw_data}

                if not isinstance(payload, dict):
                    await websocket.send_json({"type": "error", "message": "Expected a JSON object"})
                    continue

                message_type = payload.get("type", "chat")

                # --- [A] Sync Event Handling ---
                if message_type == "sync":
                    # [Security] Host Only Check
                    if user_id != host_id:
                        logger.warning(f"Unauthorized sync attempt by user {user_id}")
                        continue  # Ignore unauthorized requests

                    # Add sender info and broadcast
                    payload["user_id"] = user_id
                    payload["username"] = username
                    # [ADD] Save the latest status to server memory
                    manager.update_room_state(room_id, payload)
                    await manager.broadcast_to_room(room_id, payload)
                    continue
                # ==========================================================
                # [ADD] 3. Late Join Sync Request Handling
                # ==========================================================
                if message_type == "request_sync":
                    current_state = manager.room_states.get(room_id)

                    if current_state:
                        await websocket.send_json(current_state)
                        logger.info(f"Sent sync state on request to user {user_id} in room {room_id}")
                    continue
                # --- [B] Chat & AI Logic ---
                chat_message = payload.get("message", "")

                # Skip empty messages
                if not isinstance(chat_message, str) or not chat_message.strip():
                    continue

                if len(chat_message) > MAX_CHAT_LENGTH:
                    await websocket.send_json({"type": "error", "message": "Message too long"})
                    continue
                chat = save_chat(db, room_id, user_id, username, chat_message)
                await manager.broadcast_to_room(room_id, chat)

                # AI Trigger (!dj)
                if chat_message.lower().startswith("!dj"):
                    user_key = f"{room_id}:{user_id}"
                    last_request = user_last_dj_request.get(user_key)

                    # Cooldown Check
                    if last_request and datetime.now() - last_request < timedelta(seconds=DJ_COOLDOWN_SECONDS):
                        await manager.broadcast_to_room(room_id, {
                            "type": "system",
                            "message": "⏳ Please wait before asking DJ again."
                        })
                        continue

                    user_last_dj_request[user_key] = datetime.now()
                    query = chat_message[3:].strip()

                    if query:
                        # Notify users that AI is thinking
                        await manager.broadcast_to_room(room_id,
                                                        {"type": "system", "message": "🤖 DJ VibeBot is thinking..."})

                        # Fetch recent chat context
                        recent_chats_db = db.query(models.ChatMessage, models.User.username) \
                            .join(models.User, models.ChatMessage.user_id == models.User.id) \
                            .filter(models.ChatMessage.room_id == room_id, models.ChatMessage.id < chat["id"]) \
                            .order_by(desc(models.ChatMessage.created_at), desc(models.ChatMessage.id)) \
                            .limit(5) \
                            .all()

                        chat_history = [{"username": c.username, "message": c.ChatMessage.message}
                                        for c in recent_chats_db[::-1]]

                        # [ADD] Import Queue Context
                        # Check songs that have not yet been played (is_played=False)
                        queue_db = db.query(models.QueueItem) \
                            .filter(models.QueueItem.room_id == room_id, models.QueueItem.is_played == False) \
                            .order_by(models.QueueItem.created_at.asc(), models.QueueItem.id.asc()) \
                            .limit(5) \
                            .all()

                        current_queue_context = [{"title": q.title, "artist": q.artist} for q in queue_db]
                        db.close()
                        # Get AI Response
                        ai_reply = await get_ai_dj_response(query, username, chat_history, current_queue_context)

                        if not manager.is_connected(websocket, room_id):
                            return
                        reply = save_chat(db, room_id, BOT_USER_ID, BOT_NAME, ai_reply)
                        await manager.broadcast_to_room(room_id, reply)

                # URL Detection & Auto-Add to Queue
                found_urls = url_pattern.findall(chat_message)
                for url in found_urls:
                    if not manager.is_connected(websocket, room_id):
                        return
                    try:
                        added_item = await process_music_addition(
                            room_id=room_id,
                            user_id=user_id,
                            music_url=url,
                            db=db,
                            title=f"Shared by {username}",
                            artist="Unknown"
                        )
                    except SQLAlchemyError:
                        if not manager.is_connected(websocket, room_id):
                            return
                        logger.exception("Queue insertion failed in room %s", room_id)
                        await websocket.send_json({"type": "error", "message": "Could not add song"})
                        continue
                    if added_item and manager.is_connected(websocket, room_id):
                        await manager.broadcast_to_room(room_id, {
                            "type": "queue_update",
                            "user_id": user_id,
                            "title": added_item.title,
                            "artist": added_item.artist,
                            "thumbnail_url": added_item.thumbnail_url,
                            "music_url": added_item.music_url,
                            "platform": added_item.platform
                        })
                        await manager.broadcast_to_room(room_id, {
                            "type": "system",
                            "message": f"🎵 '{added_item.title}' has been added to the queue!"
                        })

        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("Unhandled WebSocket error in room %s", room_id)
            if manager.is_connected(websocket, room_id):
                await websocket.close(code=1011)

    finally:
        if room_id is not None:
            manager.disconnect(websocket, room_id)
        # Always close the manual session
        db.close()
