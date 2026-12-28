"""
concert_radar/sources/ticketmaster.py : API Discovery v2 de Ticketmaster.

Une seule recherche géographique (musique, autour de Paris), découpée par
semaine, puis croisée avec les artistes de la personne. C'est bien moins
d'appels qu'une requête par artiste, et aucun nom d'artiste n'est envoyé.

Limites de l'API : 5 requêtes/s, 5 000/jour, et pas d'accès au-delà du 1000e
résultat d'une même recherche (d'où le découpage par semaine).
"""

import datetime
import os

import requests

from concert_radar import cache
from concert_radar.rate_limit import throttle
from concert_radar.region import event_in_region

URL = "https://app.ticketmaster.com/discovery/v2/events.json"
HOST = "app.ticketmaster.com"
GEO_POINT = "u09tvw0f"   # geohash du centre de Paris
RADIUS_KM = 60
PAGE_SIZE = 200
MAX_PAGES = 5            # 5 x 200 = 1000, plafond de l'API

STATUS = {"onsale": "En vente", "offsale": "Hors vente", "cancelled": "Annulé",
          "canceled": "Annulé", "postponed": "Reporté", "rescheduled": "Nouvelle date"}


def _api_key():
    return os.environ.get("TICKETMASTER_API_KEY", "").strip()


def is_enabled():
    return bool(_api_key())


def _fetch_page(start, end, page):
    """Renvoie le JSON d'une page, ou lève RuntimeError. Le message ne contient
    jamais l'URL, qui porte la clé."""
    throttle(HOST, min_interval=0.25)
    try:
        resp = requests.get(URL, timeout=15, params={
            "apikey": _api_key(), "geoPoint": GEO_POINT, "radius": RADIUS_KM, "unit": "km",
            "countryCode": "FR", "classificationName": "music", "locale": "*",
            "startDateTime": start + "T00:00:00Z", "endDateTime": end + "T23:59:59Z",
            "size": PAGE_SIZE, "page": page, "sort": "date,asc"})
    except requests.RequestException as e:
        raise RuntimeError(type(e).__name__) from None
    if resp.status_code != 200:
        raise RuntimeError("http_%d" % resp.status_code)
    try:
        return resp.json()
    except ValueError:
        raise RuntimeError("bad_json") from None


def _slim(raw):
    """Ne garde que l'utile : une réponse brute pèse plusieurs Mo."""
    emb = raw.get("_embedded") or {}
    venue = (emb.get("venues") or [{}])[0]
    dates = raw.get("dates") or {}
    prices = [p for p in raw.get("priceRanges") or [] if p.get("min") is not None]
    price = None
    if prices:
        low = min(p["min"] for p in prices)
        high = max(p.get("max") or p["min"] for p in prices)
        price = "%.0f €" % low if round(low) == round(high) else "%.0f à %.0f €" % (low, high)
        if prices[0].get("currency") not in (None, "EUR"):
            price = price.replace("€", prices[0]["currency"])
    return {
        "date": (dates.get("start") or {}).get("localDate"),
        "title": raw.get("name", ""),
        "performers": [a["name"] for a in emb.get("attractions") or [] if a.get("name")],
        "venue": venue.get("name", ""),
        "city": (venue.get("city") or {}).get("name", ""),
        "postcode": venue.get("postalCode", ""),
        "url": raw.get("url", ""),
        "price": price,
        "status": STATUS.get((dates.get("status") or {}).get("code"), "n.c."),
    }


def _fetch_window(start, end):
    events, truncated = [], False
    for page in range(MAX_PAGES):
        data = _fetch_page(start, end, page)
        events += [_slim(e) for e in (data.get("_embedded") or {}).get("events") or []]
        total = (data.get("page") or {}).get("totalPages", 0)
        if page + 1 >= total:
            break
        truncated = page + 1 == MAX_PAGES
    return {"events": events, "truncated": truncated}


def collect_events(date_from, date_to, region_communes):
    """Renvoie (événements, stats)."""
    events, stats = [], {"enabled": is_enabled(), "events_found": 0, "errors": []}
    if not stats["enabled"]:
        return events, stats
    day, last = datetime.date.fromisoformat(date_from), datetime.date.fromisoformat(date_to)
    seen = set()
    while day <= last:
        end = min(day + datetime.timedelta(days=6), last)
        start_s, end_s = day.isoformat(), end.isoformat()
        try:
            window = cache.cached("ticketmaster:%s:%s" % (start_s, end_s), cache.TTL_TICKETMASTER,
                                  lambda: _fetch_window(start_s, end_s))
        except RuntimeError as e:
            stats["errors"].append("%s : %s" % (start_s, e))
            if str(e) in ("http_401", "http_403", "http_429"):
                break   # clé refusée ou quota atteint : inutile d'insister
            day = end + datetime.timedelta(days=1)
            continue
        if window["truncated"]:
            stats["errors"].append("%s : plus de 1000 concerts, liste incomplète" % start_s)
        for ev in window["events"]:
            ident = (ev["date"], ev["title"], ev["venue"])
            if not ev["date"] or ident in seen:
                continue
            seen.add(ident)
            if event_in_region(ev["city"], ev["postcode"], region_communes):
                events.append(dict(ev, ticket_url=ev["url"], source="ticketmaster"))
        day = end + datetime.timedelta(days=1)
    stats["events_found"] = len(events)
    return events, stats
