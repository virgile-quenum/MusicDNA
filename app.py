import streamlit as st
import json, zipfile, io, sys, os
import pandas as pd
import hashlib

sys.path.insert(0, os.path.dirname(__file__))
from filters import split
from spotify_auth import handle_callback, is_authenticated, get_auth_url, render_connect_button

st.set_page_config(page_title="MusicDNA", page_icon="🎵",
                   layout="wide", initial_sidebar_state="expanded")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;900&display=swap');
* { font-family: 'Inter', sans-serif; }
[data-testid="stSidebar"] { background: #0a0a0a; border-right: 1px solid #1a1a1a; }
[data-testid="stSidebar"] * { color: #ccc; }
.metric-card { background:#0f0f0f; border:1px solid #1e1e1e; border-radius:12px; padding:18px; text-align:center; margin:4px 0; }
.metric-val { font-size:1.9em; font-weight:900; color:#A78BFA; }
.metric-lbl { font-size:.78em; color:#aaa; margin-top:5px; }
.insight { background:#0f0f0f; border-left:3px solid #7C3AED; border-radius:6px; padding:11px 15px; margin:7px 0; font-size:.87em; color:#ddd; line-height:1.7; }
.shame { background:#0f0505; border-left:3px solid #dc2626; border-radius:6px; padding:11px 15px; margin:7px 0; font-size:.87em; color:#ddd; line-height:1.7; }
h1 { color:#fff !important; }
h2 { color:#A78BFA !important; font-size:1em !important; text-transform:uppercase; letter-spacing:.09em; }
h3 { color:#fff !important; }
p { color:#ccc; }
.stTabs [data-baseweb="tab"] { color:#888; }
.stTabs [aria-selected="true"] { color:#A78BFA !important; }
.stCaption { color:#888 !important; }
div[data-testid="stMarkdownContainer"] p { color: #ccc; }
div[data-testid="stMarkdownContainer"] li { color: #ccc; }
span { color: inherit; }
.dataframe { color: #ccc !important; }
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

handle_callback()

for k, v in [('data_loaded', False), ('dfm', None), ('dfd', None),
              ('lib', {}), ('playlists', []), ('mode', None), ('dfp', None),
              ('_page', 'Overview'), ('kids_on', False), ('_cache_key', None)]:
    if k not in st.session_state:
        st.session_state[k] = v

def _make_cache_key(token_data):
    if not token_data:
        return None
    raw = token_data.get('refresh_token', '') or token_data.get('access_token', '')
    return hashlib.sha256(raw.encode()).hexdigest()[:16]

@st.cache_data(show_spinner=False)
def _cached_data(cache_key, zip1_bytes, zip2_bytes):
    return _parse_zips(zip1_bytes, zip2_bytes)

def _get_cache_key():
    tok = st.session_state.get('spotify_token')
    if tok:
        return _make_cache_key(tok)
    return None

def parse_ext(r):
    if not (r.get('master_metadata_track_name')
            and str(r.get('spotify_track_uri', '')).startswith('spotify:track:')
            and r.get('ms_played', 0) >= 10000):
        return None
    return {
        'ts':         r['ts'],
        'artistName': r.get('master_metadata_album_artist_name') or '',
        'trackName':  r.get('master_metadata_track_name') or '',
        'albumName':  r.get('master_metadata_album_album_name') or '',
        'ms':         r['ms_played'],
        'skipped':    bool(r.get('skipped', False)),
        'reason_end': r.get('reason_end', ''),
        'shuffle':    bool(r.get('shuffle', False)),
        'track_uri':  r.get('spotify_track_uri', ''),
        'platform':   r.get('platform', ''),
    }

def parse_std(r):
    if not (r.get('trackName') and r.get('ms_played', 0) >= 10000):
        return None
    return {
        'ts': r.get('endTime', ''), 'artistName': r.get('artistName', ''),
        'trackName': r.get('trackName', ''), 'albumName': '',
        'ms': r['ms_played'], 'skipped': r['ms_played'] < 30000,
        'reason_end': '', 'shuffle': False, 'track_uri': '', 'platform': '',
    }

def parse_podcast(r):
    uri = str(r.get('spotify_episode_uri', '') or r.get('spotify_track_uri', ''))
    if not uri.startswith('spotify:episode:'):
        return None
    if r.get('ms_played', 0) < 10000:
        return None
    return {
        'ts':      r['ts'],
        'show':    r.get('master_metadata_album_album_name') or r.get('episode_show_name') or 'Unknown Show',
        'episode': r.get('master_metadata_track_name') or r.get('episode_name') or 'Unknown Episode',
        'ms':      r['ms_played'],
    }

def make_df(records):
    if not records:
        return pd.DataFrame()
    df = pd.DataFrame(records)
    df['ts']    = pd.to_datetime(df['ts'], utc=True, errors='coerce').dt.tz_localize(None)
    df['year']  = df['ts'].dt.year
    df['month'] = df['ts'].dt.month
    df['hour']  = df['ts'].dt.hour
    df['dow']   = df['ts'].dt.dayofweek
    df['ym']    = df['ts'].dt.to_period('M').astype(str)
    return df

def make_podcast_df(records):
    if not records:
        return pd.DataFrame()
    df = pd.DataFrame(records)
    df['ts']    = pd.to_datetime(df['ts'], utc=True, errors='coerce').dt.tz_localize(None)
    df['year']  = df['ts'].dt.year
    df['hour']  = df['ts'].dt.hour
    df['dow']   = df['ts'].dt.dayofweek
    df['ym']    = df['ts'].dt.to_period('M').astype(str)
    return df

def _parse_single_zip(data):
    records, lib, playlists, mode, podcasts_raw = [], {}, [], None, []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        ext = [n for n in names if 'Streaming_History_Audio_' in n and n.endswith('.json')]
        std = [n for n in names if 'StreamingHistory_music_' in n and n.endswith('.json')]
        lf  = next((n for n in names if 'YourLibrary.json' in n), None)
        pfs = [n for n in names if 'Playlist' in n and n.endswith('.json')]
        if ext:
            mode = 'extended'
            for fn in ext:
                for r in json.loads(z.read(fn)):
                    rec = parse_ext(r)
                    if rec:
                        records.append(rec)
                    else:
                        pod = parse_podcast(r)
                        if pod: podcasts_raw.append(pod)
        elif std:
            mode = 'standard'
            for fn in std:
                for r in json.loads(z.read(fn)):
                    rec = parse_std(r)
                    if rec: records.append(rec)
        if lf:
            raw_lib = json.loads(z.read(lf))
            lib = raw_lib if isinstance(raw_lib, dict) else {'tracks': raw_lib} if isinstance(raw_lib, list) else {}
        for pf in pfs:
            try:
                playlists.extend(json.loads(z.read(pf)).get('playlists', []))
            except:
                pass
    return records, lib, playlists, mode, podcasts_raw

def _parse_zips(zip1_bytes, zip2_bytes):
    records, lib, playlists, mode, podcasts_raw = _parse_single_zip(zip1_bytes)
    if zip2_bytes:
        _, lib2, pl2, _, pod2 = _parse_single_zip(zip2_bytes)
        if lib2: lib = lib2
        if pl2:  playlists = pl2
        podcasts_raw.extend(pod2)
    if not records:
        return None
    my_r, dau_r = split(records)
    return {
        'dfm':       make_df(my_r),
        'dfd':       make_df(dau_r),
        'dfp':       make_podcast_df(podcasts_raw),
        'lib':       lib,
        'playlists': playlists,
        'mode':      mode,
    }

def _load_into_session(parsed):
    if not parsed:
        return False
    st.session_state.dfm        = parsed['dfm']
    st.session_state.dfd        = parsed['dfd']
    st.session_state.dfp        = parsed.get('dfp', pd.DataFrame())
    st.session_state.lib        = parsed['lib']
    st.session_state.playlists  = parsed['playlists']
    st.session_state.mode       = parsed['mode']
    st.session_state.data_loaded = True
    return True

def _run_prefetch(dfm, dfd, lib, playlists):
    """
    Run once after file parse. Stores score + behavioral traits in session_state.
    All tabs read from cache — zero recompute on navigation.
    """
    import score as score_mod
    import who_you_are as wya_mod

    if 'score' not in st.session_state:
        st.session_state['score'] = score_mod.compute_score(dfm, dfd, lib, playlists)

    # prefetch_traits is a no-op if 'who_traits' already cached
    wya_mod.prefetch_traits(dfm, dfd)

if (not st.session_state.data_loaded
        and is_authenticated()
        and st.session_state.get('_zip1_bytes') is not None):
    cached = _cached_data(
        _get_cache_key() or 'anon',
        st.session_state['_zip1_bytes'],
        st.session_state.get('_zip2_bytes')
    )
    if cached:
        _load_into_session(cached)
        st.session_state['_page'] = 'Overview'
        st.rerun()

# ── Navigation structure ──────────────────────────────────────────────────────

SECTION_YOUR_STORY = ["Overview", "Who You Are", "Musical Horoscope",
                      "Celebrity Twin", "Taste Drift"]
SECTION_DEEP_DIVES = ["Artists and Tracks", "Likes Autopsy", "Playlist Autopsy",
                      "Podcast Autopsy"]
SECTION_WITNESS    = ["The Witness"]
SECTION_FORGOTTEN  = ["Forgotten", "Explore"]
SECTION_DARK_SIDE  = ["Hall of Shame", "Parent Mode"]
SECTION_BEYOND     = ["Book Match"]
PAGES_FULL_DNA     = []

PAGES_BASE = (
    SECTION_YOUR_STORY +
    SECTION_DEEP_DIVES +
    SECTION_WITNESS    +
    SECTION_FORGOTTEN  +
    SECTION_DARK_SIDE  +
    SECTION_BEYOND
)

# ── SIDEBAR ───────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown(
        "<div style='padding:16px 0 8px;text-align:center;'>"
        "<div style='font-size:1.5em;font-weight:900;color:#fff;'>🎵 MusicDNA</div>"
        "<div style='font-size:.68em;color:#555;margin-top:2px;'>powered by DhalsimStream</div>"
        "</div>",
        unsafe_allow_html=True
    )
    st.markdown("---")

    # Book Match needs no Spotify data at all — always reachable, never
    # gated behind the zip upload below.
    st.markdown(
        "<div style='font-size:.7em;font-weight:700;color:#888;"
        "text-transform:uppercase;letter-spacing:.06em;margin-bottom:3px;'>"
        "Beyond music</div>",
        unsafe_allow_html=True
    )
    if st.button("Book Match", key="nav_book_match_standalone", use_container_width=True):
        st.session_state['_page'] = "Book Match"
        st.rerun()

    st.markdown("---")

    if is_authenticated():
        st.success("✓ Spotify connected")
        if st.button("Disconnect", use_container_width=True):
            del st.session_state['spotify_token']
            st.rerun()
    else:
        if st.session_state.data_loaded:
            st.warning("Connecting Spotify will reload the page. Your files will be restored automatically.")
        render_connect_button("Connect Spotify")
        st.caption("Connect first — files are restored automatically after.")

    st.markdown("---")

    if not st.session_state.data_loaded:
        if is_authenticated():
            st.markdown(
                "<div style='background:#0f0f0f;border:1px solid #7C3AED44;"
                "border-radius:8px;padding:12px;margin-bottom:12px;'>"
                "<div style='color:#A78BFA;font-size:.78em;font-weight:700;margin-bottom:4px;'>"
                "Unlock Full DNA</div>"
                "<div style='color:#888;font-size:.76em;line-height:1.6;'>"
                "Upload your Extended History zip to unlock all analyses."
                "</div></div>",
                unsafe_allow_html=True
            )

        st.markdown(
            "<a href='https://www.spotify.com/account/privacy' target='_blank' "
            "style='display:block;background:#0f0f0f;border:1px solid #1DB95444;"
            "border-radius:8px;padding:10px 14px;margin-bottom:14px;"
            "text-decoration:none;color:#1DB954;font-size:.8em;font-weight:700;'>"
            "↗ Download your Spotify data"
            "<div style='color:#888;font-weight:400;font-size:.85em;margin-top:2px;'>"
            "spotify.com/account/privacy — request Extended streaming history"
            "</div></a>",
            unsafe_allow_html=True
        )

        st.markdown("**Step 1 — Extended History**")
        st.caption("Your full 12-year analysis.")
        zip1 = st.file_uploader("Extended history zip", type="zip",
                                 key="zip1", label_visibility="collapsed")
        st.markdown("**Step 2 — Standard Export**")
        st.caption("Unlocks Likes Autopsy and Playlist Autopsy.")
        zip2 = st.file_uploader("Standard export zip", type="zip",
                                 key="zip2", label_visibility="collapsed")

        if zip1:
            if st.button("Analyse", use_container_width=True, type="primary"):
                with st.spinner("Loading your history..."):
                    zip1_bytes = zip1.read()
                    zip2_bytes = zip2.read() if zip2 else None
                    st.session_state['_zip1_bytes'] = zip1_bytes
                    st.session_state['_zip2_bytes'] = zip2_bytes
                    cache_key = _get_cache_key() or 'anon'
                    parsed = _cached_data(cache_key, zip1_bytes, zip2_bytes)
                    if _load_into_session(parsed):
                        st.session_state['_page'] = 'Overview'
                        st.rerun()
                    else:
                        st.error("No music data found.")

        if is_authenticated():
            st.markdown("---")
            st.session_state['_page'] = "spotify_mode"

    else:
        dfm_  = st.session_state.dfm
        mode_ = st.session_state.mode
        lib_  = st.session_state.lib

        if mode_ == 'extended':
            st.success("Extended (" + str(int(dfm_['year'].min())) + "–" + str(int(dfm_['year'].max())) + ")")
        else:
            st.warning("Standard export (12 months only)")

        has_likes     = bool(lib_.get('tracks')) if isinstance(lib_, dict) else bool(lib_)
        has_playlists = bool(st.session_state.playlists)
        if not has_likes:     st.warning("No likes — upload standard zip")
        if not has_playlists: st.warning("No playlists — upload standard zip")

        st.markdown("---")
        if st.button("Load new file", use_container_width=True):
            for k in ['data_loaded', 'dfm', 'dfd', 'lib', 'playlists', 'mode',
                      '_zip1_bytes', '_zip2_bytes', 'dfp',
                      'quiz_done', 'gap_shown', 'quiz_artist_save',
                      'quiz_style_save', 'quiz_time_save',
                      'genre_inline_data', 'who_traits', 'who_narrative',
                      'who_moments', 'score']:
                st.session_state[k] = False if k in ['data_loaded', 'quiz_done', 'gap_shown'] else (
                    {} if k == 'lib' else ([] if k == 'playlists' else None))
            st.rerun()

        st.markdown("---")

        nav_pages = PAGES_BASE.copy()
        if is_authenticated():
            nav_pages += PAGES_FULL_DNA

        section_map = {}
        for p in SECTION_YOUR_STORY: section_map[p] = ("Your story",      "#888")
        for p in SECTION_DEEP_DIVES: section_map[p] = ("Deep dives",      "#888")
        for p in SECTION_WITNESS:    section_map[p] = ("The witness",      "#888")
        for p in SECTION_FORGOTTEN:  section_map[p] = ("What you forgot",  "#888")
        for p in SECTION_DARK_SIDE:  section_map[p] = ("The dark side",    "#888")
        for p in SECTION_BEYOND:     section_map[p] = ("Beyond music",     "#888")

        current_section = ""
        for p in nav_pages:
            sec, color = section_map.get(p, ("", "#888"))
            if sec != current_section:
                current_section = sec
                st.markdown(
                    "<div style='font-size:.7em;font-weight:700;color:" + color + ";"
                    "text-transform:uppercase;letter-spacing:.06em;"
                    "margin:10px 0 3px;padding-left:2px;'>" + sec + "</div>",
                    unsafe_allow_html=True
                )
            if st.button(p, key="nav_" + p, use_container_width=True):
                st.session_state['_page'] = p
                st.rerun()

        st.markdown("---")
        kids_on = st.toggle("Include children's content", value=False)
        st.session_state['kids_on'] = kids_on
        st.caption(
            "Your music: " + str(len(dfm_)) + " plays · "
            + str(round(dfm_['ms'].sum() / 3600000)) + "h"
        )

# ── ROUTING ───────────────────────────────────────────────────────────────────

page = st.session_state.get('_page', 'Overview')

# Book Match needs no Spotify data — bypass the data_loaded gate entirely.
if page == "Book Match":
    import book_match.page as book_match_page
    book_match_page.render(None)
    st.stop()

if not st.session_state.data_loaded and not is_authenticated():
    import landing
    landing.render(get_auth_url, data_loaded=False)
    st.stop()

if not st.session_state.data_loaded and is_authenticated():
    import spotify_mode
    spotify_mode.render()
    st.stop()

if not st.session_state.data_loaded:
    st.stop()

dfm       = st.session_state.dfm
dfd       = st.session_state.dfd
lib       = st.session_state.lib
playlists = st.session_state.playlists
dfp       = st.session_state.get('dfp', pd.DataFrame())
kids_on   = st.session_state.get('kids_on', False)
df        = pd.concat([dfm, dfd]) if (kids_on and dfd is not None and not dfd.empty) else dfm

# ── PREFETCH — runs once per session after data is ready ──────────────────────
_run_prefetch(dfm, dfd, lib, playlists)

# ── PAGE DISPATCH ─────────────────────────────────────────────────────────────
if   "Overview"           in page: import overview;         overview.render(dfm, dfd, kids_on, lib, playlists)
elif "Who You Are"        in page: import who_you_are;      who_you_are.render(dfm, dfd, lib, playlists)
elif "Musical Horoscope"  in page: import horoscope;        horoscope.render(dfm, dfd, lib, playlists)
elif "Taste Drift"        in page: import taste_drift;      taste_drift.render(dfm)
elif "Likes Autopsy"      in page: import likes_autopsy;    likes_autopsy.render(dfm, lib, dfd)
elif "Playlist Autopsy"   in page: import playlist_autopsy; playlist_autopsy.render(dfm, playlists)
elif "Explore"            in page: import explore;          explore.render(dfm)
elif "Forgotten"          in page: import forgotten;        forgotten.render(dfm)
elif "The Witness"        in page: import witness;          witness.render(dfm, dfd)
elif "Hall of Shame"      in page: import hall_of_shame;    hall_of_shame.render(dfm, lib, playlists)
elif "Parent Mode"        in page: import parent_mode;      parent_mode.render(dfm, dfd, [])
elif "Celebrity Twin"     in page: import celebrity_twin;   celebrity_twin.render(dfm)
elif "Artists and Tracks" in page: import artists;          artists.render(df)
elif "Podcast Autopsy"    in page: import podcast_autopsy;  podcast_autopsy.render(dfp)
