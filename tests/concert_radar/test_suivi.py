"""Sources Ticketmaster et Songkick, moteur, suivi et mail. Tout est hors ligne."""

import datetime
import os
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import storage
from concert_radar import digest, matching, pipeline, similar, tracking
from concert_radar import profile as profile_mod
from concert_radar.sources import bandsintown, songkick_ical, ticketmaster

PARIS = ZoneInfo("Europe/Paris")
APP = os.path.join(os.path.dirname(__file__), "..", "..", "app.py")
TODAY = datetime.date.today()


def day(n):
    return (TODAY + datetime.timedelta(days=n)).isoformat()


class Resp:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code, self._p, self.content = status, payload, text.encode()

    def json(self):
        return self._p


def tm_event(date, names, venue="Olympia", postcode="75009", code="onsale", title=None):
    return {"name": title or names[0], "url": "https://www.ticketmaster.fr/x",
            "dates": {"start": {"localDate": date}, "status": {"code": code}},
            "priceRanges": [{"min": 35.0, "max": 60.0, "currency": "EUR"}],
            "_embedded": {"attractions": [{"name": n} for n in names],
                          "venues": [{"name": venue, "postalCode": postcode, "city": {"name": "Paris"}}]}}


def ics(*events):
    out = ["BEGIN:VCALENDAR"]
    for date, summary, description in events:
        out += ["BEGIN:VEVENT", "DTSTART;VALUE=DATE:" + date.replace("-", ""), "SUMMARY:" + summary,
                "LOCATION:New Morning\\, Paris\\, France", "DESCRIPTION:" + description, "END:VEVENT"]
    return "\r\n".join(out + ["END:VCALENDAR"])


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Un faux internet : Ticketmaster et Songkick répondent, le reste est absent."""
    from concert_radar import cache
    monkeypatch.setenv("MUSICDNA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cache, "_DB_PATH", str(tmp_path / "cache.sqlite"))
    for k in ("BANDSINTOWN_APP_ID", "CONCERT_RADAR_ENABLE_SONGKICK", "LASTFM_API_KEY", "INVITE_CODE",
              "RESEND_API_KEY", "RESEND_FROM"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TICKETMASTER_API_KEY", "cle-secrete")
    monkeypatch.setattr(ticketmaster, "throttle", lambda *a, **k: None)
    monkeypatch.setattr(profile_mod, "get_life_span", lambda name: None)
    monkeypatch.setattr(similar, "get_similar_cached",
                        lambda a: [{"name": "Voisin", "match": .9, "url": ""}] if a == "Erykah Badu" else [])
    w = {"tm": [], "attendance": ics(), "tracked_artist": ics(), "calls": []}

    def get(url, params=None, **kw):
        w["calls"].append((url, params))
        if "ticketmaster" in url:
            lo, hi = params["startDateTime"][:10], params["endDateTime"][:10]
            found = [e for e in w["tm"] if lo <= e["dates"]["start"]["localDate"] <= hi]
            return Resp(200, {"_embedded": {"events": found}, "page": {"totalPages": 1}})
        return Resp(200, text=w[url.split("filter=")[1].split("&")[0]])
    monkeypatch.setattr("requests.get", get)
    return w


def plays(*artists):
    ts = pd.Timestamp("2026-06-01")
    return pd.DataFrame([{"ts": ts, "artistName": a, "trackName": "t", "albumName": "", "ms": 2 * 3_600_000}
                         for a in artists])


# ── Moteur ────────────────────────────────────────────────────────────────────

def test_different_artists_same_night_same_venue_stay_separate(world):
    world["tm"] = [tm_event(day(10), ["Erykah Badu"]), tm_event(day(10), ["John Legend"])]
    r = pipeline.run_pipeline(plays("Erykah Badu", "John Legend"))
    assert set(r["my_artists"]["artist"]) == {"Erykah Badu", "John Legend"}


def test_four_artists_in_one_venue_are_not_a_residency(world):
    names = ["Alpha Un", "Beta Deux", "Gamma Trois", "Delta Quatre"]
    world["tm"] = [tm_event(day(5 + i), [n]) for i, n in enumerate(names)]
    r = pipeline.run_pipeline(plays(*names))
    assert set(r["my_artists"]["artist"]) == set(names)


def test_real_residency_is_grouped_with_a_note(world):
    world["tm"] = [tm_event(day(7 * i), ["Mario Canonge"]) for i in range(1, 6)]
    r = pipeline.run_pipeline(plays("Mario Canonge"))
    assert len(r["my_artists"]) == 1 and "5 dates" in r["my_artists"].iloc[0]["note"]


def test_similar_artists_reach_their_own_tab(world):
    world["tm"] = [tm_event(day(10), ["Voisin"])]
    r = pipeline.run_pipeline(plays("Erykah Badu"))
    assert r["close_to_taste"]["artist"].tolist() == ["Voisin"]
    assert r["close_to_taste"]["close_to"].tolist() == ["Erykah Badu"] and r["to_verify"].empty


def test_excluded_artist_never_shows_nor_seeds(world):
    world["tm"] = [tm_event(day(10), ["Erykah Badu"]), tm_event(day(11), ["Voisin"]),
                   tm_event(day(12), ["John Legend"])]
    r = pipeline.run_pipeline(plays("Erykah Badu", "John Legend"), excluded=["ERYKAH BADU"])
    assert r["my_artists"]["artist"].tolist() == ["John Legend"] and r["close_to_taste"].empty


def test_same_concert_from_two_sources_is_merged(world):
    world["tm"] = [tm_event(day(10), ["Erykah Badu"], venue="Le Zénith Paris")]
    world["tracked_artist"] = ics((day(10), "Erykah Badu at Zenith (10 Jan 27)", ""))
    r = pipeline.run_pipeline(plays("Erykah Badu"), songkick_feed="virgile")
    assert len(r["my_artists"]) == 1
    row = r["my_artists"].iloc[0]
    assert row["sources"] == "ticketmaster, songkick" and row["price"] == "35 à 60 €"


def test_band_name_with_separators_is_not_split(world):
    ev = tm_event(day(10), ["x"], title="Earth, Wind & Fire")
    ev["_embedded"]["attractions"] = []
    world["tm"] = [ev]
    r = pipeline.run_pipeline(plays("Earth, Wind & Fire"))
    assert r["my_artists"]["artist"].tolist() == ["Earth, Wind & Fire"]


# ── Ticketmaster ──────────────────────────────────────────────────────────────

def test_ticketmaster_filters_region_and_uses_cache(world):
    world["tm"] = [tm_event(day(3), ["A"]), tm_event(day(3), ["B"], postcode="60000")]
    events, stats = ticketmaster.collect_events(day(0), day(20), {"xx"})
    assert [e["performers"] for e in events] == [["A"]] and not stats["errors"]
    n = len(world["calls"])
    ticketmaster.collect_events(day(0), day(20), {"xx"})
    assert n == 3 and len(world["calls"]) == n


def test_ticketmaster_error_hides_key_stops_and_is_not_cached(world, monkeypatch):
    calls = []
    monkeypatch.setattr("requests.get", lambda *a, **k: calls.append(1) or Resp(401))
    for expected in (1, 2):
        events, stats = ticketmaster.collect_events(day(0), day(60), set())
        assert events == [] and len(calls) == expected
        assert "http_401" in stats["errors"][0] and "cle-secrete" not in str(stats)


def test_bandsintown_refusal_stops_at_once_and_is_not_cached(world, monkeypatch):
    calls = []
    monkeypatch.setenv("BANDSINTOWN_APP_ID", "x")
    monkeypatch.setattr("requests.get", lambda *a, **k: calls.append(1) or Resp(403))
    bandsintown.collect_events(["A", "B", "C"], day(0), day(9), set(), rate_limit_sleep=0)
    assert len(calls) == 1


# ── Songkick ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", ["virgile", "https://www.songkick.com/users/virgile",
                                  "webcal://www.songkick.com/users/virgile/calendars.ics?filter=attendance",
                                  "songkick.com/fr/users/virgile"])
def test_feed_accepts_name_or_address(text):
    urls = songkick_ical.feed_urls(text)
    assert urls["attendance"] == "https://www.songkick.com/users/virgile/calendars.ics?filter=attendance"


def test_feed_keeps_private_key():
    urls = songkick_ical.feed_urls("https://www.songkick.com/users/v/calendars.ics?filter=attendance&key=ab1")
    assert urls["tracked_artist"].endswith("filter=tracked_artist&key=ab1")


@pytest.mark.parametrize("text", ["http://169.254.169.254/users/x", "https://songkick.com.evil.fr/users/x",
                                  "https://a@evil.fr/users/x", "https://www.songkick.com@evil.fr/users/x",
                                  "file:///users/x", "..", "a b", "https://www.songkick.com/artists/1"])
def test_feed_refuses_anything_else(text):
    with pytest.raises(ValueError):
        songkick_ical.feed_urls(text)


def test_ics_folding_escapes_and_status(world):
    text = ics((day(5), "Sampa The Great\r\n  at New Morning (5 Jan 27)", "You\u2019re going.\\n\\nhttps://www.songkick.com/c/1"),
               (day(6), "Kokoroko", "You\u2019re tracking this event."))
    a, b = [songkick_ical.to_event(e, "attendance") for e in songkick_ical.parse_ics(text)]
    assert (a["lineup_raw"], a["venue"], a["city"], a["attendance"]) == (
        "Sampa The Great", "New Morning", "Paris", "J'y vais")
    assert a["url"] == "https://www.songkick.com/c/1"
    assert (b["lineup_raw"], b["venue"], b["attendance"]) == ("Kokoroko", "New Morning", "Intéressé")


# ── Suivi ─────────────────────────────────────────────────────────────────────

def test_songkick_attendance_fills_tracking_but_never_overwrites(world):
    world["attendance"] = ics((day(5), "Kokoroko at New Morning", "You're going."))
    r = pipeline.run_pipeline(plays("Autre"), songkick_feed="virgile")
    t = tracking.sync({}, r)
    (item,) = tracking.items(t)
    assert item["follow"] == "J'y vais" and item["artist"] == "Kokoroko"
    t = tracking.set_status(t, item, tracking.TICKET)
    assert tracking.items(tracking.sync(t, r))[0]["follow"] == tracking.TICKET
    t = tracking.set_status(t, item, None)
    assert tracking.items(tracking.sync(t, r)) == []


def test_tracking_refreshes_ticket_status(world):
    world["tm"] = [tm_event(day(10), ["Erykah Badu"], code="cancelled")]
    ev = {"date": day(10), "artist": "Erykah Badu", "status": "En vente"}
    t = tracking.set_status({}, ev, tracking.GOING)
    t = tracking.sync(t, pipeline.run_pipeline(plays("Erykah Badu")))
    assert tracking.items(t)[0]["status"] == "Annulé"


# ── Mail ──────────────────────────────────────────────────────────────────────

def at(*a):
    return datetime.datetime(*a, tzinfo=PARIS)


def test_mail_schedule():
    s = {"enabled": True, "email": "a@b.fr", "since": at(2027, 1, 4, 10).timestamp()}
    assert not digest.is_due(s, at(2027, 1, 7, 7, 59))     # jeudi, trop tôt
    assert digest.is_due(s, at(2027, 1, 7, 8, 0))
    assert digest.is_due(s, at(2027, 1, 8, 20))            # rattrapage
    assert not digest.is_due(s, at(2027, 1, 10, 9))        # trop tard
    late = dict(s, since=at(2027, 1, 7, 9).timestamp())    # inscrit après le créneau
    assert not digest.is_due(late, at(2027, 1, 7, 10)) and digest.is_due(late, at(2027, 1, 14, 9))
    assert not digest.is_due(dict(s, enabled=False), at(2027, 1, 7, 9)) and not digest.is_due(None, at(2027, 1, 7, 9))


def test_mail_escapes_and_drops_unsafe_links():
    ev = {"date": "2027-01-10", "artist": "<b>X</b>", "venue": "A & B", "ticket_url": "javascript:alert(1)"}
    subject, body = digest.build("", [ev], [], [])
    assert subject == "1 nouveau concert pour toi"
    assert "<b>X" not in body and "&lt;b&gt;X" in body and "javascript" not in body
    assert digest.build("Ana", [], [], []) is None


@pytest.mark.parametrize("bad", ["", "x", "a@b", "a@b.fr\nBcc: c@d.fr", "a@b.fr,c@d.fr", None])
def test_bad_addresses(bad):
    assert not digest.valid_email(bad)


@pytest.fixture
def member(world, monkeypatch):
    monkeypatch.setenv("INVITE_CODE", "code")
    monkeypatch.setenv("RESEND_API_KEY", "re_x")
    p = storage.create_profile("Ana", "motdepasse", "code")[0]
    storage.save_history(p["id"], {"dfm": plays("Erykah Badu", "Pas Moi"), "lib": None, "playlists": [], "mode": "x"})
    storage.set_setting(p["id"], "not_me", ["Pas Moi"])
    storage.set_setting(p["id"], "cr_digest", {"enabled": True, "email": "ana@b.fr", "since": 0})
    world["tm"] = [tm_event(day(10), ["Erykah Badu"]), tm_event(day(11), ["Pas Moi"])]
    world["sent"], world["mail_status"] = [], 200

    def post(url, **kw):
        world["sent"].append(kw["json"])
        return Resp(world["mail_status"])
    monkeypatch.setattr("requests.post", post)
    return p["id"]


def test_one_mail_per_week_then_only_news(world, member):
    now = digest.slot(digest.now_local()) + datetime.timedelta(hours=1)
    digest.tick(now)
    digest.tick(now)
    assert len(world["sent"]) == 1
    mail = world["sent"][0]
    assert mail["to"] == ["ana@b.fr"] and "Erykah Badu" in mail["html"] and "Pas Moi" not in mail["html"]
    digest.tick(now + datetime.timedelta(days=7))
    assert len(world["sent"]) == 1      # rien de neuf, pas de mail


def test_failed_mail_is_retried_a_few_times(world, member):
    now = digest.slot(digest.now_local()) + datetime.timedelta(hours=1)
    world["mail_status"], failures = 500, {}
    for _ in range(digest.MAX_TRIES + 3):
        digest.tick(now, failures)
    assert len(world["sent"]) == digest.MAX_TRIES
    world["mail_status"] = 200
    digest.tick(now, {})
    assert len(world["sent"]) == digest.MAX_TRIES + 1


def test_claim_is_exclusive_but_recovers_from_a_crash(world, member):
    assert storage.claim(member, "k") and not storage.claim(member, "k")
    assert storage.claim(member, "k", stale_after=0)
    storage.finish(member, "k", True)
    assert not storage.claim(member, "k", stale_after=0)


# ── Page ──────────────────────────────────────────────────────────────────────

def test_page_search_follow_exclude_and_settings(world, member):
    storage.set_setting(member, "cr_songkick", "virgile")
    world["attendance"] = ics((day(5), "Kokoroko at New Morning", "You're going."))
    page = AppTest.from_file(APP, default_timeout=60)
    page.session_state["profile"] = {"id": member, "name": "Ana"}
    page.session_state["raw"] = storage.load_history(member)
    page.session_state["nav_section"], page.session_state["nav_À découvrir"] = "À découvrir", "Concerts"
    page.run()
    assert not page.exception
    next(b for b in page.button if b.label == "Chercher").click().run()
    assert not page.exception, [e.message for e in page.exception]
    tables = [d.value for d in page.dataframe]
    assert any("Erykah Badu" in t["artist"].tolist() for t in tables)
    assert any("Kokoroko" in t["artist"].tolist() for t in tables)
    assert tracking.items(storage.get_setting(member, "cr_tracking"))[0]["follow"] == "J'y vais"
    next(b for b in page.button if b.label == "M'envoyer un essai").click().run()
    assert not page.exception and len(world["sent"]) == 1
    next(m for m in page.multiselect if m.label == "Artistes exclus").set_value(["Erykah Badu"])
    next(b for b in page.button if b.label == "Enregistrer les exclusions").click().run()
    assert not page.exception and storage.get_setting(member, "cr_excluded") == ["Erykah Badu"]


def test_only_one_scheduler_per_process(world):
    assert digest.start_scheduler() is digest.start_scheduler()
