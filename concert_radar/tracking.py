"""
concert_radar/tracking.py : suivi des concerts par statut.

Le suivi est un dict {clé: fiche} rangé dans les réglages du profil
("cr_tracking"). Chaque fiche garde une copie du concert, pour rester visible
même quand une source ne le renvoie plus. "Pas pour moi" masque le concert.
"""

import datetime

from concert_radar.matching import resolve_alias

INTERESTED, GOING, TICKET, SEEN, NO = (
    "Intéressé", "J'y vais", "Billet pris", "Vu", "Pas pour moi")
STATUSES = [INTERESTED, GOING, TICKET, SEEN, NO]
ACTIVE = (INTERESTED, GOING, TICKET)
_FIELDS = ("date", "artist", "venue", "city", "price", "status", "ticket_url")


def key(event, aliases=None):
    """Date + artiste : le nom d'une salle s'écrit différemment selon la source."""
    return "%s|%s" % (str(event.get("date") or "")[:10],
                      resolve_alias(event.get("artist", ""), aliases))


def set_status(tracking, event, status, aliases=None):
    """Copie du suivi, mise à jour. Un statut vide retire le concert."""
    out, k = dict(tracking or {}), key(event, aliases)
    if not status:
        # Trace du retrait, sinon Songkick le réinscrirait à la recherche suivante.
        if k in out:
            out[k] = {"date": str(event.get("date") or "")[:10], "removed": True}
        return out
    out[k] = dict({f: event.get(f) for f in _FIELDS}, follow=status)
    return out


def sync(tracking, result):
    """Ajoute les concerts marqués sur Songkick et rafraîchit prix, billetterie
    et lien. Un choix fait dans l'app n'est jamais écrasé."""
    out = {k: dict(v) for k, v in (tracking or {}).items()}
    for ev in result.get("attendance", []):
        out.setdefault(key(ev), dict({f: ev.get(f) for f in _FIELDS}, follow=ev["attendance"]))
    for name in ("my_artists", "close_to_taste", "to_verify"):
        for ev in result[name].to_dict("records"):
            item = out.get(key(ev))
            if item and not item.get("removed"):
                for f in ("price", "status", "ticket_url"):
                    if ev.get(f) and ev[f] != "n.c.":
                        item[f] = ev[f]
    # Les traces de retrait ne servent plus une fois la date passée.
    today = datetime.date.today().isoformat()
    return {k: v for k, v in out.items() if not (v.get("removed") and v["date"] < today)}


def items(tracking, statuses=None, upcoming_from=None):
    rows = [dict(v, key=k) for k, v in (tracking or {}).items() if v.get("follow")
            and (statuses is None or v["follow"] in statuses)
            and (upcoming_from is None or str(v.get("date") or "") >= upcoming_from)]
    return sorted(rows, key=lambda r: str(r.get("date") or ""))


def status_of(tracking, event):
    return (tracking or {}).get(key(event), {}).get("follow")
