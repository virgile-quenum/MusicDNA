import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from book_match.profile import build_profile


def _book(title, author, categories=None, published_date="", page_count=None,
          average_rating=None, language=""):
    return {
        "title": title,
        "authors": [author] if isinstance(author, str) else author,
        "categories": categories or [],
        "published_date": published_date,
        "page_count": page_count,
        "average_rating": average_rating,
        "language": language,
    }


def test_build_profile_empty_list():
    profile = build_profile([])
    assert profile["n_books"] == 0
    assert profile["top_categories"] == []
    assert profile["authors"] == []
    assert profile["avg_page_count"] is None
    assert profile["avg_rating"] is None
    assert profile["decades"] == []


def test_build_profile_splits_slash_categories():
    books = [
        _book("Ségou", "Maryse Condé", categories=["Fiction / Historical"]),
        _book("Azteca", "Gary Jennings", categories=["Fiction / Historical / Adventure"]),
    ]
    profile = build_profile(books)
    assert profile["category_counts"]["Fiction"] == 2
    assert profile["category_counts"]["Historical"] == 2
    assert profile["category_counts"]["Adventure"] == 1


def test_build_profile_authors_sorted_and_deduped():
    books = [
        _book("Book A", "Zora Author"),
        _book("Book B", "Amadou Author"),
        _book("Book C", "Zora Author"),  # repeat author
    ]
    profile = build_profile(books)
    assert profile["authors"] == ["Amadou Author", "Zora Author"]


def test_build_profile_averages_ignore_missing_values():
    books = [
        _book("A", "X", page_count=400, average_rating=4.0),
        _book("B", "Y", page_count=None, average_rating=None),
        _book("C", "Z", page_count=600, average_rating=5.0),
    ]
    profile = build_profile(books)
    assert profile["avg_page_count"] == 500
    assert profile["avg_rating"] == 4.5


def test_build_profile_decades_from_published_date():
    books = [
        _book("A", "X", published_date="1984-01-01"),
        _book("B", "Y", published_date="1989"),
        _book("C", "Z", published_date="2016-05-01"),
        _book("D", "W", published_date=""),       # no date: ignored
        _book("E", "V", published_date="n.d."),    # garbage: ignored
    ]
    profile = build_profile(books)
    assert profile["decades"] == [1980, 2010]


def test_build_profile_languages_deduped_and_sorted():
    books = [
        _book("A", "X", language="fr"),
        _book("B", "Y", language="en"),
        _book("C", "Z", language="fr"),
    ]
    profile = build_profile(books)
    assert profile["languages"] == ["en", "fr"]


def test_build_profile_top_categories_most_common_first():
    books = [
        _book("A", "X", categories=["Fiction"]),
        _book("B", "Y", categories=["Fiction"]),
        _book("C", "Z", categories=["Fiction", "History"]),
        _book("D", "W", categories=["History"]),
    ]
    profile = build_profile(books)
    # Fiction appears 3x, History 2x
    assert profile["top_categories"][0] == "Fiction"
    assert profile["top_categories"][1] == "History"
