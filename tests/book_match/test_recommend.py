"""
Offline tests for book_match/recommend.py.

Critical property under test: a recommendation the model invents that
cannot be re-verified against Google Books must NEVER reach the UI
(the "never show a hallucinated book" rule). All Anthropic + Google
Books calls are monkeypatched; nothing here touches the network.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from book_match import recommend


SAMPLE_BOOKS = [
    {
        "title": "Ségou", "authors": ["Maryse Condé"],
        "categories": ["Fiction / Historical"], "published_date": "1984",
        "description": "A multi-generational saga in 18th-century Mali.",
    },
    {
        "title": "Azteca", "authors": ["Gary Jennings"],
        "categories": ["Fiction / Historical"], "published_date": "1980",
        "description": "An epic reconstruction of the Aztec empire.",
    },
]

SAMPLE_PROFILE = {
    "n_books": 2, "top_categories": ["Fiction", "Historical"],
    "avg_page_count": 500, "decades": [1980],
}


def test_build_prompt_includes_books_and_rules():
    prompt = recommend._build_prompt(SAMPLE_BOOKS, SAMPLE_PROFILE)
    assert "Ségou" in prompt
    assert "Maryse Condé" in prompt
    assert "Azteca" in prompt
    assert "uniquement des livres réels" in prompt
    assert "uniquement avec ce JSON" in prompt


def test_parse_json_response_strips_markdown_fences():
    raw = '```json\n{"thread": "x", "recommendations": []}\n```'
    parsed = recommend._parse_json_response(raw)
    assert parsed == {"thread": "x", "recommendations": []}


def test_parse_json_response_handles_plain_json():
    raw = '{"thread": "x", "recommendations": []}'
    assert recommend._parse_json_response(raw) == {"thread": "x", "recommendations": []}


def test_parse_json_response_returns_none_on_garbage():
    assert recommend._parse_json_response("not json at all") is None


def test_call_claude_returns_error_without_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    text, error = recommend._call_claude("prompt")
    assert text is None
    assert error == "missing_api_key"


def test_call_claude_returns_error_on_non_200(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    class FakeResp:
        status_code = 529
        text = "overloaded"

        def json(self):
            return {}

    monkeypatch.setattr(recommend.requests, "post", lambda *a, **k: FakeResp())
    text, error = recommend._call_claude("prompt")
    assert text is None
    assert "api_529" in error


def test_call_claude_returns_text_on_success(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    class FakeResp:
        status_code = 200

        def json(self):
            return {"content": [{"text": '{"thread": "t", "recommendations": []}'}]}

    monkeypatch.setattr(recommend.requests, "post", lambda *a, **k: FakeResp())
    text, error = recommend._call_claude("prompt")
    assert error is None
    assert "thread" in text


def test_verify_recommendation_drops_unfindable_title(monkeypatch):
    monkeypatch.setattr(
        recommend.google_books, "search_with_fallback",
        lambda title, author="", max_results=3: ([], title),
    )
    result = recommend._verify_recommendation({"title": "Totally Invented Book", "author": "Nobody"})
    assert result is None


def test_verify_recommendation_enriches_found_title(monkeypatch):
    fake_match = {
        "title": "Real Book", "authors": ["Real Author"],
        "thumbnail": "http://x/cover.jpg", "info_link": "http://x/info",
        "google_id": "gid1",
    }
    monkeypatch.setattr(
        recommend.google_books, "search_with_fallback",
        lambda title, author="", max_results=3: ([fake_match], title),
    )
    result = recommend._verify_recommendation({"title": "Real Book", "author": "Real Author", "reason": "fits the thread"})
    assert result["title"] == "Real Book"
    assert result["author"] == "Real Author"
    assert result["reason"] == "fits the thread"
    assert result["thumbnail"] == "http://x/cover.jpg"
    assert result["google_id"] == "gid1"


def test_get_recommendations_drops_hallucinated_titles_and_reports_count(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    model_response = {
        "thread": "Multi-generational historical sagas across continents",
        "recommendations": [
            {"kind": "sur", "title": "Real Book One", "author": "Author A", "reason": "r1"},
            {"kind": "cote", "title": "Invented Book Two", "author": "Nobody", "reason": "r2"},
            {"kind": "pari", "title": "Real Book Three", "author": "Author C", "reason": "r3"},
        ],
    }

    class FakeResp:
        status_code = 200

        def json(self):
            return {"content": [{"text": json.dumps(model_response)}]}

    monkeypatch.setattr(recommend.requests, "post", lambda *a, **k: FakeResp())

    def fake_search(title, author="", max_results=3):
        if title == "Invented Book Two":
            return [], title  # cannot be verified -> must be dropped
        return [{"title": title, "authors": [author], "thumbnail": "", "info_link": "", "google_id": ""}], title

    monkeypatch.setattr(recommend.google_books, "search_with_fallback", fake_search)

    result = recommend.get_recommendations(SAMPLE_BOOKS, SAMPLE_PROFILE)

    assert result["ok"] is True
    assert result["dropped"] == 1
    titles = [r["title"] for r in result["recommendations"]]
    assert "Invented Book Two" not in titles
    assert set(titles) == {"Real Book One", "Real Book Three"}
    assert result["thread"] == model_response["thread"]


def test_get_recommendations_surfaces_missing_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    result = recommend.get_recommendations(SAMPLE_BOOKS, SAMPLE_PROFILE)
    assert result["ok"] is False
    assert result["error"] == "missing_api_key"
    assert result["recommendations"] == []


def test_get_recommendations_handles_unparseable_response(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    class FakeResp:
        status_code = 200

        def json(self):
            return {"content": [{"text": "I cannot comply with strict JSON today, sorry!"}]}

    monkeypatch.setattr(recommend.requests, "post", lambda *a, **k: FakeResp())
    result = recommend.get_recommendations(SAMPLE_BOOKS, SAMPLE_PROFILE)
    assert result["ok"] is False
    assert result["error"] == "unparseable_response"


def test_verification_needs_both_title_and_author(monkeypatch):
    def fake(title, author="", max_results=5):
        return [{"title": "Autre livre", "authors": ["Real Author"]}, {"title": "Real Book", "authors": ["Someone Else"]}], title
    monkeypatch.setattr(recommend.google_books, "search_with_fallback", fake)
    assert recommend._verify_recommendation({"title": "Real Book", "author": "Real Author"}) is None


def test_already_read_books_are_never_recommended(monkeypatch):
    monkeypatch.setattr(recommend, "_call_claude", lambda p: (json.dumps({"thread": "t", "recommendations": [
        {"kind": "sur", "title": "Déjà Lu", "author": "X", "reason": "r"},
        {"kind": "sur", "title": "Neuf", "author": "Dupont", "reason": "r"}]}), None))
    monkeypatch.setattr(recommend.google_books, "search_with_fallback",
                        lambda t, a="", max_results=5: ([{"title": t, "authors": [a]}], t))
    r = recommend.get_recommendations(SAMPLE_BOOKS, SAMPLE_PROFILE, read=["deja lu"])
    assert [x["title"] for x in r["recommendations"]] == ["Neuf"]
