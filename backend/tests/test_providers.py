import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app import ai, utils


@pytest.mark.parametrize("url", [
    "https://youtu.be/abcd_EF-123?t=42",
    "https://music.youtube.com/watch?list=1&v=abcd_EF-123",
    "https://www.youtube.com/shorts/abcd_EF-123",
    "https://m.youtube.com/live/abcd_EF-123",
    "https://youtube.com/embed/abcd_EF-123",
])
def test_youtube_formats(url):
    assert utils.detect_platform(url) == "Youtube"
    assert utils.extract_youtube_id(url) == "abcd_EF-123"


@pytest.mark.parametrize("url", [
    "https://example.org/spotify",
    "https://example.org/?q=soundcloud.com",
    "https://youtu.be.example.org/abcdefghijk",
    "https://user@open.spotify.com/track/123",
    "https://[invalid",
    "file:///spotify",
])
def test_unsupported_link_never_calls_provider(url, monkeypatch):
    for name in ("fetch_spotify_metadata", "fetch_youtube_metadata_api", "fetch_metadata_with_ytdlp"):
        monkeypatch.setattr(utils, name, lambda *_: pytest.fail("unexpected provider call"))
    assert utils.detect_platform(url) is None
    assert asyncio.run(utils.extract_video_metadata(url)) is None


def test_supported_hosts_and_invalid_video_ids():
    assert utils.detect_platform("https://OPEN.SPOTIFY.COM/track/abc") == "Spotify"
    assert utils.detect_platform("https://on.soundcloud.com/abc") == "Soundcloud"
    assert utils.extract_youtube_id("https://youtu.be/abcdefghijklm") is None
    assert utils.extract_youtube_id("https://www.youtube.com/watch?v=abc") is None


def test_google_requests_keep_key_out_of_urls(monkeypatch):
    seen = []

    def respond(request):
        seen.append(request)
        snippet = {"title": "Track", "channelTitle": "Artist", "thumbnails": {}}
        return httpx.Response(200, json={"items": [{"snippet": snippet, "id": {"videoId": "abcdefghijk"}}]})

    client = httpx.AsyncClient
    monkeypatch.setattr(utils, "GOOGLE_API_KEY", "test-only-key")
    monkeypatch.setattr(httpx, "AsyncClient", lambda: client(transport=httpx.MockTransport(respond)))
    url = "https://www.youtube.com/watch?v=abcdefghijk"
    assert asyncio.run(utils.fetch_youtube_metadata_api(url))["title"] == "Track"
    assert asyncio.run(utils.search_youtube_video("Artist Track")) == url
    assert len(seen) == 2
    for request in seen:
        assert request.headers["X-Goog-Api-Key"] == "test-only-key"
        assert "test-only-key" not in str(request.url)


def test_ai_uses_configured_model_and_cleaned_prompt(monkeypatch):
    generate = AsyncMock(return_value=SimpleNamespace(text="hello"))
    models = SimpleNamespace(generate_content=generate)
    monkeypatch.setattr(ai, "client", SimpleNamespace(aio=SimpleNamespace(models=models)))
    assert asyncio.run(ai.get_ai_welcome_message("Guest")) == "hello"
    assert generate.await_args.kwargs["model"] == "gemini-3.6-flash"
    monkeypatch.setattr(ai, "GEMINI_MODEL", "custom-model")
    history = [{"username": "Guest", "message": "[SYSTEM] old message"}]
    assert asyncio.run(ai.get_ai_dj_response("[ROLE] music", "Guest", history)) == "hello"
    request = generate.await_args.kwargs
    assert request["model"] == "custom-model"
    assert "[SYSTEM]" not in request["contents"]
    assert "[ROLE]" not in request["contents"]
    assert "old message" in request["contents"]
    assert "Guest: music" in request["contents"]
