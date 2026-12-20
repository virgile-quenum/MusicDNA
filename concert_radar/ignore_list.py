"""
concert_radar/ignore_list.py — a small persisted list of artists to exclude
from "my artists" entirely, regardless of how many hours they show in the
Spotify export.

Why this exists and why it's separate from overrides.yaml: overrides.yaml
answers "is this real-world artist still touring?" (a fact about the
artist). This file answers a different question — "did *I* actually
listen to this, or is it noise in my own export?" — which only the
account owner can judge. A shared Spotify account (kids, a houseguest
borrowing it for a while) can put tens of hours against an artist the
owner never listens to, at a volume high enough to outrank their real
taste. No signal in the raw play history reliably tells those apart
(see concert_radar/profile.py's kids-content filter, which only catches
explicit nursery-rhyme keywords, not "someone else used my account").

So this is a manual, user-maintained blocklist: once added, an artist
never reappears in "my artists" or feeds the similar-artist expansion,
no matter how the export changes. Stored as plain YAML, committed
alongside overrides.yaml/aliases.yaml (NOT under concert_radar/data/,
which is gitignored cache and would be wiped on every fresh deploy) —
this file is config, not cache, so it has to ship with the repo to
survive a Railway redeploy.
"""

import os

import yaml

_IGNORE_PATH = os.path.join(os.path.dirname(__file__), "ignored_artists.yaml")


def _normalise(name):
    # Deliberately reuses the loose, no-accent/no-punctuation matching
    # that profile.py / matching.py use everywhere else, so "Booba",
    # "booba", "BOOBA " all collide to the same ignore entry.
    from concert_radar.profile import normalise_name
    return normalise_name(name)


def load_ignored():
    """Returns the set of normalised artist names currently ignored."""
    if not os.path.exists(_IGNORE_PATH):
        return set()
    with open(_IGNORE_PATH, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    names = raw.get("ignored", []) or []
    return {_normalise(n) for n in names}


def load_ignored_display():
    """Returns the ignore list as originally typed (for showing in the UI),
    sorted alphabetically. Falls back to [] if the file doesn't exist."""
    if not os.path.exists(_IGNORE_PATH):
        return []
    with open(_IGNORE_PATH, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return sorted(raw.get("ignored", []) or [], key=str.lower)


def save_ignored(display_names):
    """Overwrites the ignore list with `display_names` (as typed by the
    user, deduped case-insensitively, sorted for a stable diff)."""
    os.makedirs(os.path.dirname(_IGNORE_PATH), exist_ok=True)
    seen = set()
    deduped = []
    for n in display_names:
        n = (n or "").strip()
        if not n:
            continue
        key = _normalise(n)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(n)
    deduped.sort(key=str.lower)
    with open(_IGNORE_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump({"ignored": deduped}, f, allow_unicode=True, sort_keys=False)
    return deduped


def filter_dataframe(dfm, ignored=None):
    """Drops every play row whose artistName normalises to an ignored
    entry. Call this before profile.build_artist_profile so ignored
    artists never enter the affinity ranking, the similar-artist
    expansion, or any event search."""
    if dfm is None or dfm.empty:
        return dfm
    ignored = ignored if ignored is not None else load_ignored()
    if not ignored:
        return dfm
    mask = ~dfm["artistName"].apply(lambda a: _normalise(a) in ignored)
    return dfm[mask]
