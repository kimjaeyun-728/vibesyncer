# 🎵 VibeSyncer Backend

**VibeSyncer** is a real-time collaborative platform where users can share music and chat in synchronized rooms. This repository contains the **FastAPI-based backend server** that powers the real-time features using WebSockets and PostgreSQL (Supabase).

---

## 🚀 Key Features

- **No-Login Access**: Users can create or join rooms instantly using just a nickname.
- **Room Lifecycle Management**:
  - **Create**: Auto-generates a unique 6-character Room Code (e.g., `X7A9Z1`).
  - **Join**: Easy access via Room Code.
  - **Dissolve**: Host can delete the room, automatically cleaning up all associated data (chat, queue, participants).
- **Real-Time Communication**: WebSocket-based chat and system notifications.
- **Collaborative Music Queue**:
  - Users can add songs via URL (YouTube, Spotify, etc.).
  - Supports album cover (thumbnail) display.
  - Real-time synchronization of the playlist across all clients.

---

## 🛠 Tech Stack

- **Language**: Python 3.10+
- **Framework**: FastAPI
- **Database**: PostgreSQL (via Supabase)
- **ORM**: SQLAlchemy 2.0
- **Real-time**: WebSockets
- **Deployment**: Uvicorn (ASGI Server)

---

## 📂 Project Structure

```text

backend/
├── app/
│   ├── main.py            # Entry point & API routes
│   ├── database.py        # DB connection & Session handling
│   ├── models/            # SQLAlchemy Database Models
│   └── schemas/           # Pydantic Data Schemas
├── requirements.txt       # Python dependencies
├── .env.example           # Environment variables template
└── README.md              # Project documentation

```

---

## ⚡ Getting Started

### 1. Prerequisites
- Python 3.10 or higher installed.
- A Supabase account (or any PostgreSQL database).

### 2. Clone & Setup
```bash
# Clone the repository
git clone https://github.com/kimjaeyun-728/vibesyncer.git
cd vibesyncer/backend

# Create a virtual environment
python -m venv venv

# Activate virtual environment
# Windows:
venv\Scripts\activate
# Mac/Linux:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

```

### 3. Environment Configuration

Create `backend/.env` from the example while in the backend directory.

```bash
cp .env.example .env

```

Set `DATABASE_URL` to the PostgreSQL connection URL and fill in `SECRET_KEY` with a unique random value. Generate one locally with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Keep the same key across restarts to preserve existing tokens.

Set `GEMINI_API_KEY` for VibeBot and `GOOGLE_API_KEY` for YouTube metadata and search. Both are optional. The default `GEMINI_MODEL` is `gemini-3.6-flash` per [Google's model migration guide](https://ai.google.dev/gemini-api/docs/deprecations). Override it with a model that supports text generation and Google Search.

### 4. Database Setup (Important)

On a new database, startup creates the tables and the VibeBot user. For legacy databases missing room codes, thumbnails or room-scoped nicknames, review the following SQL before applying it.

```sql
-- Create Tables implicitly via SQLAlchemy or run manual SQL if needed.
-- Ensure the following columns exist for the new features:
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS room_code TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_rooms_room_code ON rooms(room_code);
ALTER TABLE queue_items ADD COLUMN IF NOT EXISTS thumbnail_url TEXT;

-- Allow duplicate nicknames globally (only unique per room)
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_username_key;
DROP INDEX IF EXISTS ix_users_username;
CREATE INDEX ix_users_username ON users(username);

```

### 5. Run the Server

```bash
uvicorn app.main:app --reload

```

* The server will start at `http://127.0.0.1:8000`.
* **API Documentation (Swagger UI)**: Visit `http://127.0.0.1:8000/docs`.

---

Run one application worker per deployment. WebSocket connections and playback snapshots live in process memory. Multiple workers require shared state and a way to forward room events between processes.

## HTTP and WebSocket contracts

Use the token returned by room creation or join as `Authorization: Bearer <token>` for protected HTTP calls. The WebSocket handshake uses the same token in the query string. Redact the query string in access logs.

| Method | Endpoint | Access and behavior |
| --- | --- | --- |
| POST | `/rooms/` | Create a room and host token. |
| POST | `/rooms/join` | Join with a room code and a nickname unique in that room. |
| GET | `/rooms/{code}`, `/rooms/{code}/host`, `/rooms/{code}/queue_list` | Public by room code. |
| POST | `/rooms/leave?room_code={code}` | Guest. Closes all sockets for this guest. |
| DELETE | `/rooms/{code}` | Host. Closes the room and its sockets. |
| GET | `/rooms/{code}/chats?limit=50` | Active member. Accepts limits from 1 to 100. |
| POST | `/rooms/{code}/queue` | Active member. Accepts supported YouTube, Spotify and SoundCloud URLs. |
| PATCH | `/rooms/{code}/queue/{item_id}?is_played=true` | Host. Updates playback status. |
| POST | `/rooms/{code}/player/next`, `/prev`, `/jump/{item_id}` | Host. Controls playback under the same player path. |
| WS | `/ws/{code}?token={token}` | Active member. Chat accepts up to 100 characters. Only the host can send playback sync events. |

See the [test guide](tests/README.md) for SQLite and PostgreSQL checks.
