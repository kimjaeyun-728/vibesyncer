import os
import sys
from pathlib import Path
from uuid import uuid4

# Tests must never connect to a developer's database or external AI service.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SECRET_KEY"] = "backend-regression-tests-only-secret-key"
os.environ["GEMINI_API_KEY"] = ""
os.environ["GOOGLE_API_KEY"] = ""
os.environ["GEMINI_MODEL"] = "gemini-3.6-flash"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema
from sqlalchemy.pool import StaticPool
from app import database
from app.api.routes import websockets
from app.main import app
from app.core.websocket_manager import manager


@pytest.fixture
def test_engine():
    url = os.getenv("VIBESYNCER_TEST_POSTGRES_URL")
    if url:
        target = make_url(url)
        if target.get_backend_name() != "postgresql" or target.host not in ("localhost", "127.0.0.1", "::1"):
            pytest.fail("VIBESYNCER_TEST_POSTGRES_URL must point to local PostgreSQL")
        schema = f"test_{uuid4().hex}"
        engine = create_engine(target, execution_options={"schema_translate_map": {None: schema}})
        with engine.begin() as conn:
            conn.execute(CreateSchema(schema))
        try:
            yield engine
        finally:
            with engine.begin() as conn:
                conn.execute(DropSchema(schema, cascade=True))
            engine.dispose()
        return

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def service(monkeypatch, test_engine):
    engine = test_engine
    monkeypatch.setattr(database, "engine", engine)
    sessions = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(database, "SessionLocal", sessions)

    async def welcome(_):
        return "Welcome!"

    monkeypatch.setattr(websockets, "get_ai_welcome_message", welcome)
    websockets.user_last_dj_request.clear()
    manager.active_connections.clear()
    manager.room_states.clear()
    with TestClient(app) as client:
        yield client, sessions
    manager.active_connections.clear()
    manager.room_states.clear()
