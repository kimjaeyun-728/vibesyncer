# backend/app/main.py

import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# Import Database & Models
from app import database
from app.models import models

# Import Routers
from app.api.routes import rooms, websockets

# Configure Logging
logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    models.Base.metadata.create_all(bind=database.engine)
    with database.SessionLocal() as db:
        if db.get(models.User, websockets.BOT_USER_ID) is None:
            db.add(models.User(id=websockets.BOT_USER_ID, username=websockets.BOT_NAME))
            db.commit()
    try:
        yield
    finally:
        database.engine.dispose()


# Initialize FastAPI App
app = FastAPI(
    lifespan=lifespan,
    title="VibeSyncer API",
    description="Real-time collaborative music platform with WebSocket support",
    version="0.1.0"
)

# CORS Middleware Setup
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------
# Register Routers
# ---------------------------------------------------------
# Room related APIs -> /rooms/...
app.include_router(rooms.router, prefix="/rooms", tags=["rooms"])

# WebSocket APIs -> /ws/...
app.include_router(websockets.router, tags=["websockets"])


# ---------------------------------------------------------
# Root Endpoint (Health Check)
# ---------------------------------------------------------
@app.get("/")
def read_root():
    return {"message": "VibeSyncer Backend is Running!"}