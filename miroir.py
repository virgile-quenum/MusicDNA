"""
miroir.py : ce que tu crois écouter, face à ce que tu écoutes.

On demande d'abord, on montre ensuite. L'app n'affiche que des faits et des
écarts ; elle n'en tire pas de trait de caractère.
"""

import difflib
from html import escape

import pandas as pd
import streamlit as st

import prefs
from concert_radar.profile import normalise_name

VIOLET, GREEN, AMBER = "#7C3AED", "#1DB954", "#f59e0b"
MOMENTS = {"Matin (6h à 12h)": range(6, 12), "Après-midi (12h à 18h)": range(12, 18),
           "Soir (18h à minuit)": range(18, 24), "Nuit (minuit à 6h)": range(0, 6)}
PERIODS = ["12 derniers mois de l'export", "Depuis toujours"]


def _window(df, period):
    if df is None or df.empty or period == PERIODS[1]:
        return df
    return df[df['ts'] > df['ts'].max() - pd.DateOffset(years=1)]


def _ranking(df):
    """Artistes classés par heures, variantes d'écriture regroupées."""
    g = df.groupby('artistName')['ms'].sum().sort_values(ascending=False).reset_index()
    g['key'] = g['artistName'].map(normalise_name)
    g = g[g['key'] != ""]
    out = g.groupby('key', sort=False).agg(name=('artistName', 'first'), ms=('ms', 'sum'))
    out = out.sort_values('ms', ascending=False)
    out['hours'] = out['ms'] / 3_600_000
    out['rank'] = range(1, len(out) + 1)
    return out


def _find(name, ranking):
    key = normalise_name(name)
    if key in ranking.index:
        return key
    close = difflib.get_close_matches(key, ranking.index, n=1, cutoff=0.85)
    return close[0] if close else None


def replay_share(df_all, period):
    """Sur 100 écoutes de la période, combien sont des titres déjà joués avant ?"""
    d = df_all.sort_values('ts')
    seen = d.duplicated(['artistName', 'trackName'])
    part = _window(d, period)
    return round(100 * seen.loc[part.index].mean())


def compare(guess, dfm):
    """guess : period, artists, hours_week, moment, replay. Renvoie les faits."""
    df = _window(dfm, guess['period'])
    ranking = _ranking(df)
    top5 = list(ranking.index[:5])
    rows, found = [], set()
    for name in guess['artists']:
        key = _find(name, ranking)
        if key in found:
            continue
        if key is None:
            rows.append({'name': name, 'rank': None, 'hours': 0.0, 'hit': False})
            continue
        found.add(key)
        r = ranking.loc[key]
        rows.append({'name': r['name'], 'rank': int(r['rank']),
                     'hours': float(r['hours']), 'hit': key in top5})
    weeks = max((df['ts'].max() - df['ts'].min()).days / 7, 1)
    by_moment = {m: int(df[df['hour'].isin(h)]['ms'].sum()) for m, h in MOMENTS.items()}
    return {
        'rows': rows,
        'hits': sum(r['hit'] for r in rows),
        'top5': [{'name': ranking.loc[k, 'name'], 'hours': float(ranking.loc[k, 'hours']),
                  'guessed': k in found} for k in top5],
        'hours_week': round(df['ms'].sum() / 3_600_000 / weeks, 1),
        'moment': max(by_moment, key=by_moment.get),
        'replay': replay_share(dfm, guess['period']),
        'start': df['ts'].min(), 'end': df['ts'].max(),
    }


def _card(content, color=VIOLET):
    st.markdown("<div style='background:#0f0f0f;border:1px solid #1e1e1e;border-left:3px solid "
                + color + ";border-radius:8px;padding:12px 14px;margin-bottom:8px;color:#ddd;'>"
                + content + "</div>", unsafe_allow_html=True)


def _h(hours):
    return "%dh" % round(hours) if hours >= 1 else "%d min" % round(hours * 60)


def _form(saved):
    st.markdown("Réponds de tête, sans aller voir les autres pages. Je te montre ensuite la réalité.")
    with st.form("miroir_form"):
        period = st.radio("On parle de quelle période ?", PERIODS, horizontal=True,
                          index=PERIODS.index(saved.get('period', PERIODS[0])))
        st.markdown("**Tes 5 artistes les plus écoutés**")
        old = (saved.get('artists') or []) + [""] * 5
        names = [st.text_input("Artiste %d" % (i + 1), value=old[i], key="mir_a%d" % i,
                               max_chars=80) for i in range(5)]
        hours = st.slider("Combien d'heures de musique par semaine ?", 0, 50,
                          int(saved.get('hours_week', 10)))
        moment = st.radio("Tu écoutes surtout...", list(MOMENTS), horizontal=True,
                          index=list(MOMENTS).index(saved.get('moment', "Soir (18h à minuit)")))
        replay = st.slider("Sur 100 écoutes, combien sont des titres que tu avais déjà joués ?",
                           0, 100, int(saved.get('replay', 50)))
        if st.form_submit_button("Voir la réalité", type="primary"):
            artists = [n.strip() for n in names if n.strip()]
            if len(artists) < 3:
                st.error("Donne au moins 3 artistes.")
                return
            prefs.put('miroir', {'period': period, 'artists': artists, 'hours_week': hours,
                                 'moment': moment, 'replay': replay})
            st.session_state['miroir_show'] = True
            st.rerun()


def render(dfm):
    st.title("Le miroir")
    st.caption("Ce que tu crois écouter, face à ce que tu écoutes vraiment.")
    guess = prefs.get('miroir') or {}
    if not guess or not st.session_state.get('miroir_show', True):
        _form(guess)
        return

    r = compare(guess, dfm)
    n = len(r['rows'])
    st.subheader("%d sur %d dans ton vrai top 5" % (r['hits'], n))
    st.caption("Période : du %s au %s." % (r['start'].strftime('%d/%m/%Y'), r['end'].strftime('%d/%m/%Y')))

    left, right = st.columns(2)
    with left:
        st.markdown("**Ce que tu as dit**")
        for row in r['rows']:
            if row['rank'] is None:
                txt, color = "aucune écoute trouvée sur la période", AMBER
            else:
                txt, color = "n°%d, %s" % (row['rank'], _h(row['hours'])), GREEN if row['hit'] else AMBER
            _card("<b>" + escape(row['name']) + "</b><br>" + txt, color)
    with right:
        st.markdown("**Ton vrai top 5**")
        for i, t in enumerate(r['top5'], 1):
            _card("<b>%d. %s</b><br>%s%s" % (i, escape(t['name']), _h(t['hours']),
                  "" if t['guessed'] else ", tu ne l'as pas cité"), GREEN if t['guessed'] else VIOLET)

    st.markdown("**Tes habitudes**")
    for label, said, real in [
        ("Heures de musique par semaine", "%dh" % guess['hours_week'], ("%.1fh" % r['hours_week']).replace(".", ",")),
        ("Moment préféré", guess['moment'], r['moment']),
        ("Titres déjà joués avant, sur 100 écoutes", str(guess['replay']), str(r['replay'])),
    ]:
        _card("%s<br>Tu as dit <b>%s</b>. En réalité : <b>%s</b>." % (label, said, real))
    st.caption("Limite : l'app ne voit que Spotify. La radio, YouTube ou les vinyles n'y sont pas, "
               "et un compte partagé fausse le résultat (voir « Pas moi » dans le menu de gauche).")
    if st.button("Recommencer"):
        st.session_state['miroir_show'] = False
        st.rerun()
