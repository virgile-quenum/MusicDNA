"""
Offline tests for concert_radar/ignore_list.py — the manual per-artist
exclusion list for shared-account noise (see that module's docstring).
"""

import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from concert_radar import ignore_list


@pytest.fixture(autouse=True)
def isolated_ignore_file(tmp_path, monkeypatch):
    """Point the module at a throwaway file so tests never touch the real
    concert_radar/ignored_artists.yaml."""
    monkeypatch.setattr(ignore_list, "_IGNORE_PATH", str(tmp_path / "test_ignored.yaml"))
    yield


def test_load_ignored_empty_when_file_absent():
    assert ignore_list.load_ignored() == set()
    assert ignore_list.load_ignored_display() == []


def test_save_and_load_round_trip():
    saved = ignore_list.save_ignored(["Booba", "GIMS"])
    assert saved == ["Booba", "GIMS"]  # sorted case-insensitively, already in order
    assert ignore_list.load_ignored_display() == ["Booba", "GIMS"]


def test_save_dedupes_case_insensitively():
    saved = ignore_list.save_ignored(["Booba", "booba", "BOOBA "])
    assert saved == ["Booba"]


def test_save_strips_blank_lines():
    saved = ignore_list.save_ignored(["Booba", "", "   ", "GIMS"])
    assert saved == ["Booba", "GIMS"]


def test_save_sorts_case_insensitively():
    saved = ignore_list.save_ignored(["zz top", "Booba", "aerosmith"])
    assert saved == ["aerosmith", "Booba", "zz top"]


def test_load_ignored_matches_loosely_normalised_names():
    ignore_list.save_ignored(["Booba", "GIMS"])
    ignored = ignore_list.load_ignored()
    # normalise_name lowercases, strips accents/punctuation — these should
    # all collide with the same stored entries.
    from concert_radar.profile import normalise_name
    assert normalise_name("booba") in ignored
    assert normalise_name("Gims") in ignored
    assert normalise_name("Drake") not in ignored


def test_filter_dataframe_drops_ignored_artists():
    ignore_list.save_ignored(["Booba", "GIMS"])
    dfm = pd.DataFrame({
        "artistName": ["Booba", "Drake", "GIMS", "Terry Callier"],
        "ms": [100, 200, 300, 400],
    })
    filtered = ignore_list.filter_dataframe(dfm)
    assert set(filtered["artistName"]) == {"Drake", "Terry Callier"}


def test_filter_dataframe_noop_when_ignore_list_empty():
    dfm = pd.DataFrame({"artistName": ["Drake", "Booba"], "ms": [100, 200]})
    filtered = ignore_list.filter_dataframe(dfm)
    assert len(filtered) == 2


def test_filter_dataframe_handles_empty_input():
    assert ignore_list.filter_dataframe(pd.DataFrame()).empty
    assert ignore_list.filter_dataframe(None) is None


def test_filter_dataframe_accepts_explicit_ignored_set():
    dfm = pd.DataFrame({"artistName": ["Drake", "Booba"], "ms": [100, 200]})
    # explicit set passed in, bypassing whatever's on disk
    filtered = ignore_list.filter_dataframe(dfm, ignored={"drake"})
    assert list(filtered["artistName"]) == ["Booba"]
