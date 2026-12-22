"""
book_match/page.py : de 3 à 10 livres préférés, confirmés un par un, puis trois
conseils : un choix sûr, un pas de côté, un pari.
"""

from html import escape

import streamlit as st

import prefs
from book_match import google_books, profile as profile_mod, recommend

SKIP = "Aucun de ceux-là"


def _card(content, color="#7C3AED"):
    st.markdown("<div style='background:#0f0f0f;border:1px solid #1e1e1e;border-left:3px solid " + color +
                ";border-radius:8px;padding:14px;margin-bottom:10px;color:#ddd;overflow:auto;'>" + content + "</div>",
                unsafe_allow_html=True)


def _lines(text):
    return [t.strip()[:200] for t in (text or "").split("\n") if t.strip()][:40]


def _label(b):
    return "%s, %s (%s)" % (b["title"], ", ".join(b["authors"]) or "auteur inconnu",
                            (b.get("published_date") or "")[:4] or "date inconnue")


def _https(url):
    url = (url or "").replace("http://", "https://", 1)
    return escape(url, quote=True) if url.startswith("https://") else ""


def render():
    st.title("Livres")
    st.caption("Donne tes livres préférés. L'app cherche ce qui les relie, puis t'en propose trois.")
    saved = prefs.get("books") or {}

    with st.form("books"):
        entries = (saved.get("entries") or []) + [{"title": "", "author": ""}] * 10
        n = max(5, len(saved.get("entries") or []))
        rows = []
        for i in range(min(n + 1, 10)):
            c1, c2 = st.columns([2, 1])
            rows.append({
                "title": c1.text_input("Livre %d" % (i + 1), value=entries[i]["title"], key="bk_t%d" % i, max_chars=200),
                "author": c2.text_input("Auteur (facultatif)", value=entries[i]["author"], key="bk_a%d" % i, max_chars=120),
            })
        read = st.text_area("Déjà lus, à ne pas me proposer (un par ligne)", value=saved.get("read", ""), max_chars=4000)
        disliked = st.text_area("Abandonnés ou pas aimés (un par ligne)", value=saved.get("disliked", ""), max_chars=2000)
        if st.form_submit_button("Chercher ces livres", type="primary"):
            kept = [{k: v.strip() for k, v in r.items()} for r in rows if r["title"].strip()]
            saved = {"entries": kept, "read": read, "disliked": disliked}
            prefs.put("books", saved)
            st.session_state.pop("bk_result", None)

    entries = saved.get("entries") or []
    if not entries:
        return

    st.markdown("### Est-ce bien ces livres ?")
    confirmed = []
    for i, e in enumerate(entries):
        results, _ = google_books.search_with_fallback(e["title"], e["author"])
        if not results:
            st.warning("« %s » introuvable. Vérifie l'orthographe ou ajoute l'auteur." % e["title"])
            continue
        choice = st.selectbox(e["title"], range(len(results) + 1), key="bk_c_%s_%s" % (e["title"], e["author"]),
                              format_func=lambda j, r=results: _label(r[j]) if j < len(r) else SKIP)
        if choice < len(results):
            confirmed.append(results[choice])

    if len(confirmed) < 3:
        st.info("Il me faut au moins 3 livres confirmés.")
        return
    if st.button("Propose-moi 3 livres", type="primary"):
        with st.spinner("Je cherche le fil qui relie tes livres..."):
            st.session_state["bk_result"] = recommend.get_recommendations(
                confirmed, profile_mod.build_profile(confirmed), _lines(saved.get("read")), _lines(saved.get("disliked")))

    r = st.session_state.get("bk_result")
    if not r:
        return
    if not r["ok"]:
        st.error("La clé Anthropic manque sur le serveur (ANTHROPIC_API_KEY)." if r["error"] == "missing_api_key"
                 else "Pas de réponse exploitable. Réessaie dans un instant. (%s)" % r["error"][:120])
        return
    st.markdown("### Ce qui relie tes livres")
    _card(escape(str(r["thread"])), "#A78BFA")
    for rec in r["recommendations"]:
        img, link = _https(rec["thumbnail"]), _https(rec["info_link"])
        _card(("<img src='%s' alt='' style='height:100px;float:left;margin-right:12px;border-radius:4px;'>" % img if img else "") +
              "<span style='color:#A78BFA;font-size:.8em;font-weight:700;'>" + recommend.KINDS[rec["kind"]] + "</span><br>"
              "<b>" + escape(rec["title"]) + "</b><br><span style='color:#999;'>" + escape(rec["author"]) + "</span><br>"
              + escape(str(rec["reason"])) +
              ("<br><a href='%s' target='_blank' rel='noopener' style='color:#A78BFA;font-size:.85em;'>Voir la fiche</a>" % link if link else ""))
    if not r["recommendations"]:
        st.info("Aucune proposition n'a pu être vérifiée dans Google Books. Relance la recherche.")
    elif r["dropped"]:
        st.caption("%d proposition(s) écartée(s) : introuvables dans Google Books." % r["dropped"])
