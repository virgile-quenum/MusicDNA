"""
book_match/profile.py — turn a list of confirmed books (normalised volume
dicts from google_books.search_books) into a taste profile: dominant
categories/genres, authors, period, density (page count), rating
preference. Used both for display and as the factual grounding passed to
the recommendation prompt (recommend.py) so the LLM reasons from real
metadata rather than guessing.
"""

from collections import Counter


def build_profile(books):
    """
    books: list of normalised volume dicts (see google_books.py), each one
    a user-confirmed match — never an unconfirmed guess.
    """
    if not books:
        return {
            "n_books": 0, "top_categories": [], "category_counts": {},
            "authors": [], "avg_page_count": None, "avg_rating": None,
            "decades": [], "languages": [],
        }

    category_counter = Counter()
    for b in books:
        for c in b.get("categories", []):
            # Google Books categories are often "Fiction / Literary" — treat
            # each slash-segment as its own tag so "Fiction" and "Literary"
            # both count, rather than the whole string as one opaque tag.
            for part in c.split("/"):
                part = part.strip()
                if part:
                    category_counter[part] += 1

    authors = []
    for b in books:
        authors.extend(b.get("authors", []))

    page_counts = [b["page_count"] for b in books if b.get("page_count")]
    ratings = [b["average_rating"] for b in books if b.get("average_rating")]

    decades = []
    for b in books:
        d = (b.get("published_date") or "")[:4]
        if d.isdigit():
            decades.append(int(d[:3] + "0"))

    languages = [b.get("language") for b in books if b.get("language")]

    return {
        "n_books":          len(books),
        "top_categories":   [c for c, _ in category_counter.most_common(8)],
        "category_counts":  dict(category_counter),
        "authors":          sorted(set(authors)),
        "avg_page_count":   round(sum(page_counts) / len(page_counts)) if page_counts else None,
        "avg_rating":       round(sum(ratings) / len(ratings), 1) if ratings else None,
        "decades":          sorted(set(decades)),
        "languages":        sorted(set(languages)),
    }
