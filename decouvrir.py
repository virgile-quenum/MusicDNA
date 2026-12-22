"""
decouvrir.py : artistes à découvrir, d'après Last.fm.

On part des artistes les plus écoutés récemment et depuis toujours. Un artiste
proposé par plusieurs de tes favoris remonte ; ceux que tu connais déjà sont
retirés.
"""

from html import escape
from urllib.parse import quote

import pandas as pd
import streamlit as st

import lastfm
import prefs
from concert_radar import similar
from concert_radar.profile import normalise_name

KNOWN_PLAYS = 3


def seeds(dfm, n=12):
    """{artiste: poids}, moitié récent, moitié historique."""
    recent = dfm[dfm['ts'] > dfm['ts'].max() - pd.DateOffset(years=1)]
    out = {}
    for df, weight in ((recent, 1.0), (dfm, 0.6)):
        top = df.groupby('artistName')['ms'].sum().nlargest(n)
        for artist, ms in top.items():
            out[artist] = max(out.get(artist, 0), weight * (ms / top.iloc[0]) ** 0.5)
    return out


def recommend(dfm, fetch, hidden=(), limit=20):
    """fetch(artiste) -> [{name, match, url}] ou None. Renvoie (liste, nb d'échecs)."""
    plays = dfm.groupby(dfm['artistName'].map(
        {a: normalise_name(a) for a in dfm['artistName'].unique()})).size()
    known = set(plays[plays >= KNOWN_PLAYS].index) | {normalise_name(h) for h in hidden}
    scores, failed = {}, 0
    start = seeds(dfm)
    for artist, weight in start.items():
        found = fetch(artist)
        if found is None:
            failed += 1
            continue
        for s in found:
            key = normalise_name(s['name'])
            if not key or key in known:
                continue
            item = scores.setdefault(key, {'name': s['name'], 'url': s.get('url', ''), 'score': 0, 'via': []})
            item['score'] += s['match'] * weight
            item['via'].append((s['match'] * weight, artist))
    ranked = sorted(scores.values(), key=lambda x: -x['score'])[:limit]
    for item in ranked:
        item['via'] = [a for _, a in sorted(item['via'], reverse=True)[:3]]
    return ranked, failed


def render(dfm):
    st.title("Artistes à découvrir")
    if not lastfm.is_available():
        st.warning("La clé Last.fm manque sur le serveur (LASTFM_API_KEY).")
        return
    hidden = prefs.get('reco_hidden') or []
    with st.spinner("Je compare avec Last.fm..."):
        items, failed = recommend(dfm, similar.get_similar_cached, hidden)
    if not items:
        st.info("Rien à proposer pour l'instant." if not failed else
                "Last.fm ne répond pas. Réessaie dans quelques minutes.")
        return
    if failed:
        st.caption("Liste incomplète : Last.fm n'a pas répondu pour %d artiste(s)." % failed)
    st.caption("Des artistes que tu n'as presque jamais écoutés, proches de tes favoris récents et de toujours.")
    for i, a in enumerate(items):
        c1, c2 = st.columns([4, 1])
        with c1:
            st.markdown(
                "<div style='background:#0f0f0f;border:1px solid #1e1e1e;border-left:3px solid #7C3AED;"
                "border-radius:8px;padding:12px 14px;color:#ddd;'><b>" + escape(a['name']) + "</b><br>"
                "<span style='color:#999;font-size:.85em;'>Proche de " + escape(", ".join(a['via'])) + "</span><br>"
                "<a href='https://open.spotify.com/search/" + quote(a['name'], safe="") +
                "' target='_blank' rel='noopener' style='color:#A78BFA;font-size:.85em;'>Écouter sur Spotify</a></div>",
                unsafe_allow_html=True)
        with c2:
            if st.button("Pas pour moi", key="hide_%s" % normalise_name(a['name']), use_container_width=True):
                prefs.put('reco_hidden', hidden + [a['name']])
                st.rerun()
