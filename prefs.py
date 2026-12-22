"""
prefs.py : réglages de la personne connectée (exclusions, réponses, livres).
Avec un profil ils sont enregistrés ; sans profil ils durent le temps de la visite.
"""

import streamlit as st

import storage


def profile():
    return st.session_state.get("profile")


def get(key, default=None):
    cache = st.session_state.setdefault("_prefs", {})
    if key not in cache:
        p = profile()
        cache[key] = storage.get_setting(p["id"], key, default) if p else default
    return cache[key]


def put(key, value):
    st.session_state.setdefault("_prefs", {})[key] = value
    p = profile()
    if p:
        storage.set_setting(p["id"], key, value)
