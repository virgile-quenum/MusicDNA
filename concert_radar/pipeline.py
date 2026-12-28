"""
concert_radar/pipeline.py — wires profile.py + similar.py + sources/* +
matching.py together into the three MVP tabs Streamlit renders.

This is the one entry point page.py calls; everything else in this package
is a building block it composes.
"""

import datetime

import pandas as pd

import lastfm
from concert_radar import profile as profile_mod
from concert_radar import similar as similar_mod
from concert_radar import matching
from concert_radar import region as region_mod
from concert_radar.sources import bandsintown, songkick, songkick_ical, ticketmaster


COLUMNS = ["date", "artist", "venue", "city", "price", "status", "note",
           "ticket_url", "my_hours", "sources"]

REASONS = {
    "tribute_detected": "hommage ou reprise",
    "venue_is_company": "salle non précisée",
    "homonym_risk": "homonyme possible",
    "single_source_inconsistent_lineup": "affiche incohérente",
    "low_listening_hours": "peu écouté",
    "not_headliner": "pas en tête d'affiche",
}


def _names(text, my_norm, similar_lookup, aliases):
    """Artistes d'une affiche en texte libre. Si le texte entier est un artiste
    connu, on ne le découpe pas ("Earth, Wind & Fire")."""
    whole = matching.resolve_alias(text, aliases)
    if whole in my_norm or whole in similar_lookup:
        return [text]
    return matching.split_lineup(text) or [text]


def _expand(event, names, full_title):
    """Une ligne par artiste de l'affiche."""
    return [dict(event, headliner=name, is_headliner=(i == 0), performers_all=names,
                 lineup_raw_full=full_title, followed=bool(event.get("followed")) and i == 0)
            for i, name in enumerate(names)]


def _genre_fits(performer_name, other_names):
    """Best-effort genre check for the homonym-risk rule: do this performer's
    Last.fm tags overlap with the rest of the line-up's? Permissive by
    design — if we don't have tags for either side, we don't block a match
    on it; this only helps catch a clean genre MISMATCH like the Noname/
    electro-night trap, not a definitive genre judgement."""
    if not lastfm.is_available():
        return True
    try:
        perf_tags = set(lastfm.get_artist_info(performer_name).get("tags", []))
    except Exception:
        return True
    if not perf_tags or not other_names:
        return True
    for other in other_names:
        try:
            other_tags = set(lastfm.get_artist_info(other).get("tags", []))
        except Exception:
            continue
        if other_tags and perf_tags & other_tags:
            return True
    # Have tags on both sides, zero overlap anywhere → likely mismatch
    any_other_has_tags = False
    for other in other_names:
        try:
            if lastfm.get_artist_info(other).get("tags"):
                any_other_has_tags = True
                break
        except Exception:
            continue
    return not any_other_has_tags


def run_pipeline(dfm, region_name="Île-de-France", months_ahead=4,
                  top_rank_limit=profile_mod.DEFAULT_TOP_RANK_LIMIT,
                  min_hours=profile_mod.DEFAULT_MIN_HOURS,
                  top_similar_count=100, use_songkick=None, excluded=(), songkick_feed=""):
    """
    excluded : artistes à ne jamais proposer en concert (ils restent dans le
    reste de l'app, contrairement au filtre "Pas moi").
    songkick_feed : adresse du calendrier Songkick personnel, facultative.

    Returns a dict:
      {
        "my_artists": DataFrame,      # tab 1
        "close_to_taste": DataFrame,  # tab 2
        "to_verify": DataFrame,       # tab 3
        "attendance": list,           # concerts marqués sur Songkick
        "kpis": {events_collected, sources_used, sources_failed,
                 sources_off, matches_per_tab},
        "artist_profile": DataFrame,  # full affinity table, for debugging/export
      }
    """
    today = datetime.date.today()
    date_from = today.isoformat()
    date_to = (today + datetime.timedelta(days=30 * months_ahead)).isoformat()

    # ── Phase 1: listener profile ────────────────────────────────────────
    artist_profile = profile_mod.build_artist_profile(
        dfm, top_rank_limit=top_rank_limit, min_hours=min_hours
    )
    aliases = matching.load_aliases()
    drop = {matching.resolve_alias(n, aliases) for n in excluded} - {""}
    keep = ~artist_profile["artist"].map(lambda a: matching.resolve_alias(a, aliases) in drop).astype(bool)
    my_artists_profile = artist_profile[
        artist_profile["eligible"].astype(bool) & keep].reset_index(drop=True)

    # ── Phase 2: similar artists ──────────────────────────────────────────
    similar_df = similar_mod.build_similar_artists(
        my_artists_profile, all_artists_df=artist_profile)
    similar_df = similar_df[~similar_df["similar_artist"].map(
        lambda a: matching.resolve_alias(a, aliases) in drop).astype(bool)].head(top_similar_count)
    similar_names = similar_df["similar_artist"].tolist()

    # ── Phase 3: event collection ──────────────────────────────────────────
    region_communes = region_mod.load_region_communes()
    query_artists = my_artists_profile["artist"].tolist() + similar_names

    sk_enabled = songkick.is_enabled() if use_songkick is None else use_songkick
    collected = {
        "Ticketmaster": ticketmaster.collect_events(date_from, date_to, region_communes),
        "Songkick (mon calendrier)": songkick_ical.collect_events(songkick_feed, date_from, date_to),
        "Bandsintown": (bandsintown.collect_events(query_artists, date_from, date_to, region_communes)
                        if bandsintown._app_id() else ([], {"enabled": False})),
        "Songkick (site)": (songkick.collect_events(date_from=date_from, date_to=date_to)
                            if sk_enabled else ([], {"enabled": False})),
    }
    sources_used, sources_failed, sources_off = [], [], []
    for name, (events, stats) in collected.items():
        if stats.get("enabled") is False:
            sources_off.append(name)
            continue
        if stats.get("errors"):
            sources_failed.append({"source": name, "errors": stats["errors"][:5]})
        if events or not stats.get("errors"):
            sources_used.append(name)

    # ── Matching ─────────────────────────────────────────────────────────
    my_hours = dict(zip(
        my_artists_profile["artist"].apply(matching.normalise_name),
        my_artists_profile["total_hours"],
    ))
    my_norm = set(my_hours.keys())
    similar_lookup = {
        matching.normalise_name(row["similar_artist"]): row
        for _, row in similar_df.iterrows()
    }

    raw_events = list(collected["Bandsintown"][0])   # une ligne = un artiste
    for ev in collected["Ticketmaster"][0]:
        raw_events += _expand(ev, ev["performers"] or _names(ev["title"], my_norm, similar_lookup, aliases),
                              ev["title"])
    for ev in collected["Songkick (site)"][0]:
        raw_events += _expand(ev, _names(ev.get("lineup_raw", ""), my_norm, similar_lookup, aliases),
                              ev.get("lineup_raw", ""))
    for ev in collected["Songkick (mon calendrier)"][0]:
        names = _names(ev["lineup_raw"], my_norm, similar_lookup, aliases)
        if ev.get("attendance"):
            names = names[:1]   # un concert où l'on va = une seule fiche de suivi
        raw_events += _expand(ev, names, ev["title"])

    my_rows, similar_rows, review_rows, attendance = [], [], [], []

    for ev in raw_events:
        performer_raw = ev.get("headliner", "")
        norm = matching.resolve_alias(performer_raw, aliases)
        if not norm or (norm in drop and not ev.get("attendance")):
            continue
        user_hours = my_hours.get(norm, 0.0)
        row = {
            "date": ev.get("date"),
            "headliner": performer_raw,
            "artist": performer_raw,
            "venue": ev.get("venue"),
            "city": ev.get("city"),
            "price": ev.get("price"),
            "status": None if ev.get("status") in ("unknown", "n.c.") else ev.get("status"),
            "ticket_url": ev.get("ticket_url") or ev.get("url", ""),
            "my_hours": round(user_hours, 1),
            "source": ev.get("source", ""),
        }
        if ev.get("attendance"):
            attendance.append(dict(row, attendance=ev["attendance"]))
            continue

        is_my_artist = norm in my_norm
        # Suivre un artiste sur Songkick vaut accord explicite : pas de contrôle.
        if ev.get("followed"):
            my_rows.append(row)
            continue
        if not is_my_artist and norm not in similar_lookup:
            continue

        # Le contrôle de genre coûte des appels Last.fm : seulement pour les
        # noms ambigus, les seuls sur lesquels il peut changer le résultat.
        genre_fits = True
        if matching.is_homonym_risk(performer_raw, False):
            others = [p for p in ev.get("performers_all", []) if matching.normalise_name(p) != norm]
            genre_fits = _genre_fits(performer_raw, others)

        confidence, reasons = matching.classify_match(
            performer_raw=performer_raw,
            event_title=ev.get("lineup_raw_full", performer_raw),
            venue_name=ev.get("venue", ""),
            genre_fits=genre_fits,
            # Un artiste "proche" n'est par définition pas écouté : le seuil
            # d'heures ne concerne que les artistes de la personne.
            user_hours=user_hours if is_my_artist else 1.0,
            is_headliner=ev.get("is_headliner", True),
        )
        if confidence == "review":
            row["reason"] = ", ".join(REASONS.get(r, r) for r in reasons)
            review_rows.append(row)
        elif is_my_artist:
            my_rows.append(row)
        else:
            row["close_to"] = similar_lookup[norm]["parent_artist"]
            similar_rows.append(row)

    def _finish(rows, extra_cols=(), taken=()):
        """Fusionne les sources, regroupe les résidences, met en tableau."""
        rows = [r for r in matching.dedupe_events(rows) if matching._event_key(r) not in taken]
        keys = {matching._event_key(r) for r in rows}
        rows = matching.group_residencies(rows)
        for r in rows:
            r["sources"] = ", ".join(r["sources"])
            r["price"] = r["price"] or "n.c."
            r["status"] = r["status"] or "n.c."
            dates = r.get("residency_dates")
            r["note"] = "%d dates jusqu'au %s" % (len(dates), dates[-1]) if dates else ""
        return pd.DataFrame(rows, columns=COLUMNS + list(extra_cols)), keys

    my_df, my_keys = _finish(my_rows)
    similar_df_, similar_keys = _finish(similar_rows, ["close_to"])
    review_df, _ = _finish(review_rows, ["reason"], taken=my_keys | similar_keys)

    # sort my_artists by affinity (spec: not by date)
    if not my_df.empty:
        affinity_by_artist = dict(zip(
            my_artists_profile["artist"].apply(matching.normalise_name),
            my_artists_profile["affinity_score"],
        ))
        my_df["_affinity"] = my_df["artist"].apply(
            lambda a: affinity_by_artist.get(matching.normalise_name(a), 0)
        )
        my_df = my_df.sort_values("_affinity", ascending=False).drop(columns="_affinity")

    kpis = {
        "events_collected": sum(len(events) for events, _ in collected.values()),
        "sources_used": sources_used,
        "sources_failed": sources_failed,
        "sources_off": sources_off,
        "matches_per_tab": {
            "my_artists": len(my_df), "close_to_taste": len(similar_df_), "to_verify": len(review_df),
        },
    }

    return {
        "my_artists": my_df,
        "close_to_taste": similar_df_,
        "to_verify": review_df,
        "attendance": attendance,
        "kpis": kpis,
        "artist_profile": artist_profile,
    }
