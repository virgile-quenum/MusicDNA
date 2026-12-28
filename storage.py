"""
storage.py : profils et données enregistrées.

Ce qui est stocké : le résultat du tri de l'export (écoutes, podcasts, likes,
playlists) et les réglages du profil. L'archive d'origine n'est jamais
enregistrée : l'export "compte" de Spotify contient aussi l'adresse, les
paiements et les messages, dont l'app n'a pas besoin.

Où : MUSICDNA_DATA_DIR, sinon le volume Railway (variable posée par Railway),
sinon ./data. Sans volume, tout disparaît au redéploiement : voir persistent().
"""

import contextlib
import gzip
import hashlib
import hmac
import json
import os
import secrets
import shutil
import sqlite3
import threading
import time

import pandas as pd

MIN_PASSWORD = 8
MAX_FAILS = 8
LOCK_SECONDS = 15 * 60
_FRAMES = ("dfm", "dfd", "dfp")


def data_dir():
    path = (os.environ.get("MUSICDNA_DATA_DIR")
            or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")
            or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
    os.makedirs(path, exist_ok=True)
    return path


def persistent():
    return bool(os.environ.get("MUSICDNA_DATA_DIR")
                or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH"))


def _auto_invite():
    """Sans INVITE_CODE mais avec un volume Railway, l'app gère l'accès seule :
    le premier profil créé est le propriétaire, les suivants ont besoin du code
    tiré au hasard qu'il peut partager."""
    return not os.environ.get("INVITE_CODE", "").strip() and bool(
        os.environ.get("RAILWAY_VOLUME_MOUNT_PATH"))


def invite_code():
    code = os.environ.get("INVITE_CODE", "").strip()
    if code or not _auto_invite():
        return code
    with _db() as conn:
        conn.execute("INSERT OR IGNORE INTO settings (profile_id, key, value) VALUES ('', 'invite', ?)",
                     (json.dumps(secrets.token_urlsafe(18)),))
    return get_setting("", "invite")


def profiles_enabled():
    """Sans code d'invitation, n'importe qui pourrait créer un profil."""
    return _auto_invite() or bool(invite_code())


def needs_owner():
    """Vrai tant que personne n'a créé le premier profil."""
    return _auto_invite() and not profile_ids()


def is_owner(pid):
    return _auto_invite() and get_setting("", "owner") == pid


def check_invite(code):
    ok = profiles_enabled() and hmac.compare_digest(
        (code or "").strip().encode(), invite_code().encode())
    if not ok:
        time.sleep(1)
    return ok


@contextlib.contextmanager
def _db():
    conn = sqlite3.connect(os.path.join(data_dir(), "profiles.sqlite"), timeout=10)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS profiles ("
            " id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT UNIQUE NOT NULL,"
            " salt BLOB NOT NULL, pw BLOB NOT NULL,"
            " fails INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            " profile_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,"
            " PRIMARY KEY (profile_id, key))")
        yield conn
        conn.commit()
    finally:
        conn.close()


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def _key(name):
    return " ".join((name or "").split()).casefold()


def create_profile(name, password, code):
    """Renvoie (profil, erreur) ; un seul des deux est rempli."""
    name = " ".join((name or "").split())
    first = needs_owner()
    if not first and not check_invite(code):
        return None, "Ce code d'invitation n'est pas le bon."
    if not 2 <= len(name) <= 40:
        return None, "Choisis un prénom ou un pseudo de 2 à 40 caractères."
    if len(password or "") < MIN_PASSWORD:
        return None, "Le mot de passe doit faire au moins %d caractères." % MIN_PASSWORD
    salt, pid = secrets.token_bytes(16), secrets.token_hex(16)
    try:
        hashed = _hash(password, salt)
        with _db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # Revérifié sous verrou : deux premiers profils simultanés sont exclus.
            if first and conn.execute("SELECT 1 FROM profiles").fetchone():
                return None, "Ce code d'invitation n'est pas le bon."
            conn.execute(
                "INSERT INTO profiles (id, name, name_key, salt, pw) VALUES (?,?,?,?,?)",
                (pid, name, _key(name), salt, hashed))
            if first:
                conn.execute("INSERT OR REPLACE INTO settings (profile_id, key, value)"
                             " VALUES ('', 'owner', ?)", (json.dumps(pid),))
    except sqlite3.IntegrityError:
        return None, "Ce nom est déjà pris. Ajoute une initiale, par exemple."
    return {"id": pid, "name": name}, None


def login(name, password):
    """Renvoie (profil, erreur). Même message que le nom existe ou non."""
    bad = "Nom ou mot de passe incorrect."
    with _db() as conn:
        row = conn.execute(
            "SELECT id, name, salt, pw, fails, locked_until FROM profiles WHERE name_key=?",
            (_key(name),)).fetchone()
        if not row:
            _hash(password or "", b"0" * 16)
            return None, bad
        pid, display, salt, pw, fails, locked = row
        if locked > time.time():
            return None, "Trop d'essais. Réessaie dans 15 minutes."
        if hmac.compare_digest(_hash(password or "", salt), pw):
            conn.execute("UPDATE profiles SET fails=0, locked_until=0 WHERE id=?", (pid,))
            return {"id": pid, "name": display}, None
        fails += 1
        lock = time.time() + LOCK_SECONDS if fails >= MAX_FAILS else 0
        conn.execute("UPDATE profiles SET fails=?, locked_until=? WHERE id=?",
                     (0 if lock else fails, lock, pid))
        return None, bad


def get_setting(pid, key, default=None):
    with _db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE profile_id=? AND key=?",
                           (pid, key)).fetchone()
    return json.loads(row[0]) if row else default


def set_setting(pid, key, value):
    with _db() as conn:
        conn.execute(
            "INSERT INTO settings (profile_id, key, value) VALUES (?,?,?)"
            " ON CONFLICT(profile_id, key) DO UPDATE SET value=excluded.value",
            (pid, key, json.dumps(value, ensure_ascii=False)))


def profile_ids():
    with _db() as conn:
        return [r[0] for r in conn.execute("SELECT id FROM profiles")]


def claim(pid, key, stale_after=2 * 3600):
    """Réserve une tâche unique (un envoi par semaine). Renvoie False si elle
    est déjà faite, ou en cours ailleurs depuis moins de `stale_after`."""
    now = time.time()
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM settings WHERE profile_id=? AND key=?",
                           (pid, key)).fetchone()
        if row:
            state = json.loads(row[0])
            if state["done"] or now - state["at"] < stale_after:
                return False
        conn.execute("INSERT OR REPLACE INTO settings (profile_id, key, value) VALUES (?,?,?)",
                     (pid, key, json.dumps({"at": now, "done": False})))
    return True


def finish(pid, key, ok):
    """Clôt une tâche réservée ; en cas d'échec, elle redevient disponible."""
    if ok:
        set_setting(pid, key, {"at": time.time(), "done": True})
    else:
        with _db() as conn:
            conn.execute("DELETE FROM settings WHERE profile_id=? AND key=?", (pid, key))


OAUTH_SECONDS = 3600


def open_ticket(pid):
    """Billet à usage unique : au retour de Spotify la page est rechargée, il
    permet de retrouver le profil sans redemander le mot de passe."""
    ticket = secrets.token_urlsafe(32)
    now = time.time()
    with _db() as conn:
        for key, value in conn.execute(
                "SELECT key, value FROM settings WHERE profile_id='' AND key LIKE 'oauth:%'").fetchall():
            if json.loads(value)["at"] < now - OAUTH_SECONDS:
                conn.execute("DELETE FROM settings WHERE profile_id='' AND key=?", (key,))
        conn.execute("INSERT INTO settings (profile_id, key, value) VALUES ('', ?, ?)",
                     (_ticket_key(ticket), json.dumps({"pid": pid, "at": now})))
    return ticket


def _ticket_key(ticket):
    return "oauth:" + hashlib.sha256((ticket or "").encode()).hexdigest()


def use_ticket(ticket):
    """Renvoie le profil du billet et le détruit ; None s'il n'est plus valable."""
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        key = _ticket_key(ticket)
        row = conn.execute("SELECT value FROM settings WHERE profile_id='' AND key=?", (key,)).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM settings WHERE profile_id='' AND key=?", (key,))
        data = json.loads(row[0])
        if data["at"] < time.time() - OAUTH_SECONDS:
            return None
        found = conn.execute("SELECT id, name FROM profiles WHERE id=?", (data["pid"],)).fetchone()
    return {"id": found[0], "name": found[1]} if found else None


def _history_dir(pid):
    return os.path.join(data_dir(), "history", pid)


def save_history(pid, parsed):
    """Écrit dans un dossier temporaire puis bascule, pour ne jamais laisser
    un historique à moitié enregistré."""
    final = _history_dir(pid)
    tmp = final + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for name in _FRAMES:
        df = parsed.get(name)
        if df is not None and not df.empty:
            df.to_parquet(os.path.join(tmp, name + ".parquet"), index=False)
    with gzip.open(os.path.join(tmp, "library.json.gz"), "wt", encoding="utf-8") as f:
        json.dump({k: parsed.get(k) for k in ("lib", "playlists", "mode")}, f)
    shutil.rmtree(final, ignore_errors=True)
    os.replace(tmp, final)


_shared = {}
_shared_lock = threading.Lock()


def load_history(pid):
    """Un même historique ouvert dans deux onglets n'est chargé qu'une fois : à
    ne jamais modifier sur place."""
    path = os.path.join(_history_dir(pid), "library.json.gz")
    with _shared_lock:
        if not os.path.exists(path):
            _shared.pop(pid, None)
            return None
        stat = os.stat(path)
        version = (path, stat.st_mtime_ns, stat.st_ino)
        if _shared.get(pid, (None,))[0] != version:
            _shared.pop(pid, None)
            while len(_shared) >= 2:
                _shared.pop(next(iter(_shared)))
            _shared[pid] = (version, _read_history(pid))
        return dict(_shared[pid][1])


def _read_history(pid):
    folder = _history_dir(pid)
    with gzip.open(os.path.join(folder, "library.json.gz"), "rt", encoding="utf-8") as f:
        parsed = json.load(f)
    for name in _FRAMES:
        path = os.path.join(folder, name + ".parquet")
        parsed[name] = pd.read_parquet(path) if os.path.exists(path) else pd.DataFrame()
    return parsed


def delete_history(pid):
    shutil.rmtree(_history_dir(pid), ignore_errors=True)


def delete_profile(pid):
    delete_history(pid)
    with _db() as conn:
        conn.execute("DELETE FROM settings WHERE profile_id=?", (pid,))
        conn.execute("DELETE FROM profiles WHERE id=?", (pid,))
