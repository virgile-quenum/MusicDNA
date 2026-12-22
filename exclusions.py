"""
exclusions.py : le filtre "Pas moi".

Un compte partagé fausse tout : écoutes, mais aussi likes et playlists. Les
artistes exclus sont donc retirés partout, avant toute analyse.
"""

from concert_radar.profile import normalise_name


def keys(names):
    return {k for k in (normalise_name(n) for n in names or []) if k}


def apply(parsed, names):
    """Copie filtrée des données ; l'original n'est pas modifié."""
    out = dict(parsed)
    drop = keys(names)
    if not drop:
        return out
    dfm = parsed['dfm']
    if dfm is not None and not dfm.empty:
        artists = dfm['artistName'].unique()
        bad = {a for a in artists if normalise_name(a) in drop}
        out['dfm'] = dfm[~dfm['artistName'].isin(bad)].reset_index(drop=True)
    lib = parsed.get('lib')
    if isinstance(lib, dict) and lib.get('tracks'):
        out['lib'] = dict(lib, tracks=[
            t for t in lib['tracks'] if normalise_name(t.get('artist')) not in drop])
    out['playlists'] = [
        dict(p, items=[i for i in p.get('items', [])
                       if normalise_name((i.get('track') or {}).get('artistName')) not in drop])
        for p in parsed.get('playlists') or []]
    return out
