"""
concert_radar/page.py : page "Concerts" (À découvrir > Concerts).

Le choix fait dans la colonne "Suivi" est enregistré tout de suite.
"""

import datetime

import pandas as pd
import streamlit as st

import prefs
from concert_radar import digest, export, pipeline, tracking
from concert_radar.sources import songkick_ical, ticketmaster

UNSORTED = "À trier"

LABELS = {"date": "Date", "artist": "Artiste", "venue": "Salle", "city": "Ville", "price": "Prix",
          "status": "Billetterie", "note": "Note", "my_hours": "Mes heures", "sources": "Sources",
          "close_to": "Proche de", "reason": "Pourquoi vérifier"}


def _tracking():
    return prefs.get("cr_tracking") or {}


def _save_tracking(value):
    prefs.put("cr_tracking", value)
    # Nouvelle clé d'éditeur : sinon Streamlit réappliquerait les anciennes
    # modifications à des lignes qui ont bougé.
    st.session_state["cr_version"] = st.session_state.get("cr_version", 0) + 1


def _table(events, name, extra=()):
    """Tableau avec statut modifiable."""
    followed = _tracking()
    rows = [dict(e, follow=e.get("follow") or tracking.status_of(followed, e)) for e in events]
    rows = [r for r in rows if name.startswith("suivi") or r["follow"] != tracking.NO]
    if not rows:
        st.info("Aucun concert dans cette liste.")
        return
    df = pd.DataFrame(rows)
    for column in ("note", "sources", "my_hours"):
        if column in df and not df[column].astype(bool).any():
            df = df.drop(columns=column)
    df["follow"] = [r["follow"] or UNSORTED for r in rows]
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.date
    order = [c for c in ["follow", "date", "artist", "venue", "city", *extra, "price", "status", "note",
                         "ticket_url", "my_hours", "sources"] if c in df]
    config = {c: LABELS[c] for c in order if c in LABELS}
    config["date"] = st.column_config.DateColumn("Date", format="DD/MM/YYYY")
    config["ticket_url"] = st.column_config.LinkColumn("Billets", display_text="Voir")
    config["follow"] = st.column_config.SelectboxColumn("Suivi", options=[UNSORTED] + tracking.STATUSES,
                                                       required=True)
    edited = st.data_editor(
        df[order], column_config=config, hide_index=True, use_container_width=True,
        disabled=[c for c in order if c != "follow"],
        key="cr_%s_%d" % (name, st.session_state.get("cr_version", 0)))
    changed = False
    for before, after in zip(rows, edited["follow"].tolist()):
        after = after if after in tracking.STATUSES else None
        if after != before["follow"]:
            followed, changed = tracking.set_status(followed, before, after), True
    if changed:
        _save_tracking(followed)
        st.rerun()


def _render_tracking():
    today = datetime.date.today().isoformat()
    rows = tracking.items(_tracking())
    if not rows:
        st.info("Choisis un statut dans la colonne « Suivi » d'un concert : il s'affichera ici, "
                "même s'il disparaît ensuite des résultats.")
        return
    upcoming = [r for r in rows if r["follow"] in tracking.ACTIVE and r["date"] >= today]
    past = [r for r in rows if r["follow"] in tracking.ACTIVE and r["date"] < today]
    seen = [r for r in rows if r["follow"] == tracking.SEEN]
    hidden = [r for r in rows if r["follow"] == tracking.NO]
    st.markdown("**À venir**")
    _table(upcoming, "suivi")
    if upcoming:
        st.download_button("Ajouter à mon agenda (.ics)", data=export.build_ics(upcoming),
                           file_name="mes_concerts.ics", mime="text/calendar")
    if past:
        st.markdown("**Passés : y es-tu allé ?**")
        _table(past, "suivi_passes")
    if seen:
        st.markdown("**Vus**")
        _table(seen, "suivi_vus")
    if hidden:
        with st.expander("Masqués (%d)" % len(hidden)):
            _table(hidden, "suivi_masques")


def _render_settings(dfm):
    st.markdown("**Artistes à ne jamais proposer en concert**")
    st.caption("Ils restent dans le reste de l'app. Pour un artiste écouté par quelqu'un d'autre sur ton "
               "compte, utilise plutôt « Pas moi » dans le menu de gauche.")
    excluded = prefs.get("cr_excluded") or []
    known = dfm.groupby("artistName")["ms"].sum().sort_values(ascending=False).index[:3000].tolist()
    result = st.session_state.get("cr_result")
    close = result["close_to_taste"]["artist"].tolist() if result else []
    with st.form("cr_exclusions"):
        chosen = st.multiselect("Artistes exclus", list(dict.fromkeys(excluded + close + known)),
                                default=excluded, placeholder="Tape un nom", label_visibility="collapsed")
        if st.form_submit_button("Enregistrer les exclusions"):
            prefs.put("cr_excluded", chosen)
            st.session_state.pop("cr_result", None)
            st.rerun()

    st.markdown("**Mon calendrier Songkick**")
    st.caption("Ton pseudo Songkick, ou l'adresse du calendrier proposée par Songkick pour l'export iCal. "
               "L'app y lit les dates des artistes que tu suis et les concerts où tu vas.")
    with st.form("cr_songkick_form"):
        feed = st.text_input("Songkick", value=prefs.get("cr_songkick") or "", max_chars=300,
                             label_visibility="collapsed", placeholder="pseudo ou adresse du calendrier")
        if st.form_submit_button("Enregistrer Songkick"):
            try:
                if feed.strip():
                    songkick_ical.feed_urls(feed)
            except ValueError:
                st.error("Je ne reconnais pas un pseudo ou une adresse Songkick.")
            else:
                prefs.put("cr_songkick", feed.strip())
                st.session_state.pop("cr_result", None)
                st.rerun()

    st.markdown("**Mail du jeudi**")
    profile = prefs.profile()
    if not profile:
        st.caption("Disponible une fois connecté à un profil.")
        return
    if not digest.is_available():
        st.caption("Pas encore actif : la personne qui héberge l'app doit ajouter RESEND_API_KEY.")
    current = prefs.get("cr_digest") or {}
    with st.form("cr_digest_form"):
        enabled = st.checkbox("Recevoir chaque jeudi les nouveaux concerts et ceux que je suis",
                              value=bool(current.get("enabled")))
        email = st.text_input("Adresse mail", value=current.get("email", ""), max_chars=254)
        if st.form_submit_button("Enregistrer le mail"):
            if enabled and not digest.valid_email(email.strip()):
                st.error("Cette adresse mail n'est pas valide.")
            else:
                since = current.get("since") if current.get("enabled") and enabled else None
                prefs.put("cr_digest", {"enabled": enabled, "email": email.strip(),
                                        "since": since or digest.now_local().timestamp()})
                st.success("Enregistré.")
    current = prefs.get("cr_digest") or {}
    if current.get("enabled") and digest.is_available():
        result = st.session_state.get("cr_result")
        if st.button("M'envoyer un essai", disabled=result is None,
                     help="Utilise les résultats de ta dernière recherche."):
            today = datetime.date.today().isoformat()
            mail = digest.build(profile["name"], *digest.pick(result, _tracking(), {}, today))
            if not mail:
                st.info("Rien à envoyer : aucun concert trouvé ni suivi.")
            else:
                try:
                    digest.send(current["email"], *mail)
                    st.success("Essai envoyé.")
                except RuntimeError as e:
                    st.error(str(e))


def render(dfm=None):
    st.title("Concerts")
    st.markdown("Les concerts à venir en Île-de-France, choisis selon ce que tu écoutes vraiment.")
    if dfm is None or dfm.empty:
        st.warning("Importe ton historique Spotify pour chercher des concerts.")
        return
    if not prefs.profile():
        st.caption("Sans profil, ton suivi et tes réglages sont perdus en quittant la page.")

    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    months = c1.slider("Mois à venir", 1, 6, 4, key="cr_months")
    if not ticketmaster.is_enabled():
        st.warning("Ticketmaster, la source principale, n'est pas branché : il manque TICKETMASTER_API_KEY.")
    if c2.button("Chercher", type="primary", use_container_width=True):
        with st.spinner("Recherche en cours. La première prend plusieurs minutes, les suivantes sont rapides."):
            result = pipeline.run_pipeline(
                dfm, months_ahead=months, excluded=prefs.get("cr_excluded") or [],
                songkick_feed=prefs.get("cr_songkick") or "")
        st.session_state["cr_result"] = result
        _save_tracking(tracking.sync(_tracking(), result))

    result = st.session_state.get("cr_result")
    if result:
        kpis = result["kpis"]
        st.caption("%d concerts examinés. Sources : %s." % (
            kpis["events_collected"], ", ".join(kpis["sources_used"]) or "aucune"))
        if kpis["sources_failed"]:
            with st.expander("Sources en difficulté (%d)" % len(kpis["sources_failed"])):
                for f in kpis["sources_failed"]:
                    st.text("%s : %s" % (f["source"], " ; ".join(str(e) for e in f["errors"])))

    mine, close, verify, followed, settings = st.tabs(
        ["Mes artistes", "Proche de mes goûts", "À vérifier", "Mon suivi", "Réglages"])
    for tab, name, caption, extra in (
            (mine, "my_artists", "Du plus écouté au moins écouté.", ()),
            (close, "close_to_taste", "Artistes proches de tes 30 préférés, d'après Last.fm.", ("close_to",)),
            (verify, "to_verify", "Un doute sur l'artiste, l'affiche ou la salle.", ("reason",))):
        with tab:
            if not result:
                st.info("Lance une recherche pour remplir cette liste.")
                continue
            st.caption(caption)
            _table(result[name].to_dict("records"), name, extra)
    with followed:
        _render_tracking()
    with settings:
        _render_settings(dfm)

    if result:
        st.download_button(
            "Télécharger les trois listes (.xlsx)",
            data=export.build_xlsx(result["my_artists"], result["close_to_taste"], result["to_verify"]),
            file_name="concerts.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
