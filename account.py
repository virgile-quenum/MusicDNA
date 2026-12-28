"""account.py : connexion, création de profil, import et suppression des données."""

import os
import zipfile

import streamlit as st

import parsing
import prefs
import storage
from spotify_auth import get_auth_url, is_authenticated, render_connect_button


def _enter(profile):
    st.session_state['profile'] = profile
    st.session_state['_prefs'] = {}
    st.session_state['raw'] = storage.load_history(profile['id'])
    st.session_state.pop('_view_key', None)
    st.rerun()


def render_gate():
    """Page d'entrée quand un code d'invitation est configuré."""
    st.title("MusicDNA")
    st.markdown("Ce que tu écoutes, comment ça change avec le temps, et quoi découvrir ensuite.")
    invited = st.query_params.get("invite", "")
    first = storage.needs_owner()
    order = ["Créer mon profil", "J'ai déjà un profil"] if invited or first else ["J'ai déjà un profil", "Créer mon profil"]
    tabs = dict(zip(order, st.tabs(order)))
    with tabs["J'ai déjà un profil"], st.form("login"):
        name = st.text_input("Prénom ou pseudo", key="login_name")
        pw = st.text_input("Mot de passe", type="password", key="login_pw")
        if st.form_submit_button("Entrer", type="primary"):
            profile, err = storage.login(name, pw)
            st.error(err) if err else _enter(profile)
    with tabs["Créer mon profil"], st.form("signup"):
        if first:
            st.info("Premier profil : il sera propriétaire de l'app et pourra inviter ses proches.")
            code = ""
        else:
            code = st.text_input("Code d'invitation", value=invited, key="su_code", type="password")
        name = st.text_input("Prénom ou pseudo", key="su_name", max_chars=40)
        pw = st.text_input("Mot de passe (8 caractères minimum)", type="password", key="su_pw")
        st.caption(PRIVACY)
        if st.form_submit_button("Créer", type="primary"):
            profile, err = storage.create_profile(name, pw, code)
            st.error(err) if err else _enter(profile)


PRIVACY = (
    "Ce que l'app garde : tes écoutes, tes likes, tes playlists et tes réglages. Ton fichier d'origine "
    "n'est pas conservé. Les autres profils ne voient rien, mais la personne qui héberge l'app a "
    "techniquement accès au serveur. Des noms d'artistes sont envoyés à Last.fm, MusicBrainz et Bandsintown ; "
    "si tu actives le mail des concerts, ton adresse et la liste envoyée passent par Resend ; un résumé "
    "de tes écoutes ou tes livres sont envoyés à Claude (Anthropic) pour rédiger le portrait et les "
    "conseils de lecture. Tu peux tout supprimer à tout moment.")


def render_spotify():
    """Connexion directe au compte Spotify, si elle est configurée."""
    error = st.session_state.get("oauth_error")
    if error:
        st.error("Spotify n'a pas accepté la connexion (%s)." % str(error)[:160])
    if is_authenticated():
        st.caption("Compte Spotify connecté. Voir la page Mes goûts > En direct.")
        if st.button("Déconnecter Spotify", use_container_width=True):
            del st.session_state["spotify_token"]
            st.rerun()
    elif get_auth_url() != "#":
        render_connect_button("Connecter mon compte Spotify")
        st.caption("Immédiat : tes tops actuels et tes 50 dernières écoutes. Spotify ne donne pas "
                   "l'historique complet par ce moyen, d'où les fichiers. Réservé à 5 comptes autorisés.")


FILES = (
    ("long", "1. Historique de streaming étendu",
     "« Extended streaming history » sur Spotify, reçu sous 30 jours au plus. Le zip contient des fichiers "
     "Streaming_History_Audio_... Il sert à presque tout : goûts, évolution, podcasts, concerts."),
    ("court", "2. Données du compte",
     "« Account data » sur Spotify, reçu en quelques jours. Le zip contient YourLibrary.json et "
     "Playlist1.json. Il ajoute tes likes, tes playlists et tes écoutes les plus récentes."),
)


def _received(raw):
    raw = raw or {}
    return {"long": raw.get("mode") == "extended",
            "court": bool((raw.get("lib") or {}).get("tracks") or raw.get("playlists"))}


def render_upload():
    st.markdown("**Importer mes fichiers Spotify**")
    st.caption("Il y en a deux, à demander sur "
               "[spotify.com/account/privacy](https://www.spotify.com/account/privacy/). Tu peux en déposer "
               "un seul et ajouter l'autre plus tard, rien n'est perdu.")
    done = _received(st.session_state.get("raw"))
    turn = st.session_state.get("_upload_turn", 0)
    files = []
    for kind, title, detail in FILES:
        st.markdown("**%s** : %s" % (title, "déjà importé" if done[kind] else "à importer"))
        st.caption(detail)
        files.append(st.file_uploader(title, type="zip", key="up_%s_%d" % (kind, turn),
                                      label_visibility="collapsed"))
    files = [f for f in files if f]
    if files and st.button("Analyser", type="primary", use_container_width=True):
        with st.spinner("Lecture de ton historique..."):
            try:
                parsed = parsing.parse_zips(files)
            except (zipfile.BadZipFile, ValueError, KeyError):
                st.error("Fichier illisible. Dépose le zip tel que Spotify te l'a envoyé.")
                return
            old = st.session_state.get('raw')
            if parsed is None:
                st.error("Aucune écoute trouvée dans ces fichiers.")
                return
            if old:
                parsed = parsing.merge_exports(old, parsed)
            p = prefs.profile()
            if p:
                storage.save_history(p['id'], parsed)
                parsed = storage.load_history(p['id'])
            st.session_state['raw'] = parsed
            st.session_state.pop('_view_key', None)
            st.session_state['_upload_turn'] = turn + 1   # vide les fichiers déposés
        st.rerun()


def render_not_me(raw):
    """Filtre "Pas moi"."""
    hours = raw['dfm'].groupby('artistName')['ms'].sum().sort_values(ascending=False)
    current = prefs.get('not_me') or []
    options = list(dict.fromkeys(current + hours.index[:3000].tolist()))
    with st.form("not_me"):
        chosen = st.multiselect("Artistes à ignorer", options, default=current,
                                placeholder="Tape un nom", label_visibility="collapsed")
        st.caption("Écoutés par quelqu'un d'autre sur ton compte. Retirés partout : écoutes, likes, playlists.")
        if st.form_submit_button("Enregistrer", use_container_width=True):
            prefs.put('not_me', chosen)
            st.rerun()


def render_account():
    p = prefs.profile()
    if not p:
        return
    st.markdown("Profil : **%s**" % p['name'].replace("*", ""))
    if not storage.persistent():
        st.warning("Aucun volume de stockage n'est configuré : les profils seront perdus au prochain déploiement.")
    if storage.is_owner(p['id']):
        with st.expander("Inviter un proche"):
            st.caption("Envoie ce lien : il permet de créer un profil.")
            st.code("https://%s/?invite=%s" % (
                os.environ.get("RAILWAY_PUBLIC_DOMAIN", "<adresse de l'app>"), storage.invite_code()),
                language=None, wrap_lines=True)
    if st.button("Se déconnecter", use_container_width=True):
        st.session_state.clear()
        st.rerun()
    with st.expander("Supprimer mes données"):
        sure = st.checkbox("Je veux supprimer mon profil et tout son contenu")
        if st.button("Supprimer définitivement", disabled=not sure, use_container_width=True):
            storage.delete_profile(p['id'])
            st.session_state.clear()
            st.rerun()
