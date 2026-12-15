from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from sqlalchemy import event
from starlette.websockets import WebSocketDisconnect

from app import utils
from app.api.routes import websockets
from app.auth import create_access_token
from app.core.websocket_manager import manager
from app.models import models


def room(client):
    response = client.post("/rooms/", json={"name": "Test room", "host_nickname": "Host"})
    assert response.status_code == 200, response.text
    return response.json()


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_delete_populated_room(service):
    client, sessions = service
    info = room(client)
    guest = client.post("/rooms/join", json={"room_code": info["room_code"], "nickname": "Guest"}).json()
    with sessions() as db:
        db.add(models.ChatMessage(room_id=info["id"], user_id=guest["user_id"], message="hello"))
        db.add(models.QueueItem(room_id=info["id"], user_id=info["host_id"], title="Song"))
        db.commit()
    response = client.delete(f'/rooms/{info["room_code"]}', headers=headers(info["token"]))
    assert response.status_code == 200, response.text
    with sessions() as db:
        for model in (models.Room, models.RoomParticipant, models.ChatMessage, models.QueueItem):
            assert db.query(model).count() == 0
        assert [u.id for u in db.query(models.User).all()] == [0]


def test_jump_and_previous_with_equal_timestamps(service):
    client, sessions = service
    info = room(client)
    with sessions() as db:
        songs = [models.QueueItem(room_id=info["id"], user_id=info["host_id"],
                 title=f"Song {i}", artist="Artist", music_url=f"https://youtu.be/{i}",
                 platform="Youtube", created_at=datetime(2026, 1, 1), is_played=False)
                 for i in range(4)]
        db.add_all(songs)
        db.commit()
        ids = [song.id for song in songs]
    base = f'/rooms/{info["room_code"]}'
    for target, expected in [(2, [True, True, False, False]), (1, [True, False, False, False])]:
        response = client.post(f"{base}/player/jump/{ids[target]}", headers=headers(info["token"]))
        assert response.status_code == 200, response.text
        assert [s["is_played"] for s in client.get(f"{base}/queue_list").json()] == expected
    client.post(f"{base}/player/jump/{ids[3]}", headers=headers(info["token"]))
    assert client.post(f"{base}/player/prev", headers=headers(info["token"])).json()["song"] == "Song 2"


def test_host_nickname_cannot_be_reused(service):
    client, _ = service
    info = room(client)
    assert client.post("/rooms/join", json={"room_code": info["room_code"], "nickname": "Host"}).status_code == 409


@pytest.mark.parametrize("invalid", [[], None, 123, "text", {"message": ["hello"]}, {"message": 123}])
def test_malformed_chat_does_not_kill_connection(service, invalid):
    client, _ = service
    info = room(client)
    with client.websocket_connect(f'/ws/{info["room_code"]}?token={info["token"]}') as ws:
        assert ws.receive_json()["type"] == "system"
        assert ws.receive_json()["type"] == "chat"
        ws.send_json(invalid)
        if not isinstance(invalid, dict):
            assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "chat", "message": "still connected"})
        assert ws.receive_json()["message"] == "still connected"
    assert info["id"] not in manager.active_connections


def test_nonmember_rejected_before_initial_sync(service):
    client, sessions = service
    info = room(client)
    with sessions() as db:
        outsider = models.User(username="Outsider")
        db.add(outsider)
        db.commit()
        token = create_access_token({"user_id": outsider.id, "room_id": info["id"]})
    manager.update_room_state(info["id"], {"type": "sync", "private": True})
    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(f'/ws/{info["room_code"]}?token={token}'):
            pytest.fail("nonmember was accepted")
    assert error.value.code == 4003


def test_failed_welcome_transaction_recovers(service):
    client, sessions = service
    info = room(client)
    # Missing bot forces the welcome INSERT to violate a real FK constraint.
    with sessions() as db:
        db.delete(db.get(models.User, 0))
        db.commit()
    with client.websocket_connect(f'/ws/{info["room_code"]}?token={info["token"]}') as ws:
        assert ws.receive_json()["type"] == "system"
        ws.send_json({"type": "chat", "message": "after rollback"})
        assert ws.receive_json()["message"] == "after rollback"


def test_request_sync_returns_saved_state(service):
    client, _ = service
    info = room(client)
    with client.websocket_connect(f'/ws/{info["room_code"]}?token={info["token"]}') as ws:
        ws.receive_json()
        ws.receive_json()
        ws.send_json({"type": "sync", "currentTime": 42})
        state = ws.receive_json()
        ws.send_json({"type": "request_sync"})
        assert ws.receive_json() == state


def test_leave_revokes_access_and_closes_only_guest_sockets(service):
    client, _ = service
    info = room(client)
    code = info["room_code"]
    guest = client.post("/rooms/join", json={"room_code": code, "nickname": "Guest"}).json()
    auth = headers(guest["token"])
    guest_url = f'/ws/{code}?token={guest["token"]}'
    with client.websocket_connect(f'/ws/{code}?token={info["token"]}') as host, \
            client.websocket_connect(guest_url) as first, client.websocket_connect(guest_url) as second:
        for ws, count in [(host, 6), (first, 4), (second, 2)]:
            for _ in range(count):
                ws.receive_json()
        assert client.post("/rooms/leave", params={"room_code": code}, headers=auth).status_code == 200
        assert client.get(f"/rooms/{code}/chats", headers=auth).status_code == 403
        song = {"music_url": "https://youtu.be/abcdefghijk", "title": "Song", "artist": "Artist"}
        assert client.post(f"/rooms/{code}/queue", json=song, headers=auth).status_code == 403
        assert len(manager.active_connections[info["id"]]) == 1
        for ws in (first, second):
            with pytest.raises(WebSocketDisconnect) as error:
                ws.receive_json()
            assert error.value.code == 4003
        assert "left" in host.receive_json()["message"]
        host.send_json({"message": "still active"})
        assert host.receive_json()["message"] == "still active"


def test_delete_closes_room_and_clears_sync(service):
    client, _ = service
    info = room(client)
    code = info["room_code"]
    with client.websocket_connect(f'/ws/{code}?token={info["token"]}') as ws:
        ws.receive_json()
        ws.receive_json()
        ws.send_json({"type": "sync", "currentTime": 10})
        assert ws.receive_json()["currentTime"] == 10
        assert client.delete(f"/rooms/{code}", headers=headers(info["token"])).status_code == 200
        assert info["id"] not in manager.room_states
        assert info["id"] not in manager.active_connections
        with pytest.raises(WebSocketDisconnect) as error:
            ws.receive_json()
        assert error.value.code == 4004


def test_chat_history_ties_and_limits(service):
    client, sessions = service
    info = room(client)
    with sessions() as db:
        db.add_all(models.ChatMessage(room_id=info["id"], user_id=info["host_id"],
                   message=str(i), created_at=datetime(2026, 1, 1)) for i in range(4))
        db.commit()
    url = f'/rooms/{info["room_code"]}/chats'
    auth = headers(info["token"])
    result = client.get(url, params={"limit": 2}, headers=auth)
    assert [row["message"] for row in result.json()] == ["2", "3"]
    for limit in (-1, 0, 101):
        assert client.get(url, params={"limit": limit}, headers=auth).status_code == 422


def test_old_token_stays_revoked_after_rejoin(service):
    client, _ = service
    code = room(client)["room_code"]
    data = {"room_code": code, "nickname": "Guest"}
    guest = client.post("/rooms/join", json=data).json()
    auth = headers(guest["token"])
    assert client.post("/rooms/leave", params={"room_code": code}, headers=auth).status_code == 200
    replacement = client.post("/rooms/join", json=data).json()
    assert guest["user_id"] != replacement["user_id"]
    assert client.get(f"/rooms/{code}/chats", headers=auth).status_code == 403
    assert client.get(f"/rooms/{code}/chats", headers=headers(replacement["token"])).status_code == 200


def test_concurrent_join_same_nickname(service, test_engine):
    if test_engine.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locking")
    client, sessions = service
    info = room(client)

    def join(_):
        data = {"room_code": info["room_code"], "nickname": "Guest"}
        return client.post("/rooms/join", json=data).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sorted(pool.map(join, range(8))) == [200] + [409] * 7
    with sessions() as db:
        assert db.query(models.User).filter_by(username="Guest").count() == 1
        assert db.query(models.RoomParticipant).count() == 1


def test_room_input_validation(service):
    client, _ = service
    for name, nickname in [("  ", "Host"), ("Room", "  ")]:
        assert client.post("/rooms/", json={"name": name, "host_nickname": nickname}).status_code == 422
    code = room(client)["room_code"]
    for nickname, status in [("  Host  ", 409), ("   ", 422)]:
        assert client.post("/rooms/join", json={"room_code": code, "nickname": nickname}).status_code == status


def test_websocket_releases_connections_and_matches_history(service, test_engine, monkeypatch):
    client, _ = service
    info = room(client)
    code = info["room_code"]
    held = set()
    calls = []

    @event.listens_for(test_engine, "checkout")
    def checkout(conn, *_):
        held.add(id(conn))

    @event.listens_for(test_engine, "checkin")
    def checkin(conn, *_):
        held.remove(id(conn))

    async def welcome(name):
        calls.append(("welcome", len(held)))
        return "Welcome!"

    async def metadata(url):
        calls.append(("metadata", len(held)))
        return {"title": "Song", "artist": "Artist"}

    async def dj(query, name, history, queue):
        calls.append(("dj", len(held)))
        assert history[-1]["message"].startswith("https://")
        assert queue[0]["title"] == "Song"
        return "Hi!"

    monkeypatch.setattr(websockets, "get_ai_welcome_message", welcome)
    monkeypatch.setattr(websockets, "get_ai_dj_response", dj)
    monkeypatch.setattr(utils, "extract_video_metadata", metadata)
    with client.websocket_connect(f'/ws/{code}?token={info["token"]}') as ws:
        assert ws.receive_json()["type"] == "system"
        chats = [ws.receive_json()]
        ws.send_json({"message": "x" * 101})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"message": "https://youtu.be/abcdefghijk"})
        chats.append(ws.receive_json())
        assert ws.receive_json()["type"] == "queue_update"
        assert ws.receive_json()["type"] == "system"
        assert not held
        ws.send_json({"message": "!dj hello"})
        chats.append(ws.receive_json())
        assert ws.receive_json()["type"] == "system"
        chats.append(ws.receive_json())
        assert not held
        assert calls == [("welcome", 0), ("metadata", 0), ("dj", 0)]
        result = client.get(f"/rooms/{code}/chats", headers=headers(info["token"]))
        assert [{**row, "type": "chat"} for row in result.json()] == chats


def test_join_failure_rolls_back_user(service, monkeypatch):
    client, sessions = service
    info = room(client)

    def fail(*args, **kwargs):
        raise RuntimeError("failed to add participant")

    monkeypatch.setattr(models.RoomParticipant, "__init__", fail)
    with pytest.raises(RuntimeError, match="failed to add participant"):
        client.post("/rooms/join", json={"room_code": info["room_code"], "nickname": "Guest"})
    with sessions() as db:
        assert db.query(models.User).filter_by(username="Guest").count() == 0


def test_leave_during_metadata_lookup_does_not_create_song(service, monkeypatch):
    client, sessions = service
    info = room(client)
    code = info["room_code"]
    guest = client.post("/rooms/join", json={"room_code": code, "nickname": "Guest"}).json()

    async def metadata(url):
        with sessions() as db:
            db.delete(db.get(models.User, guest["user_id"]))
            db.commit()
        return {"title": "Track", "artist": "Artist"}

    monkeypatch.setattr(utils, "extract_video_metadata", metadata)
    song = {"music_url": "https://youtu.be/abcdefghijk", "title": "", "artist": ""}
    result = client.post(f"/rooms/{code}/queue", json=song, headers=headers(guest["token"]))
    assert result.status_code == 403
    assert client.get(f"/rooms/{code}/queue_list").json() == []


def test_host_actions_require_matching_room_claim(service):
    client, _ = service
    info = room(client)
    token = create_access_token({"user_id": info["host_id"], "room_id": info["id"] + 1})
    base = f'/rooms/{info["room_code"]}'
    for method, path in [("POST", "/player/next"), ("POST", "/player/prev"),
                         ("POST", "/player/jump/1"), ("PATCH", "/queue/1?is_played=true"),
                         ("DELETE", "")]:
        assert client.request(method, base + path, headers=headers(token)).status_code == 403


def test_queue_submission_and_next_song(service):
    client, _ = service
    info = room(client)
    base = f'/rooms/{info["room_code"]}'
    auth = headers(info["token"])
    for index in range(3):
        song = {"music_url": f"https://youtu.be/abcdefghij{index}", "title": f"Track {index}", "artist": "Artist"}
        result = client.post(f"{base}/queue", headers=auth, json=song)
        assert result.status_code == 200, result.text
        assert result.json()["platform"] == "Youtube"
    for expected in ("Track 1", "Track 2", "None"):
        result = client.post(f"{base}/player/next", headers=auth)
        assert result.json()["next_song"] == expected
    assert client.post(f"{base}/player/next", headers=auth).status_code == 400


@pytest.mark.parametrize("bad_id", [True, 1.5, "1.5", None])
def test_http_and_socket_reject_malformed_id(service, bad_id):
    client, _ = service
    info = room(client)
    code = info["room_code"]
    token = create_access_token({"user_id": bad_id, "room_id": info["id"]})
    assert client.get(f"/rooms/{code}/chats", headers=headers(token)).status_code == 401
    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(f"/ws/{code}?token={token}"):
            pytest.fail("malformed token was accepted")
    assert error.value.code == 4003
