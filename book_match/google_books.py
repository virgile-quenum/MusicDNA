"""
book_match/google_books.py — search + metadata lookup via the Google Books API.

No API key required for basic search (generous unauthenticated quota, fine
for personal-scale use); GOOGLE_BOOKS_API_KEY is optional and, if set, is
passed through to raise the rate limit.

Design choice: rather than trust the single best-match result blindly
(risky for less common titles — African/historical literature, older
foreign editions), search_books returns several candidates and the UI
(page.py) lets the user confirm which one is the actual book. This is
far more reliable than any amount of fuzzy-matching logic for a one-time
input of 5-10 books.

Caches every lookup to disk for 30 days (book metadata is effectively
static) via book_match.cache.
"""

import os

import requests

from book_match import cache

SEARCH_URL = "https://www.googleapis.com/books/v1/volumes"


def _api_key():
    return os.environ.get("GOOGLE_BOOKS_API_KEY", "")


def _fetch_search(query, max_results=5):
    params = {"q": query, "maxResults": max_results}
    key = _api_key()
    if key:
        params["key"] = key
    try:
        resp = requests.get(SEARCH_URL, params=params, timeout=8)
        if resp.status_code != 200:
            return {"ok": False, "error": "http_%d" % resp.status_code, "items": []}
        data = resp.json()
        return {"ok": True, "error": None, "items": data.get("items", [])}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__, "items": []}


def _normalise_volume(item):
    info = item.get("volumeInfo", {}) or {}
    image_links = info.get("imageLinks", {}) or {}
    return {
        "google_id":      item.get("id", ""),
        "title":          info.get("title", ""),
        "subtitle":       info.get("subtitle", ""),
        "authors":        info.get("authors", []) or [],
        "categories":     info.get("categories", []) or [],
        "description":    info.get("description", "") or "",
        "published_date": info.get("publishedDate", ""),
        "page_count":     info.get("pageCount"),
        "average_rating": info.get("averageRating"),
        "ratings_count":  info.get("ratingsCount"),
        "language":       info.get("language", ""),
        "thumbnail":      image_links.get("thumbnail", "") or image_links.get("smallThumbnail", ""),
        "info_link":      info.get("infoLink", ""),
    }


def search_books(query, max_results=5):
    """
    Cached (30d) search. Returns a list of normalised volume dicts, in
    Google Books' own relevance order — best guess first, but the caller
    should let the user confirm rather than auto-accept index 0.
    """
    key = "gbooks_search:%s:%d" % (query.strip().lower(), max_results)

    def fetch():
        found = _fetch_search(query, max_results)
        return found if found["ok"] else None   # never cache an outage or a quota error

    result = cache.cached(key, cache.TTL_BOOK_SEARCH, fetch)
    if not result or not result.get("ok"):
        return []
    return [_normalise_volume(item) for item in result["items"]]


def search_with_fallback(title, author="", max_results=5):
    """
    Tries "title author" first (most precise); if that returns nothing,
    falls back to title alone (handles author-name variants/transliteration
    mismatches). Returns (results, query_used).
    """
    if author:
        combined = "%s %s" % (title, author)
        results = search_books(combined, max_results=max_results)
        if results:
            return results, combined
    results = search_books(title, max_results=max_results)
    return results, title
