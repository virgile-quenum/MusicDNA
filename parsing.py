"""
parsing.py : lecture des exports Spotify.

Accepte un ou plusieurs zips, dans n'importe quel ordre :
- "Extended streaming history" : toute la vie du compte ;
- "Account data" : likes, playlists et 12 derniers mois.
Si les deux sont fournis, l'export court ne sert qu'à compléter ce qui est
postérieur à la fin de l'export long (pas de double comptage).
"""

import io
import json
import os
import zipfile

import pandas as pd

from filters import split

MIN_MS = 10000
LOCAL_TZ = os.environ.get("MUSICDNA_TZ", "Europe/Paris")


def parse_ext(r):
    if not (r.get('master_metadata_track_name')
            and str(r.get('spotify_track_uri', '')).startswith('spotify:track:')
            and (r.get('ms_played') or 0) >= MIN_MS):
        return None
    return {
        'ts':         r['ts'],
        'artistName': r.get('master_metadata_album_artist_name') or '',
        'trackName':  r.get('master_metadata_track_name') or '',
        'albumName':  r.get('master_metadata_album_album_name') or '',
        'ms':         r['ms_played'],
        'skipped':    bool(r.get('skipped', False)),
        'shuffle':    bool(r.get('shuffle', False)),
    }


def parse_std(r):
    ms = r.get('msPlayed', r.get('ms_played')) or 0
    if not (r.get('trackName') and ms >= MIN_MS):
        return None
    return {
        'ts': r.get('endTime', ''), 'artistName': r.get('artistName') or '',
        'trackName': r.get('trackName') or '', 'albumName': '',
        'ms': ms, 'skipped': ms < 30000,
        'shuffle': False,
    }


def parse_podcast(r):
    uri = str(r.get('spotify_episode_uri') or r.get('spotify_track_uri') or '')
    if not uri.startswith('spotify:episode:') or (r.get('ms_played') or 0) < MIN_MS:
        return None
    return {
        'ts':      r['ts'],
        'show':    r.get('episode_show_name') or r.get('master_metadata_album_album_name') or 'Unknown Show',
        'episode': r.get('episode_name') or r.get('master_metadata_track_name') or 'Unknown Episode',
        'ms':      r['ms_played'],
    }


def parse_podcast_std(r):
    if not r.get('podcastName') or (r.get('msPlayed') or 0) < MIN_MS:
        return None
    return {'ts': r.get('endTime', ''), 'show': r['podcastName'],
            'episode': r.get('episodeName') or 'Unknown Episode', 'ms': r['msPlayed']}


def make_df(records):
    if not records:
        return pd.DataFrame()
    df = pd.DataFrame(records)
    # Spotify écrit en UTC ; on passe à l'heure locale, sinon "à 22h" devient "à 20h".
    df['ts'] = (pd.to_datetime(df['ts'], utc=True, errors='coerce', format='mixed')
                .dt.tz_convert(LOCAL_TZ).dt.tz_localize(None))
    df = df.dropna(subset=['ts']).reset_index(drop=True)
    df['year']  = df['ts'].dt.year
    df['month'] = df['ts'].dt.month
    df['hour']  = df['ts'].dt.hour
    df['dow']   = df['ts'].dt.dayofweek
    df['ym']    = df['ts'].dt.to_period('M').astype(str)
    return df


def _norm_ts(ts):
    return ts.replace('T', ' ')[:16]


def _after(records, end):
    """Écoutes courtes strictement postérieures à la fin de l'export long."""
    return [r for r in records if not end or _norm_ts(r['ts']) > end]


def _concat(frames):
    frames = [f for f in frames if not f.empty]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def parse_zips(files):
    """files : zips (contenu en bytes ou fichier ouvert). None si aucune écoute.

    L'export long est converti fichier par fichier : garder toutes les écoutes
    en objets Python avant de faire un tableau dépassait la mémoire du serveur."""
    mine, kids, pods = [], [], []
    std, pod_std, lib, playlists = [], [], {}, []
    ext_end = pod_end = ''
    for file in files:
        with zipfile.ZipFile(io.BytesIO(file) if isinstance(file, bytes) else file) as z:
            for path in z.namelist():
                name = path.rsplit('/', 1)[-1]
                if not name.endswith('.json') or name.startswith('.'):
                    continue
                if name.startswith('Streaming_History_Audio_'):
                    ext, pod_ext = [], []
                    for r in json.loads(z.read(path)):
                        rec = parse_ext(r)
                        if rec:
                            ext.append(rec)
                        else:
                            pod = parse_podcast(r)
                            if pod:
                                pod_ext.append(pod)
                    ext_end = max([ext_end] + [_norm_ts(r['ts']) for r in ext])
                    pod_end = max([pod_end] + [_norm_ts(r['ts']) for r in pod_ext])
                    for part, out in zip((*split(ext), pod_ext), (mine, kids, pods)):
                        out.append(make_df(part))
                    del ext, pod_ext
                elif name.startswith('StreamingHistory_music_') or name in ('StreamingHistory0.json', 'StreamingHistory1.json'):
                    std += [x for x in map(parse_std, json.loads(z.read(path))) if x]
                elif name.startswith('StreamingHistory_podcast_'):
                    pod_std += [x for x in map(parse_podcast_std, json.loads(z.read(path))) if x]
                elif name == 'YourLibrary.json':
                    raw = json.loads(z.read(path))
                    lib = raw if isinstance(raw, dict) else {'tracks': raw}
                elif name.startswith('Playlist') and name[8:-5].isdigit() or name == 'Playlist.json':
                    for p in json.loads(z.read(path)).get('playlists', []):
                        # "track" est vide pour un épisode ou un fichier local
                        items = [i for i in p.get('items') or [] if i.get('track')]
                        playlists.append(dict(p, items=items))
    for part, out in zip(split(_after(std, ext_end)), (mine, kids)):
        out.append(make_df(part))
    pods.append(make_df(_after(pod_std, pod_end)))
    dfm, dfd = _concat(mine), _concat(kids)
    if dfm.empty and dfd.empty:
        return None
    return {
        'dfm': dfm, 'dfd': dfd, 'dfp': _concat(pods),
        'lib': lib, 'playlists': playlists,
        'mode': 'extended' if ext_end else 'standard',
    }


def merge_exports(old, new):
    """Combine un nouvel import avec ce qui est déjà enregistré : un export
    court prolonge l'historique long, et un export long garde likes et playlists."""
    out = dict(new)
    out['lib'] = new['lib'] or old.get('lib') or {}
    out['playlists'] = new['playlists'] or old.get('playlists') or []
    if new['mode'] == 'standard' and old.get('mode') == 'extended':
        out['mode'] = 'extended'
        ends = [old[k]['ts'].max() for k in ('dfm', 'dfd') if not old[k].empty]
        for k, end in (('dfm', max(ends)), ('dfd', max(ends)),
                       ('dfp', old['dfp']['ts'].max() if not old['dfp'].empty else None)):
            fresh = new[k]
            if not fresh.empty and end is not None:
                fresh = fresh[fresh['ts'].dt.floor('min') > end.floor('min')]
            parts = [d for d in (old[k], fresh) if not d.empty]
            out[k] = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    return out
