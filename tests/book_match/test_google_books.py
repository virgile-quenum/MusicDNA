"""
Offline tests for book_match/google_books.py.

No live network call ever happens here: requests.get is monkeypatched.
This sandbox's egress is allowlisted and googleapis.com is blocked, so
these tests stand in for the live check that will happen on Railway.
"""

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from book_match import cache as cache_mod
from book_match import google_books as gb


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    """Point the sqlite cache at a throwaway file so tests never touch the
    real cache.sqlite and never collide with each other."""
    monkeypatch.setattr(cache_mod, "_DB_PATH", str(tmp_path / "test_cache.sqlite"))
    yield


class _FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


SEGOU_PAYLOAD = {
    "items": [
        {
            "id": "abc123",
            "volumeInfo": {
                "title": "Ségou",
                "subtitle": "Les murailles de terre",
                "authors": ["Maryse Condé"],
                "categories": ["Fiction / Historical"],
                "description": "A multi-generational saga set in 18th-century Mali.",
                "publishedDate": "1984",
                "pageCount": 487,
                "averageRating": 4.3,
                "ratingsCount": 210,
                "language": "fr",
                "imageLinks": {"thumbnail": "http://example.com/segou.jpg"},
                "infoLink": "http://example.com/segou",
            },
        },
        {
            "id": "def456",
            "volumeInfo": {
                "title": "Segou (unrelated homonym)",
                "authors": ["Someone Else"],
            },
        },
    ]
}


def test_normalise_volume_extracts_all_fields():
    item = SEGOU_PAYLOAD["items"][0]
    result = gb._normalise_volume(item)
    assert result["title"] == "Ségou"
    assert result["authors"] == ["Maryse Condé"]
    assert result["categories"] == ["Fiction / Historical"]
    assert result["page_count"] == 487
    assert result["average_rating"] == 4.3
    assert result["thumbnail"] == "http://example.com/segou.jpg"


def test_normalise_volume_handles_missing_fields():
    result = gb._normalise_volume({"id": "x", "volumeInfo": {}})
    assert result["title"] == ""
    assert result["authors"] == []
    assert result["page_count"] is None
    assert result["thumbnail"] == ""


def test_search_books_returns_multiple_candidates(monkeypatch):
    def fake_get(url, params=None, timeout=None):
        assert url == gb.SEARCH_URL
        assert params["q"] == "Ségou Maryse Condé"
        return _FakeResponse(200, SEGOU_PAYLOAD)

    monkeypatch.setattr(gb.requests, "get", fake_get)
    results = gb.search_books("Ségou Maryse Condé", max_results=5)
    assert len(results) == 2
    assert results[0]["title"] == "Ségou"
    assert results[1]["authors"] == ["Someone Else"]


def test_search_books_caches_second_call(monkeypatch):
    calls = {"n": 0}

    def fake_get(url, params=None, timeout=None):
        calls["n"] += 1
        return _FakeResponse(200, SEGOU_PAYLOAD)

    monkeypatch.setattr(gb.requests, "get", fake_get)
    gb.search_books("Ségou", max_results=5)
    gb.search_books("Ségou", max_results=5)
    assert calls["n"] == 1, "second identical search should hit the cache, not the network"


def test_search_books_returns_empty_list_on_http_error(monkeypatch):
    def fake_get(url, params=None, timeout=None):
        return _FakeResponse(500, {})

    monkeypatch.setattr(gb.requests, "get", fake_get)
    results = gb.search_books("anything")
    assert results == []


def test_search_books_returns_empty_list_on_network_exception(monkeypatch):
    def fake_get(url, params=None, timeout=None):
        raise ConnectionError("simulated: googleapis.com blocked in sandbox")

    monkeypatch.setattr(gb.requests, "get", fake_get)
    results = gb.search_books("anything")
    assert results == []


def test_search_with_fallback_uses_title_author_first(monkeypatch):
    seen_queries = []

    def fake_get(url, params=None, timeout=None):
        seen_queries.append(params["q"])
        if params["q"] == "Ségou Maryse Condé":
            return _FakeResponse(200, SEGOU_PAYLOAD)
        return _FakeResponse(200, {"items": []})

    monkeypatch.setattr(gb.requests, "get", fake_get)
    results, used_query = gb.search_with_fallback("Ségou", "Maryse Condé")
    assert used_query == "Ségou Maryse Condé"
    assert len(results) == 2
    assert seen_queries == ["Ségou Maryse Condé"]


def test_search_with_fallback_falls_back_to_title_only(monkeypatch):
    seen_queries = []

    def fake_get(url, params=None, timeout=None):
        seen_queries.append(params["q"])
        if params["q"] == "Ségou Wrong Author":
            return _FakeResponse(200, {"items": []})
        return _FakeResponse(200, SEGOU_PAYLOAD)

    monkeypatch.setattr(gb.requests, "get", fake_get)
    results, used_query = gb.search_with_fallback("Ségou", "Wrong Author")
    assert used_query == "Ségou"
    assert len(results) == 2
    assert seen_queries == ["Ségou Wrong Author", "Ségou"]


def test_api_key_optional(monkeypatch):
    monkeypatch.delenv("GOOGLE_BOOKS_API_KEY", raising=False)
    assert gb._api_key() == ""
    monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", "fake-key-123")
    assert gb._api_key() == "fake-key-123"
