# backend/app/utils.py

import asyncio
import logging
import os
import re
import secrets
import string
from typing import Optional, Dict, Any
from urllib.parse import urlsplit, parse_qs

import httpx
import yt_dlp
from sqlalchemy.orm import Session

from app.models import models

logger = logging.getLogger(__name__)
GOOGLE_API_KEY = os.getenv('GOOGLE_API_KEY')


def get_cookie_path():
    local_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'cookies.txt')
    render_path = "/etc/secrets/cookies.txt"

    if os.path.exists(local_path):
        return local_path
    elif os.path.exists(render_path):
        return render_path
    else:
        return None

# ---------------------------------------------------------
# 1. New Utility: Room Code Generator
# ---------------------------------------------------------
def generate_room_code(length=6) -> str:
    """
    Generate a random alphanumeric string of fixed length.
    Used for creating unique room codes (e.g., 'A1B2C3').
    """
    characters = string.ascii_uppercase + string.digits
    return ''.join(secrets.choice(characters) for _ in range(length))


PLATFORM_HOSTS = {
    "Youtube": {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
                "youtu.be", "www.youtu.be"},
    "Soundcloud": {"soundcloud.com", "www.soundcloud.com", "m.soundcloud.com",
                   "on.soundcloud.com", "soundcloud.app.goo.gl"},
    "Spotify": {"spotify.com", "www.spotify.com", "open.spotify.com", "spotify.link",
                "spotify.app.link"},
}


def detect_platform(url: str) -> str | None:
    """Match the complete authority before passing a shared URL to a provider."""
    if not url or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    for name, hosts in PLATFORM_HOSTS.items():
        if parts.netloc.lower() in hosts:
            return name
    return None


async def fetch_spotify_metadata(url: str) -> Optional[Dict[str, Any]]:
    """
    [비동기 개선] httpx를 사용하여 Spotify HTML 페이지를 비동기적으로 스크래핑합니다.
    """
    if detect_platform(url) != "Spotify":
        return None

    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
    }

    try:
        async with httpx.AsyncClient(headers=headers, follow_redirects=False) as client:
            response = await client.get(url, timeout=5.0)

            if response.status_code != 200:
                logger.warning(f"⚠️ Spotify scraping failed with status code: {response.status_code}")
                return None

            html_content = response.text

            # 메타데이터 추출 Regex 패턴 (기존 로직 유지)
            title_match = re.search(r'<meta property="og:title" content="(.*?)"', html_content)
            title = title_match.group(1) if title_match else "Unknown Title"

            thumbnail_match = re.search(r'<meta property="og:image" content="(.*?)"', html_content)
            thumbnail_url = thumbnail_match.group(1) if thumbnail_match else None

            artist = "Unknown Artist"
            desc_match = re.search(r'<meta property="og:description" content="(.*?)"', html_content)
            if desc_match:
                description = desc_match.group(1)
                if '·' in description:
                    artist = description.split('·')[0].strip()
                else:
                    artist = description

            logger.info(f"🎉 [Async Spotify Scraper] Success! Title: {title} / Artist: {artist}")

            return {
                "title": title,
                "artist": artist,
                "thumbnail_url": thumbnail_url
            }

    except Exception as e:
        logger.error(f"💥 [Spotify Error] Async HTML scraping failed: {e}")
        return None


def extract_youtube_id(url: str) -> Optional[str]:
    if detect_platform(url) != "Youtube":
        return None
    parts = urlsplit(url)
    path = parts.path.strip("/").split("/")
    if parts.hostname in {"youtu.be", "www.youtu.be"}:
        video_id = path[0]
    elif path == ["watch"]:
        video_id = parse_qs(parts.query).get("v", [""])[0]
    elif len(path) == 2 and path[0] in {"shorts", "live", "embed", "v", "e"}:
        video_id = path[1]
    else:
        return None
    return video_id if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) else None


async def extract_video_metadata(url: str):
    platform = detect_platform(url)
    if platform == "Spotify":
        return await fetch_spotify_metadata(url)
    if platform == "Youtube":
        return await fetch_youtube_metadata_api(url)
    if platform == "Soundcloud":
        return await asyncio.to_thread(fetch_metadata_with_ytdlp, url)
    return None


async def fetch_youtube_metadata_api(url: str) -> Optional[Dict[str, Any]]:

    if not GOOGLE_API_KEY:
        logger.error("🚫 GOOGLE_API_KEY is missing! Cannot fetch metadata.")
        return None

    video_id = extract_youtube_id(url)
    if not video_id:
        logger.warning(f"⚠️ Could not extract Video ID from: {url}")
        return None

    # YouTube Data API v3의 videos 엔드포인트 URL
    api_url = "https://www.googleapis.com/youtube/v3/videos"
    params = {
        "part": "snippet,contentDetails",
        "id": video_id,
    }

    try:
        # httpx 비동기 클라이언트로 GET 요청 전달
        async with httpx.AsyncClient() as client:
            response = await client.get(
                api_url, params=params, headers={"X-Goog-Api-Key": GOOGLE_API_KEY}, timeout=5.0
            )

            if response.status_code != 200:
                logger.error(f"💥 [Google API Error] HTTP Status {response.status_code}")
                return None

            data = response.json()

        items = data.get("items", [])
        if not items:
            logger.warning("⚠️ API returned no details for this video.")
            return None

        snippet = items[0]["snippet"]

        title = snippet.get("title", "Unknown Title")
        artist = snippet.get("channelTitle", "Unknown Artist")

        thumbnails = snippet.get("thumbnails", {})
        thumbnail_url = (
                thumbnails.get("maxres", {}).get("url") or
                thumbnails.get("high", {}).get("url") or
                thumbnails.get("default", {}).get("url")
        )

        logger.info(f"🎉 [Async Google API] Success! Title: {title}")

        return {
            "title": title,
            "artist": artist,
            "thumbnail_url": thumbnail_url
        }

    except Exception as e:
        logger.error(f"💥 [Google API Exception] {e}")
        return None


def fetch_metadata_with_ytdlp(url: str):
    """
    Legacy yt-dlp method for non-YouTube platforms (e.g. SoundCloud).
    """
    if detect_platform(url) != "Soundcloud":
        return None

    cookie_path = get_cookie_path()

    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'format': 'bestaudio/best',
        'ignoreerrors': True,
        'noplaylist': True,
        'socket_timeout': 5,
        'retries': 1,
        'cookiefile': cookie_path,
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36',
        },
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info: return None

            return {
                "title": info.get('title', 'Unknown Title'),
                "artist": info.get('uploader') or info.get('artist') or 'Unknown Artist',
                "thumbnail_url": info.get('thumbnail')
            }
    except Exception as e:
        logger.error(f"💥 [yt-dlp Error] {e}")
        return None


# ---------------------------------------------------------
# 5. Existing Utility: YouTube Search (For AI DJ)
# ---------------------------------------------------------
async def search_youtube_video(query: str) -> Optional[str]:
    """
    [비동기 개선] 구글 동기 라이브러리 대신 httpx를 사용하여
    YouTube Data API v3에서 비동기로 영상을 검색하고 첫 번째 결과의 URL을 반환합니다.
    """
    logger.info(f"🔍 [Async API Search] Searching YouTube for: {query}")

    if not GOOGLE_API_KEY:
        logger.error("🚫 GOOGLE_API_KEY is missing! Cannot search.")
        return None

    # YouTube Data API v3의 search 엔드포인트 URL
    api_url = "https://www.googleapis.com/youtube/v3/search"
    params = {
        "q": query,
        "part": "id,snippet",
        "maxResults": 1,
        "type": "video",
    }

    try:
        # httpx 비동기 클라이언트로 GET 요청 전달
        async with httpx.AsyncClient() as client:
            response = await client.get(
                api_url, params=params, headers={"X-Goog-Api-Key": GOOGLE_API_KEY}, timeout=5.0
            )

            if response.status_code != 200:
                logger.error(f"💥 [API Search Error] HTTP Status {response.status_code}")
                return None

            data = response.json()

        items = data.get('items', [])
        if not items:
            logger.warning(f"⚠️ [Async API Search] No results found for: {query}")
            return None

        video_id = items[0]['id']['videoId']
        video_title = items[0]['snippet']['title']

        video_url = f"https://www.youtube.com/watch?v={video_id}"
        logger.info(f"✅ [Async API Search] Found: {video_title} ({video_url})")

        return video_url

    except Exception as e:
        logger.error(f"💥 [Search Error] {e}")
        return None


async def process_music_addition(
        room_id: int,
        user_id: int,
        music_url: str,
        db: Session,
        thumbnail_url: Optional[str] = None,
        title: str = "Unknown Title",
        artist: str = "Unknown Artist"
) -> Optional[models.QueueItem]:
    """Fetch metadata before opening a write transaction."""
    detected_platform = detect_platform(music_url)
    if not detected_platform:
        return None

    if not title or title == "Unknown Title" or title.startswith("Shared by"):
        metadata = await extract_video_metadata(music_url)
        if metadata:
            title = metadata.get("title") or title
            artist = metadata.get("artist") or artist
            if not thumbnail_url or thumbnail_url == "null":
                thumbnail_url = metadata.get("thumbnail_url")

    db_item = models.QueueItem(
        room_id=room_id,
        user_id=user_id,
        title=title or "Unknown Track",
        artist=artist or "Unknown Artist",
        music_url=music_url,
        thumbnail_url=thumbnail_url,
        platform=detected_platform,
        is_played=False
    )
    try:
        db.add(db_item)
        db.flush()
        # Keep the generated id and timestamp without re-opening a transaction
        # on the first attribute read after commit.
        db.expunge(db_item)
        db.commit()
        return db_item
    except Exception:
        db.rollback()
        raise
