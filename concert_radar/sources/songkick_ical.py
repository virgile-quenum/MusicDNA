"""
concert_radar/sources/songkick_ical.py : calendrier personnel Songkick.

Songkick propose à chaque membre un flux iCal de ses propres concerts, prévu
pour être lu par une autre application. Deux flux :
  - attendance      : les concerts marqués "J'y vais" ou "Intéressé" ;
  - tracked_artist  : les dates des artistes suivis, dans les villes suivies.

Les villes étant déjà choisies côté Songkick, on ne refiltre pas par région.
"""

import datetime
import hashlib
import re
import urllib.parse

import requests

from concert_radar import cache

FILTERS = ("attendance", "tracked_artist")
_HOSTS = {"songkick.com", "www.songkick.com"}
_USER = re.compile(r"[A-Za-z0-9_.\-]{1,80}")
_UA = "MusicDNA-ConcertRadar/1.0 (lecture du calendrier personnel)"
_MAX_BYTES = 5_000_000


def feed_urls(text):
    """Adresse de calendrier, page de profil ou simple pseudo -> {filtre: url}.
    Lève ValueError si ce n'est pas du Songkick : le serveur ne doit pas aller
    lire n'importe quelle adresse saisie."""
    text = (text or "").strip()
    key = None
    if "/" in text or ":" in text:
        text = re.sub(r"^webcals?://", "https://", text, flags=re.I)
        if "://" not in text:
            text = "https://" + text
        parts = urllib.parse.urlsplit(text)
        if parts.scheme not in ("http", "https") or parts.netloc.lower() not in _HOSTS:
            raise ValueError("adresse non Songkick")
        m = re.match(r"^/(?:[a-z]{2}/)?users/([^/]+)", parts.path)
        user = m.group(1) if m else ""
        key = (urllib.parse.parse_qs(parts.query).get("key") or [None])[0]
    else:
        user = text
    if not _USER.fullmatch(user) or user.strip(".") == "":
        raise ValueError("pseudo Songkick introuvable")
    out = {}
    for name in FILTERS:
        query = {"filter": name}
        if key:
            query["key"] = key
        out[name] = "https://www.songkick.com/users/%s/calendars.ics?%s" % (
            user, urllib.parse.urlencode(query))
    return out


def _unescape(value):
    return re.sub(r"\\([nN,;\\])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value)


def parse_ics(text):
    """Liste de dicts {PROPRIETE: valeur}, une par VEVENT."""
    lines = re.sub(r"\r?\n[ \t]", "", text).splitlines()
    events, current = [], None
    for line in lines:
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            if current is not None:
                events.append(current)
            current = None
        elif current is not None and ":" in line:
            # le séparateur est le premier ":" hors guillemets (paramètres)
            m = re.match(r'((?:[^":]|"[^"]*")+):(.*)$', line)
            if m:
                current.setdefault(m.group(1).split(";")[0].upper(), _unescape(m.group(2)))
    return events


def _status(description):
    d = description.replace("\u2019", "'").lower()
    if "you're going" in d or "i'm going" in d:
        return "J'y vais"
    return "Intéressé"


def to_event(raw, feed):
    m = re.match(r"(\d{4})(\d{2})(\d{2})", raw.get("DTSTART", ""))
    title = raw.get("SUMMARY", "").strip()
    if not m or not title:
        return None
    try:
        date = datetime.date(*map(int, m.groups())).isoformat()
    except ValueError:
        return None
    title = re.sub(r"\s*\([^()]*\d{2,4}\)\s*$", "", title)   # "(12 Feb 27)" final
    location = raw.get("LOCATION", "").strip()
    place = [p.strip() for p in location.split(",") if p.strip()]
    lineup, venue = title, place[0] if place else ""
    head, sep, tail = title.rpartition(" at ")
    if sep and head:
        lineup, venue = head, tail.split(",")[0].strip()
    # Le lieu est redonné dans LOCATION : la ville est le morceau suivant.
    rest = [p for p in place if p.casefold() != venue.casefold()]
    description = raw.get("DESCRIPTION", "")
    url = raw.get("URL", "")
    if not url.startswith("http"):
        link = re.search(r"https?://\S+", description)
        url = link.group(0) if link else ""
    event = {"date": date, "title": title, "lineup_raw": lineup.strip(), "venue": venue,
             "city": rest[0] if rest else "", "url": url, "ticket_url": url,
             "price": None, "status": "n.c.", "source": "songkick"}
    if feed == "attendance":
        event["attendance"] = _status(description)
    else:
        event["followed"] = True
    return event


def _fetch(url):
    try:
        resp = requests.get(url, headers={"User-Agent": _UA}, timeout=15,
                            allow_redirects=False)
    except requests.RequestException as e:
        raise RuntimeError(type(e).__name__) from None
    if resp.status_code != 200:
        raise RuntimeError("http_%d" % resp.status_code)
    if len(resp.content) > _MAX_BYTES:
        raise RuntimeError("fichier trop lourd")
    text = resp.content.decode("utf-8", "replace")
    if "BEGIN:VCALENDAR" not in text:
        raise RuntimeError("ce n'est pas un calendrier")
    return text


def collect_events(feed_text, date_from, date_to):
    """Renvoie (événements, stats). `feed_text` : ce que la personne a saisi."""
    events, stats = [], {"enabled": bool((feed_text or "").strip()), "events_found": 0, "errors": []}
    if not stats["enabled"]:
        return events, stats
    try:
        urls = feed_urls(feed_text)
    except ValueError as e:
        stats["errors"].append(str(e))
        return events, stats
    for feed, url in urls.items():
        key = "songkick_ical:" + hashlib.sha256(url.encode()).hexdigest()
        try:
            text = cache.cached(key, cache.TTL_SONGKICK_ICAL, lambda: _fetch(url))
        except RuntimeError as e:
            stats["errors"].append("%s : %s" % (feed, e))
            continue
        for raw in parse_ics(text):
            ev = to_event(raw, feed)
            if not ev or ev["date"] < date_from:
                continue
            # Un concert où la personne va reste utile même au-delà de la période.
            if feed == "tracked_artist" and ev["date"] > date_to:
                continue
            events.append(ev)
    stats["events_found"] = len(events)
    return events, stats
