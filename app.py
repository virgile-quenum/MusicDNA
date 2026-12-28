import importlib

import pandas as pd
import streamlit as st

import account
import exclusions
import prefs
import storage
from spotify_auth import get_auth_url, handle_callback, is_authenticated, render_connect_button

st.set_page_config(page_title="MusicDNA", page_icon="🎵",
                   layout="wide", initial_sidebar_state="auto")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;900&display=swap');
html, body, p, h1, h2, h3, li, label, input, button, .stMarkdown { font-family: 'Inter', sans-serif; }
[data-testid="stSidebar"] { background: #0a0a0a; border-right: 1px solid #1a1a1a; }
.metric-card { background:#0f0f0f; border:1px solid #1e1e1e; border-radius:12px; padding:18px; text-align:center; margin:4px 0; }
.metric-val { font-size:1.9em; font-weight:900; color:#A78BFA; }
.metric-lbl { font-size:.78em; color:#aaa; margin-top:5px; }
.insight { background:#0f0f0f; border-left:3px solid #7C3AED; border-radius:6px; padding:11px 15px; margin:7px 0; font-size:.87em; color:#ddd; line-height:1.7; }
.shame { background:#0f0505; border-left:3px solid #dc2626; border-radius:6px; padding:11px 15px; margin:7px 0; font-size:.87em; color:#ddd; line-height:1.7; }
h1 { color:#fff !important; }
h2 { color:#A78BFA !important; font-size:1em !important; text-transform:uppercase; letter-spacing:.09em; }
h3 { color:#fff !important; }
.stTabs [aria-selected="true"] { color:#A78BFA !important; }
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

handle_callback()


@st.cache_resource
def _weekly_digest():
    from concert_radar import digest
    return digest.start_scheduler()


if storage.profiles_enabled():
    _weekly_digest()

# ── Porte d'entrée ────────────────────────────────────────────────────────────
# Avec un code d'invitation configuré, l'app est réservée aux profils.
if storage.profiles_enabled() and not prefs.profile():
    account.render_gate()
    st.stop()

# ── Rubriques ─────────────────────────────────────────────────────────────────
# (libellé, module, arguments). Les arguments sont des clés de `ctx`.
SECTIONS = {
    "Mes goûts": [
        ("Vue d'ensemble",      "overview",         ("dfm", "dfd", "kids_on", "lib", "playlists")),
        ("Artistes et titres",  "artists",          ("df",)),
        ("Likes",               "likes_autopsy",    ("dfm", "lib", "dfd")),
        ("Playlists",           "playlist_autopsy", ("dfm", "playlists")),
    ],
    "Mon évolution": [
        ("Année par année",     "mon_evolution",    ("dfm", "dfp")),
        ("Moments marquants",   "witness",          ("dfm", "dfd")),
        ("Oubliés",             "forgotten",        ("dfm",)),
        ("Goûts récents",       "taste_drift",      ("dfm",)),   # demande Spotify connecté
        ("Vie de parent",       "parent_mode",      ("dfm", "dfd", "none")),
    ],
    "Mes podcasts": [
        ("Podcasts",            "podcast_autopsy",  ("dfp",)),
    ],
    "À découvrir": [
        ("Artistes",            "decouvrir",          ("dfm",)),
        ("Concerts",            "concert_radar.page", ("dfm",)),
        ("Livres",              "book_match.page",    ()),
        ("Pépites cachées",     "explore",            ("dfm",)),
    ],
    "Mon portrait": [
        ("Le miroir",           "miroir",           ("dfm",)),
        ("Qui es-tu ?",         "who_you_are",      ("dfm", "dfd", "lib", "playlists")),
    ],
    "Fun": [
        ("Horoscope",           "horoscope",        ("dfm", "dfd", "lib", "playlists")),
        ("Jumeau célèbre",      "celebrity_twin",   ("dfm",)),
        ("Hall of Shame",       "hall_of_shame",    ("dfm", "lib", "playlists")),
    ],
}
NO_DATA_NEEDED = {"book_match.page"}

# Résultats calculés par les pages : à refaire dès que les données changent.
DERIVED = ("score", "who_traits", "who_narrative", "who_moments", "cr_result",
           "genre_inline_data", "quiz_done", "gap_shown")


def current_view():
    """Données de la personne, filtre "Pas moi" appliqué."""
    raw = st.session_state.get("raw")
    if not raw:
        return None
    not_me = prefs.get("not_me") or []
    key = (id(raw), tuple(sorted(not_me)))
    if st.session_state.get("_view_key") != key:
        for k in DERIVED:
            st.session_state.pop(k, None)
        st.session_state["_view"] = exclusions.apply(raw, not_me)
        st.session_state["_view_key"] = key
    return st.session_state["_view"]


view = current_view()
has_data = bool(view) and not view["dfm"].empty

# ── Menu de gauche : compte, données, filtres ─────────────────────────────────
with st.sidebar:
    st.markdown("### MusicDNA")
    account.render_account()
    if has_data:
        d = view["dfm"]
        st.caption("Du %s au %s, %dh de musique." % (
            d["ts"].min().strftime("%d/%m/%Y"), d["ts"].max().strftime("%d/%m/%Y"),
            d["ms"].sum() / 3_600_000))
    if st.session_state.get("raw"):
        st.markdown("**Pas moi**")
        account.render_not_me(st.session_state["raw"])
        kids_on = st.toggle("Inclure les contenus pour enfants", value=False)
        with st.expander("Mettre à jour mes données"):
            account.render_upload()
    else:
        kids_on = False
    if is_authenticated():
        st.markdown("**Spotify en direct**")
        st.caption("Connecté.")
        if st.button("Déconnecter Spotify", use_container_width=True):
            del st.session_state["spotify_token"]
            st.rerun()
    elif get_auth_url() != "#":
        st.markdown("**Spotify en direct**")
        st.caption("Facultatif, 5 personnes maximum. Il faudra te reconnecter à ton profil au retour.")
        render_connect_button("Connecter Spotify")

# ── Navigation principale ─────────────────────────────────────────────────────
section = st.segmented_control("Rubrique", list(SECTIONS), default="Mes goûts",
                               key="nav_section", label_visibility="collapsed") or "Mes goûts"
pages = SECTIONS[section]
label = pages[0][0]
if len(pages) > 1:
    label = st.segmented_control("Page", [p[0] for p in pages], default=label,
                                 key="nav_" + section, label_visibility="collapsed") or label
module, args = next((m, a) for l, m, a in pages if l == label)

if not has_data and module not in NO_DATA_NEEDED:
    if st.session_state.get("raw"):
        st.info("Il ne reste aucune écoute avec le filtre « Pas moi » actuel.")
    elif section == "Mes goûts" and is_authenticated():
        import spotify_mode
        spotify_mode.render()
        account.render_upload()
    else:
        import landing
        landing.render()
        account.render_upload()
    st.stop()

ctx = {"none": []}
if has_data:
    dfm, dfd = view["dfm"], view["dfd"]
    ctx.update(dfm=dfm, dfd=dfd, dfp=view.get("dfp", pd.DataFrame()), lib=view["lib"],
               playlists=view["playlists"], kids_on=kids_on,
               df=pd.concat([dfm, dfd]) if kids_on and not dfd.empty else dfm)
    if module in ("overview", "who_you_are", "horoscope") and "score" not in st.session_state:
        import score
        import who_you_are
        st.session_state["score"] = score.compute_score(dfm, dfd, view["lib"], view["playlists"])
        who_you_are.prefetch_traits(dfm, dfd)

importlib.import_module(module).render(*[ctx[a] for a in args])
