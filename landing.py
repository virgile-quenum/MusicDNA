"""landing.py : accueil tant qu'aucune donnée n'est importée."""

import streamlit as st

import account


def render():
    st.title("Ce que tu écoutes raconte quelque chose")
    st.markdown(
        "Connecte ton compte pour un aperçu immédiat, ou importe tes fichiers Spotify pour voir tes goûts, "
        "leur évolution, tes podcasts, et trouver des artistes et des concerts.\n\n"
        "Pas envie d'importer ? La page **À découvrir > Livres** marche avec tes 5 livres préférés.")
    with st.expander("Que deviennent mes données ?"):
        st.markdown(account.PRIVACY)
