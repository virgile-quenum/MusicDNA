"""account.py : connexion, création de profil, import et suppression des données."""

import os
import zipfile

import streamlit as st

import parsing
import prefs
import storage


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


def render_upload():
    st.markdown("**Importer mes données Spotify**")
    st.caption("Demande-les sur spotify.com/account/privacy : « Données du compte » (rapide) et "
               "« Historique de streaming étendu » (jusqu'à 30 jours). Dépose ici un zip ou les deux.")
    files = st.file_uploader("Fichiers zip", type="zip", accept_multiple_files=True,
                             key="uploads", label_visibility="collapsed")
    if files and st.button("Analyser", type="primary", use_container_width=True):
        with st.spinner("Lecture de ton historique..."):
            try:
                parsed = parsing.parse_zips([f.getvalue() for f in files])
            except (zipfile.BadZipFile, ValueError, KeyError):
                st.error("Fichier illisible. Dépose le zip tel que Spotify te l'a envoyé.")
                return
            if parsed is None:
                st.error("Aucune écoute trouvée dans ces fichiers.")
                return
            old = st.session_state.get('raw')
            if old:
                parsed = parsing.merge_exports(old, parsed)
            p = prefs.profile()
            if p:
                storage.save_history(p['id'], parsed)
            st.session_state['raw'] = parsed
            st.session_state.pop('_view_key', None)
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
