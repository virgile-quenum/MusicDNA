"""
book_match/page.py — Streamlit page "Book Match".

Flow: enter 5-10 favourite books (title + optional author) -> confirm the
correct edition from Google Books candidates for each -> get LLM-reasoned
recommendations grounded in the confirmed metadata.
"""

import streamlit as st

from book_match import google_books, profile as profile_mod, recommend

VIOLET       = "#7C3AED"
VIOLET_LIGHT = "#A78BFA"
AMBER        = "#f59e0b"


def _card(content, border=VIOLET):
    st.markdown(
        "<div style='background:#0f0f0f;border:1px solid #1e1e1e;"
        "border-left:3px solid " + border + ";border-radius:8px;"
        "padding:14px;margin-bottom:10px;'>" + content + "</div>",
        unsafe_allow_html=True,
    )


def _init_state():
    if "bm_entries" not in st.session_state:
        st.session_state.bm_entries = [{"title": "", "author": ""} for _ in range(5)]
    if "bm_confirmed" not in st.session_state:
        st.session_state.bm_confirmed = {}   # entry index -> confirmed book dict
    if "bm_result" not in st.session_state:
        st.session_state.bm_result = None


def render(dfm=None):
    st.title("Book Match")
    st.markdown("*Your top 5-10 books, matched to what actually connects them — "
               "then real recommendations that follow that thread.*")

    _init_state()

    st.markdown("### Step 1 — Your favourites")
    st.caption("Title is enough; add the author if the title alone is ambiguous.")

    col_add, col_remove = st.columns([1, 1])
    with col_add:
        if st.button("+ Add a book", use_container_width=True) and len(st.session_state.bm_entries) < 10:
            st.session_state.bm_entries.append({"title": "", "author": ""})
            st.rerun()
    with col_remove:
        if st.button("- Remove last", use_container_width=True) and len(st.session_state.bm_entries) > 1:
            st.session_state.bm_entries.pop()
            st.session_state.bm_confirmed.pop(len(st.session_state.bm_entries), None)
            st.rerun()

    for i, entry in enumerate(st.session_state.bm_entries):
        c1, c2 = st.columns([2, 1])
        with c1:
            entry["title"] = st.text_input("Title %d" % (i + 1), value=entry["title"], key="bm_title_%d" % i)
        with c2:
            entry["author"] = st.text_input("Author (optional)", value=entry["author"], key="bm_author_%d" % i)

    st.markdown("---")
    st.markdown("### Step 2 — Confirm each match")

    non_empty = [(i, e) for i, e in enumerate(st.session_state.bm_entries) if e["title"].strip()]
    if not non_empty:
        st.info("Enter at least a few titles above to start matching.")
        return

    for i, entry in non_empty:
        title, author = entry["title"].strip(), entry["author"].strip()
        cache_key = "bm_search_%d_%s_%s" % (i, title, author)
        if cache_key not in st.session_state:
            with st.spinner("Searching \"%s\"..." % title):
                results, query_used = google_books.search_with_fallback(title, author)
                st.session_state[cache_key] = results

        results = st.session_state[cache_key]
        if not results:
            st.warning("No match found for \"%s\" — check spelling or add the author." % title)
            continue

        options = ["%s — %s (%s)" % (r["title"], ", ".join(r["authors"]) or "?", r.get("published_date", "")[:4])
                   for r in results]
        options.append("None of these / skip this book")

        choice = st.radio("Match for \"%s\"" % title, options, key="bm_choice_%d" % i, index=0)
        if choice != options[-1]:
            chosen_idx = options.index(choice)
            st.session_state.bm_confirmed[i] = results[chosen_idx]
        else:
            st.session_state.bm_confirmed.pop(i, None)

    confirmed_books = list(st.session_state.bm_confirmed.values())

    st.markdown("---")
    st.markdown("### Step 3 — Get recommendations")
    st.caption("%d of %d entered book(s) confirmed." % (len(confirmed_books), len(non_empty)))

    if len(confirmed_books) < 3:
        st.info("Confirm at least 3 books to get meaningful recommendations.")
        return

    if st.button("Find my thread & recommend", type="primary"):
        with st.spinner("Reading your taste..."):
            built_profile = profile_mod.build_profile(confirmed_books)
            st.session_state.bm_result = recommend.get_recommendations(confirmed_books, built_profile)

    result = st.session_state.bm_result
    if not result:
        return

    if not result["ok"]:
        if result["error"] == "missing_api_key":
            st.error("ANTHROPIC_API_KEY is not set — recommendations need it (same key as Who You Are).")
        else:
            st.error("Could not get recommendations: %s" % result["error"])
        return

    st.markdown(
        "<div style='color:#A78BFA;font-size:.95em;font-weight:700;margin:10px 0;'>"
        + "The thread</div>",
        unsafe_allow_html=True,
    )
    _card(result["thread"], border=VIOLET_LIGHT)

    if result["dropped"]:
        st.caption("%d recommendation(s) could not be verified against Google Books and were dropped." % result["dropped"])

    st.markdown("### Recommended for you")
    cols = st.columns(2)
    for i, rec in enumerate(result["recommendations"]):
        with cols[i % 2]:
            img = ("<img src='" + rec["thumbnail"] + "' style='height:90px;float:left;margin-right:10px;border-radius:4px;'/>") if rec.get("thumbnail") else ""
            link = ("<a href='" + rec["info_link"] + "' target='_blank' style='color:" + VIOLET_LIGHT + ";font-size:.75em;'>More info ↗</a>") if rec.get("info_link") else ""
            _card(
                img +
                "<div style='font-weight:800;color:#fff;font-size:.92em;'>" + rec["title"] + "</div>"
                "<div style='color:#888;font-size:.78em;margin:2px 0 6px;'>" + rec["author"] + "</div>"
                "<div style='color:#ccc;font-size:.82em;line-height:1.5;clear:both;'>" + rec["reason"] + "</div>"
                "<div style='margin-top:6px;'>" + link + "</div>",
                border=AMBER,
            )
