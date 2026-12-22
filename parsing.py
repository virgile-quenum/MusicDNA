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
        'reason_end': r.get('reason_end') or '',
        'shuffle':    bool(r.get('shuffle', False)),
        'track_uri':  r.get('spotify_track_uri') or '',
        'platform':   r.get('platform') or '',
    }


def parse_std(r):
    ms = r.get('msPlayed', r.get('ms_played')) or 0
    if not (r.get('trackName') and ms >= MIN_MS):
        return None
    return {
        'ts': r.get('endTime', ''), 'artistName': r.get('artistName') or '',
        'trackName': r.get('trackName') or '', 'albumName': '',
        'ms': ms, 'skipped': ms < 30000,
        'reason_end': '', 'shuffle': False, 'track_uri': '', 'platform': '',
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


def _complete(long, short):
    """Ajoute à l'export long les écoutes courtes strictement postérieures."""
    if not long:
        return list(short)
    end = max(_norm_ts(r['ts']) for r in long)
    return long + [r for r in short if _norm_ts(r['ts']) > end]


def parse_zips(blobs):
    """blobs : liste de contenus zip. Renvoie None si aucune écoute trouvée."""
    ext, std, pod_ext, pod_std, lib, playlists = [], [], [], [], {}, []
    for blob in blobs:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            for path in z.namelist():
                name = path.rsplit('/', 1)[-1]
                if not name.endswith('.json') or name.startswith('.'):
                    continue
                if name.startswith('Streaming_History_Audio_'):
                    for r in json.loads(z.read(path)):
                        rec = parse_ext(r)
                        if rec:
                            ext.append(rec)
                        else:
                            pod = parse_podcast(r)
                            if pod:
                                pod_ext.append(pod)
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
    records = _complete(ext, std)
    if not records:
        return None
    mine, kids = split(records)
    return {
        'dfm': make_df(mine), 'dfd': make_df(kids),
        'dfp': make_df(_complete(pod_ext, pod_std)),
        'lib': lib, 'playlists': playlists,
        'mode': 'extended' if ext else 'standard',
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
