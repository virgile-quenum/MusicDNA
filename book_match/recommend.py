"""
book_match/recommend.py — LLM-based recommendations grounded in confirmed
book metadata.

Same ANTHROPIC_API_KEY pattern as who_you_are.py (x-api-key header,
anthropic-version), reused here rather than reinvented. No API-based
"similar books" dataset exists that's both free and good (unlike Last.fm
for music), so recommendations come from reasoning over the actual
metadata (title, author, categories, description) of the confirmed books
— not from an opaque collaborative-filtering API. Every recommendation
the model proposes is then re-checked against Google Books (verify.py-style
step inline here) so nothing unverifiable reaches the screen.
"""

import json
import os
import re

import requests

from book_match import google_books

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-sonnet-4-20250514"


def _books_block(books):
    lines = []
    for b in books:
        cats = ", ".join(b.get("categories", [])) or "unknown genre"
        desc = (b.get("description") or "")[:200]
        lines.append(
            "- \"%s\" by %s (%s, %s) — %s%s"
            % (
                b.get("title", "?"),
                ", ".join(b.get("authors", [])) or "unknown author",
                b.get("published_date", "n.d.")[:4] or "n.d.",
                cats,
                desc,
                "..." if len(b.get("description") or "") > 200 else "",
            )
        )
    return "\n".join(lines)


def _build_prompt(books, profile):
    return """You are a widely-read librarian, not a generic recommendation engine.

Here are the 5-10 books someone named as their favourites, with real metadata:

%s

Observed profile: %d books, dominant categories %s, %d avg pages, decades %s.

Task: identify the actual thread connecting these choices (theme, period, geography, narrative scale, tone — whatever is really there, not a generic one), then recommend 6 books they have NOT already listed that genuinely fit that thread. Reach for real connections: shared historical period or region, similar narrative ambition (multi-generational saga, meticulous historical reconstruction), a shared author's other work, or a thematic kinship across continents/eras rather than surface genre overlap alone.

Rules:
1. Every recommended book must be real and identifiable by title and author — never invent a title.
2. Do not recommend a book already in the list above.
3. For each, give one sharp sentence on WHY it fits this specific reader, referencing the actual connecting thread, not a generic blurb.
4. Vary the recommendations: not all from the same author or region.

Return ONLY valid JSON, no markdown fences, no preamble, in this exact shape:
{"thread": "one or two sentences naming the connecting thread you found", "recommendations": [{"title": "...", "author": "...", "reason": "..."}]}""" % (
        _books_block(books),
        profile["n_books"],
        ", ".join(profile["top_categories"][:4]) or "mixed",
        profile["avg_page_count"] or 0,
        ", ".join(str(d) + "s" for d in profile["decades"]) or "mixed",
    )


def _parse_json_response(text):
    text = text.strip()
    # Model sometimes wraps in ```json fences despite instructions — strip them.
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _call_claude(prompt):
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        return None, "missing_api_key"
    try:
        resp = requests.post(
            API_URL,
            headers={
                "Content-Type":      "application/json",
                "x-api-key":         api_key,
                "anthropic-version": "2023-06-01",
            },
            json={
                "model":      MODEL,
                "max_tokens": 1200,
                "messages":   [{"role": "user", "content": prompt}],
            },
            timeout=45,
        )
        if resp.status_code != 200:
            return None, "api_%d: %s" % (resp.status_code, resp.text[:200])
        text = resp.json()["content"][0]["text"]
        return text, None
    except Exception as e:
        return None, type(e).__name__


def _verify_recommendation(rec):
    """
    Re-check a model-proposed title against Google Books. Returns the
    enriched dict (with cover/metadata) if found, or None if it can't be
    verified — unverifiable recommendations are dropped rather than shown,
    per the "never show an unverifiable book" rule.
    """
    results, _ = google_books.search_with_fallback(rec.get("title", ""), rec.get("author", ""), max_results=3)
    if not results:
        return None
    match = results[0]
    return {
        "title":       match["title"],
        "author":      ", ".join(match["authors"]) or rec.get("author", ""),
        "reason":      rec.get("reason", ""),
        "thumbnail":   match.get("thumbnail", ""),
        "info_link":   match.get("info_link", ""),
        "google_id":   match.get("google_id", ""),
    }


def get_recommendations(books, profile):
    """
    Returns {"ok": bool, "thread": str, "recommendations": [...], "error": str|None,
    "dropped": int} — dropped counts recommendations the model proposed that
    could not be verified against Google Books (shown in the UI as a
    transparency note, never silently hidden without a trace).
    """
    prompt = _build_prompt(books, profile)
    text, error = _call_claude(prompt)
    if error:
        return {"ok": False, "thread": "", "recommendations": [], "error": error, "dropped": 0}

    parsed = _parse_json_response(text)
    if not parsed or "recommendations" not in parsed:
        return {"ok": False, "thread": "", "recommendations": [], "error": "unparseable_response", "dropped": 0}

    verified = []
    dropped = 0
    for rec in parsed.get("recommendations", []):
        v = _verify_recommendation(rec)
        if v:
            verified.append(v)
        else:
            dropped += 1

    return {
        "ok": True,
        "thread": parsed.get("thread", ""),
        "recommendations": verified,
        "error": None,
        "dropped": dropped,
    }
