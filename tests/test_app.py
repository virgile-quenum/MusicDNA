"""Tests hors ligne avec des données inventées : import, profils, filtre, miroir, recos, écrans."""

import io
import json
import os
import zipfile

import pytest
from streamlit.testing.v1 import AppTest

import decouvrir
import exclusions
import miroir
import mon_evolution
import parsing
import storage

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


def ext(ts, artist, track="Titre", ms=200_000):
    return {"ts": ts, "master_metadata_album_artist_name": artist, "master_metadata_track_name": track,
            "master_metadata_album_album_name": "Album", "spotify_track_uri": "spotify:track:x",
            "ms_played": ms, "skipped": False, "shuffle": False, "reason_end": "trackdone", "platform": "ios"}


def pod(ts, show):
    return {"ts": ts, "episode_show_name": show, "episode_name": "Ep", "spotify_episode_uri": "spotify:episode:y",
            "ms_played": 600_000}


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr("Spotify/" + name, json.dumps(data))
    return buf.getvalue()


@pytest.fixture
def long_zip():
    rows = [pod("2024-05-01T10:00:00Z", "Mon podcast")]
    for year in (2023, 2024):
        for m in range(1, 13):
            for k, artist in enumerate(["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta"]):
                rows += [ext("%d-%02d-%02dT19:%02d:00Z" % (year, m, k + 1, i), artist, "T%d" % (i % 4))
                         for i in range(12 - k)]
    return make_zip({"Streaming_History_Audio_2023-2024_0.json": rows})


@pytest.fixture
def short_zip():
    return make_zip({
        "StreamingHistory_music_0.json": [
            {"endTime": "2024-12-01 19:00", "artistName": "Alpha", "trackName": "T0", "msPlayed": 200000},
            {"endTime": "2025-01-10 19:00", "artistName": "Nouveau", "trackName": "N", "msPlayed": 200000}],
        "YourLibrary.json": {"tracks": [{"artist": "Beta", "track": "T1", "album": "", "uri": ""},
                                        {"artist": "Alpha", "track": "T0", "album": "", "uri": ""}]},
        "Playlist1.json": {"playlists": [{"name": "P", "items": [
            {"track": {"artistName": "Beta", "trackName": "T1"}}, {"track": None}]}]},
        "Payments.json": {"secret": "ne doit pas être stocké"}})


@pytest.fixture
def data(monkeypatch, tmp_path):
    monkeypatch.setenv("MUSICDNA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("INVITE_CODE", "code-secret")
    monkeypatch.setattr(storage.time, "sleep", lambda s: None)
    return tmp_path


# ── Import ────────────────────────────────────────────────────────────────────

def test_order_of_zips_does_not_matter_and_no_double_count(long_zip, short_zip):
    a, b = parsing.parse_zips([long_zip, short_zip]), parsing.parse_zips([short_zip, long_zip])
    assert a["mode"] == b["mode"] == "extended"
    assert len(a["dfm"]) == len(b["dfm"])
    assert len(a["dfm"]) == len(parsing.parse_zips([long_zip])["dfm"]) + 1   # seule l'écoute de 2025 s'ajoute
    assert a["lib"]["tracks"] and a["playlists"]


def test_short_export_alone_works(short_zip):
    p = parsing.parse_zips([short_zip])
    assert p["mode"] == "standard" and len(p["dfm"]) == 2


def test_later_short_import_extends_saved_history(long_zip, short_zip):
    merged = parsing.merge_exports(parsing.parse_zips([long_zip]), parsing.parse_zips([short_zip]))
    assert merged["mode"] == "extended"
    assert len(merged["dfm"]) == len(parsing.parse_zips([long_zip, short_zip])["dfm"])
    assert merged["lib"]["tracks"]


def test_hours_are_local_time(long_zip):
    d = parsing.parse_zips([long_zip])["dfm"]
    assert set(d[d["month"] == 7]["hour"]) == {21} and set(d[d["month"] == 1]["hour"]) == {20}


def test_empty_zip_returns_none():
    assert parsing.parse_zips([make_zip({"autre.json": []})]) is None


# ── Profils ───────────────────────────────────────────────────────────────────

def test_profile_requires_invite_and_password(data):
    assert storage.create_profile("Ana", "motdepasse", "faux")[0] is None
    assert storage.create_profile("Ana", "court", "code-secret")[0] is None
    assert storage.create_profile("Ana", "motdepasse", "code-secret")[0]
    assert storage.create_profile(" ana ", "motdepasse", "code-secret")[0] is None


def test_no_invite_code_means_no_profiles(data, monkeypatch):
    monkeypatch.delenv("INVITE_CODE")
    assert storage.create_profile("Ana", "motdepasse", "")[0] is None


def test_login_and_lockout(data):
    storage.create_profile("Ana", "motdepasse", "code-secret")
    assert storage.login("ANA", "motdepasse")[0]["name"] == "Ana"
    for _ in range(storage.MAX_FAILS):
        assert storage.login("Ana", "faux")[0] is None
    assert storage.login("Ana", "motdepasse")[0] is None


def test_data_is_separate_and_deletable(data, long_zip, short_zip):
    a = storage.create_profile("Ana", "motdepasse", "code-secret")[0]
    b = storage.create_profile("Bob", "motdepasse", "code-secret")[0]
    parsed = parsing.parse_zips([long_zip, short_zip])
    storage.save_history(a["id"], parsed)
    storage.set_setting(a["id"], "not_me", ["Beta"])
    back = storage.load_history(a["id"])
    assert back["dfm"].equals(parsed["dfm"]) and back["lib"] == parsed["lib"]
    assert storage.load_history(b["id"]) is None and storage.get_setting(b["id"], "not_me") is None
    stored = b"".join(p.read_bytes() for p in data.rglob("*") if p.is_file())
    assert b"ne doit pas" not in stored and b"motdepasse" not in stored
    storage.delete_profile(a["id"])
    assert storage.load_history(a["id"]) is None and storage.login("Ana", "motdepasse")[0] is None
    assert storage.login("Bob", "motdepasse")[0]


# ── Analyses ──────────────────────────────────────────────────────────────────

def test_not_me_removes_artist_everywhere(long_zip, short_zip):
    raw = parsing.parse_zips([long_zip, short_zip])
    v = exclusions.apply(raw, ["BETA"])
    assert "Beta" not in set(v["dfm"]["artistName"]) and "Beta" in set(raw["dfm"]["artistName"])
    assert [t["artist"] for t in v["lib"]["tracks"]] == ["Alpha"]
    assert v["playlists"][0]["items"] == [] and len(raw["playlists"][0]["items"]) == 1


def test_mirror_compares_guess_to_facts(long_zip):
    dfm = parsing.parse_zips([long_zip])["dfm"]
    r = miroir.compare({"period": miroir.PERIODS[1], "artists": ["alpha", "Zeta", "Epsillon", "Inconnu", "Alpha"]}, dfm)
    assert [x["rank"] for x in r["rows"]] == [1, 6, 5, None]
    assert r["hits"] == 2
    assert [t["name"] for t in r["top5"]] == ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"]
    assert [t["guessed"] for t in r["top5"]] == [True, False, False, False, True]
    assert r["moment"] == "Soir (18h à minuit)"
    assert 90 <= r["replay"] <= 100


def test_recommendations_skip_known_and_hidden(long_zip):
    dfm = parsing.parse_zips([long_zip])["dfm"]

    def fetch(artist):
        if artist == "Zeta":
            return None
        return [{"name": "Beta", "match": 1, "url": ""}, {"name": "Commun", "match": .5, "url": ""},
                {"name": "Masqué", "match": .9, "url": ""}, {"name": "Ami de " + artist, "match": .6, "url": ""}]
    items, failed = decouvrir.recommend(dfm, fetch, hidden=["masque"])
    names = [i["name"] for i in items]
    assert names[0] == "Commun" and "Beta" not in names and "Masqué" not in names
    assert failed == 1 and len(items[0]["via"]) == 3


def test_top_by_year(long_zip):
    t = mon_evolution.top_by_year(parsing.parse_zips([long_zip])["dfm"])
    assert [a for a, _, _ in t[2023]] == ["Alpha", "Beta", "Gamma"]


# ── Écrans ────────────────────────────────────────────────────────────────────

SCREENS = {"Mes goûts": ["Vue d'ensemble", "Artistes et titres", "Likes", "Playlists", "En direct"],
           "Mon évolution": ["Année par année", "Moments marquants", "Oubliés", "Goûts récents", "Vie de parent"],
           "Mes podcasts": [None], "À découvrir": ["Artistes", "Concerts", "Livres", "Pépites cachées"],
           "Mon portrait": ["Le miroir", "Qui es-tu ?"], "Fun": ["Horoscope", "Jumeau célèbre", "Hall of Shame"]}


@pytest.mark.parametrize("section,page", [(s, p) for s, ps in SCREENS.items() for p in ps])
@pytest.mark.parametrize("with_short", [True, False])
def test_every_screen_opens(data, monkeypatch, long_zip, short_zip, section, page, with_short):
    for k in ("INVITE_CODE", "LASTFM_API_KEY", "ANTHROPIC_API_KEY", "BANDSINTOWN_APP_ID"):
        monkeypatch.delenv(k, raising=False)
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["raw"] = parsing.parse_zips([long_zip] + ([short_zip] if with_short else []))
    at.session_state["nav_section"] = section
    if page:
        at.session_state["nav_" + section] = page
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.title


def test_gate_hides_everything_without_profile(data):
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception and at.title[0].value == "MusicDNA"
    assert "login_pw" in {t.key for t in at.text_input} and not at.metric


def test_signup_then_login_keeps_answers(data):
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.text_input("su_code").set_value("code-secret")
    at.text_input("su_name").set_value("Ana")
    at.text_input("su_pw").set_value("motdepasse")
    next(b for b in at.button if b.label == "Créer").click().run()
    assert not at.exception and at.session_state["profile"]["name"] == "Ana"
    storage.set_setting(at.session_state["profile"]["id"], "not_me", ["Beta"])
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.text_input("login_name").set_value("ana")
    at.text_input("login_pw").set_value("motdepasse")
    next(b for b in at.button if b.label == "Entrer").click().run()
    assert at.session_state["profile"]["name"] == "Ana"


def test_first_profile_owns_the_app_then_invites(data, monkeypatch):
    monkeypatch.delenv("INVITE_CODE")
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(data))
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception and "su_code" not in {t.key for t in at.text_input} and not at.metric
    at.text_input("su_name").set_value("Ana")
    at.text_input("su_pw").set_value("motdepasse")
    next(b for b in at.button if b.label == "Créer").click().run()
    assert not at.exception
    pid, code = at.session_state["profile"]["id"], storage.invite_code()
    assert storage.is_owner(pid) and len(code) >= 20 and storage.invite_code() == code
    assert any(code in c.value for c in at.code)
    for wrong in ("", None, "faux"):
        assert storage.create_profile("Bob", "motdepasse", wrong)[0] is None
    bob = storage.create_profile("Bob", "motdepasse", code)[0]
    assert bob and not storage.is_owner(bob["id"])
    gate = AppTest.from_file(APP, default_timeout=60).run()
    assert "su_code" in {t.key for t in gate.text_input}


@pytest.fixture
def spotify(monkeypatch):
    import spotify_auth
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "client")
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "secret")
    monkeypatch.setenv("REDIRECT_URI", "https://app.test/")

    class Ok:
        status_code = 200

        def json(self):
            return {"access_token": "a", "refresh_token": "r", "expires_in": 3600}
    monkeypatch.setattr(spotify_auth.requests, "post", lambda *a, **k: Ok())
    monkeypatch.setattr(spotify_auth, "api_get", lambda *a, **k: None)


def test_spotify_button_and_both_files_are_explained(data, spotify):
    p = storage.create_profile("Ana", "motdepasse", "code-secret")[0]
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["profile"] = p
    at.run()
    text = " ".join(m.value for m in at.markdown)
    assert not at.exception and "Connecter mon compte Spotify" in text and "state=" in text
    assert "Historique de streaming étendu" in text and "Données du compte" in text


def test_return_from_spotify_restores_profile_once(data, spotify, long_zip):
    p = storage.create_profile("Ana", "motdepasse", "code-secret")[0]
    storage.save_history(p["id"], parsing.parse_zips([long_zip]))
    ticket = storage.open_ticket(p["id"])
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["code"], at.query_params["state"] = "abc", ticket
    at.run()
    assert not at.exception and at.session_state["profile"]["name"] == "Ana"
    assert at.session_state["spotify_token"]["access_token"] == "a" and not at.query_params
    again = AppTest.from_file(APP, default_timeout=60)
    again.query_params["code"], again.query_params["state"] = "abc", ticket
    again.run()
    assert "profile" not in again.session_state and "spotify_token" not in again.session_state


def test_ticket_expires_and_dies_with_profile(data, monkeypatch):
    p = storage.create_profile("Ana", "motdepasse", "code-secret")[0]
    old, other = storage.open_ticket(p["id"]), storage.open_ticket(p["id"])
    storage.delete_profile(p["id"])
    assert storage.use_ticket(other) is None and storage.use_ticket("") is None
    monkeypatch.setattr(storage, "OAUTH_SECONDS", -1)
    assert storage.use_ticket(old) is None


def test_shared_history_follows_new_import(data, long_zip, short_zip):
    p = storage.create_profile("Ana", "motdepasse", "code-secret")[0]["id"]
    storage.save_history(p, parsing.parse_zips([long_zip]))
    first = storage.load_history(p)
    assert storage.load_history(p)["dfm"] is first["dfm"]
    storage.save_history(p, parsing.parse_zips([long_zip, short_zip]))
    assert len(storage.load_history(p)["dfm"]) == len(first["dfm"]) + 1
    storage.delete_history(p)
    assert storage.load_history(p) is None
