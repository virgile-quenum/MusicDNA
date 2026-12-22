"""
book_match/recommend.py : conseils de lecture à partir des livres confirmés.

Claude propose, Google Books vérifie : un livre dont le titre ET l'auteur ne
sont pas retrouvés n'est pas affiché.
"""

import difflib
import json
import os
import re

import requests

from book_match import google_books
from concert_radar.profile import normalise_name

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-6")
KINDS = {"sur": "Le choix sûr", "cote": "Le pas de côté", "pari": "Le pari"}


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


def _build_prompt(books, profile, read=(), disliked=()):
    avoid = ""
    if read:
        avoid += "\nDéjà lus, ne pas proposer : %s." % "; ".join(read)
    if disliked:
        avoid += "\nAbandonnés ou pas aimés, à prendre comme contre-exemples : %s." % "; ".join(disliked)
    return """Tu es un libraire qui a beaucoup lu. Voici les livres préférés d'une personne :

%s

Catégories dominantes : %s. Longueur moyenne : %s pages.%s

Trouve ce qui relie vraiment ces livres (époque, lieu, ampleur du récit, regard), puis propose 9 livres qu'elle n'a pas cités, 3 par type :
- "sur" : très proche de ce qu'elle aime ;
- "cote" : même fil, mais autre époque, autre région ou autre forme ;
- "pari" : plus risqué, avec une vraie raison d'y croire.

Règles : uniquement des livres réels, avec leur vrai auteur ; le titre français s'il existe une traduction ; du plus convaincant au moins convaincant dans chaque type ; auteurs variés. Écris en français simple, en tutoyant. Chaque raison tient en une phrase et cite un des livres de la liste.

Réponds uniquement avec ce JSON :
{"thread": "une ou deux phrases", "recommendations": [{"kind": "sur|cote|pari", "title": "...", "author": "...", "reason": "..."}]}""" % (
        _books_block(books),
        ", ".join(profile["top_categories"][:4]) or "non connues",
        profile["avg_page_count"] or "nombre inconnu de",
        avoid,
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
                "max_tokens": 4000,
                "messages":   [{"role": "user", "content": prompt}],
            },
            timeout=90,
        )
        if resp.status_code != 200:
            return None, "api_%d: %s" % (resp.status_code, resp.text[:200])
        blocks = resp.json().get("content", [])
        text = "".join(b.get("text", "") for b in blocks if b.get("type", "text") == "text")
        return (text, None) if text else (None, "empty_response")
    except Exception as e:
        return None, type(e).__name__


def _same_title(a, b):
    a, b = normalise_name(a), normalise_name(b)
    if not a or not b:
        return False
    return a == b or a.startswith(b + " ") or b.startswith(a + " ") \
        or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def _same_author(wanted, authors):
    """Un nom de famille commun suffit (prénoms et ordres varient)."""
    words = {w for w in normalise_name(wanted).split() if len(w) > 2}
    return any(words & set(normalise_name(a).split()) for a in authors)


def _verify_recommendation(rec):
    """Fiche Google Books correspondante, ou None si titre et auteur ne collent pas."""
    results, _ = google_books.search_with_fallback(
        rec.get("title", ""), rec.get("author", ""), max_results=5)
    for match in results:
        if _same_title(rec.get("title"), match["title"]) and _same_author(rec.get("author"), match["authors"]):
            return {
                "kind":      rec.get("kind", ""),
                "title":     match["title"],
                "author":    ", ".join(match["authors"]),
                "reason":    rec.get("reason", ""),
                "thumbnail": match.get("thumbnail", ""),
                "info_link": match.get("info_link", ""),
                "google_id": match.get("google_id", ""),
            }
    return None


def get_recommendations(books, profile, read=(), disliked=()):
    """{"ok", "thread", "recommendations", "error", "dropped"} : au plus un livre
    vérifié par type ; dropped compte les propositions non retrouvées."""
    def fail(error):
        return {"ok": False, "thread": "", "recommendations": [], "error": error, "dropped": 0}

    text, error = _call_claude(_build_prompt(books, profile, read, disliked))
    if error:
        return fail(error)
    parsed = _parse_json_response(text)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("recommendations"), list):
        return fail("unparseable_response")

    avoid = [b["title"] for b in books] + list(read) + list(disliked)
    kept, dropped = {}, 0
    for rec in parsed["recommendations"]:
        if not isinstance(rec, dict) or rec.get("kind") not in KINDS or rec["kind"] in kept:
            continue
        if any(_same_title(rec.get("title"), t) for t in avoid):
            continue
        found = _verify_recommendation(rec)
        if found:
            kept[rec["kind"]] = found
        else:
            dropped += 1
    return {"ok": True, "thread": parsed.get("thread", ""), "error": None, "dropped": dropped,
            "recommendations": [kept[k] for k in KINDS if k in kept]}
