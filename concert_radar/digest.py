"""
concert_radar/digest.py : le mail hebdomadaire des concerts.

Chaque jeudi matin, pour les profils qui l'ont demandé : les nouveaux concerts
depuis le dernier mail et le rappel de ceux qui sont suivis. Rien à dire = pas
de mail.

L'envoi passe par l'API HTTPS de Resend : Railway bloque le SMTP hors plan Pro.
Le planificateur tourne dans le processus de l'app, car un volume Railway ne
peut être lu que par un seul service (une tâche cron à part ne verrait pas les
profils). storage.claim() garantit un seul envoi par semaine et par profil.
"""

import datetime
import html
import logging
import os
import re
import threading
import time
from zoneinfo import ZoneInfo

import requests

import exclusions
import storage
from concert_radar import pipeline, tracking

log = logging.getLogger(__name__)

WEEKDAY, HOUR = 3, 8            # jeudi, 8 h
CATCH_UP = datetime.timedelta(days=2)
CHECK_EVERY = 15 * 60
MAX_TRIES = 4
MONTHS_AHEAD = 4
MAX_ROWS = 15
RESEND_URL = "https://api.resend.com/emails"
_EMAIL = re.compile(r"[^@\s<>,;\"]+@[^@\s<>,;\"]+\.[^@\s<>,;\".]+")


def is_available():
    return bool(os.environ.get("RESEND_API_KEY", "").strip())


def valid_email(text):
    return bool(_EMAIL.fullmatch(text or "")) and len(text) <= 254


def now_local():
    return datetime.datetime.now(ZoneInfo(os.environ.get("MUSICDNA_TZ", "Europe/Paris")))


def slot(now):
    """Dernier jeudi 8 h passé."""
    day = now - datetime.timedelta(days=(now.weekday() - WEEKDAY) % 7)
    out = day.replace(hour=HOUR, minute=0, second=0, microsecond=0)
    return out if out <= now else out - datetime.timedelta(days=7)


def is_due(settings, now):
    """Dû si le créneau est passé depuis peu, et postérieur à l'inscription."""
    s = settings or {}
    if not s.get("enabled") or not valid_email(s.get("email")):
        return False
    due = slot(now)
    return now - due <= CATCH_UP and s.get("since", 0) <= due.timestamp()


# ── Contenu ──────────────────────────────────────────────────────────────────

def pick(result, tracked, seen, today):
    """Sélection du mail : (nouveaux de mes artistes, nouveaux proches, suivis)."""
    def fresh(df):
        return [e for e in df.to_dict("records")
                if tracking.key(e) not in seen and tracking.key(e) not in tracked
                and e.get("status") != "Annulé"]
    return (fresh(result["my_artists"]), fresh(result["close_to_taste"]),
            tracking.items(tracked, tracking.ACTIVE, upcoming_from=today))


def _day(value):
    try:
        return datetime.date.fromisoformat(str(value)[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return ""


def _rows(events, extra):
    out = []
    for e in events[:MAX_ROWS]:
        name = html.escape(str(e.get("artist") or ""))
        url = str(e.get("ticket_url") or "")
        if url.startswith(("https://", "http://")):
            name = '<a href="%s" style="color:#6D28D9">%s</a>' % (html.escape(url, quote=True), name)
        place = ", ".join(str(e[f]) for f in ("venue", "city") if e.get(f))
        info = [place] + [str(e[f]) for f in ("price", "status") if e.get(f) and e[f] != "n.c."]
        info.append(extra(e))
        out.append('<li style="margin:0 0 10px"><b>%s</b>, %s<br><span style="color:#555">%s</span></li>' % (
            name, _day(e.get("date")), html.escape(" · ".join(i for i in info if i))))
    if len(events) > MAX_ROWS:
        out.append("<li>et %d autres dans l'app</li>" % (len(events) - MAX_ROWS))
    return '<ul style="padding-left:18px">%s</ul>' % "".join(out)


def app_url():
    domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "").strip()
    return os.environ.get("APP_URL", "").strip() or ("https://" + domain if domain else "")


def build(name, mine, close, followed):
    """(sujet, html), ou None s'il n'y a rien à dire."""
    if not (mine or close or followed):
        return None
    count = len(mine) + len(close)
    subject = ("%d nouveau%s concert%s pour toi" % (count, "x" if count > 1 else "", "s" if count > 1 else "")
               if count else "Tes prochains concerts")
    parts = ["<p>Bonjour %s,</p>" % html.escape(name)] if name else []
    for title, events, extra in (
            ("Tes artistes", mine, lambda e: str(e.get("note") or "")),
            ("Proche de tes goûts", close, lambda e: "proche de %s" % e["close_to"] if e.get("close_to") else ""),
            ("Ceux que tu suis", followed, lambda e: e["follow"])):
        if events:
            parts.append('<h3 style="margin:22px 0 8px">%s</h3>%s' % (title, _rows(events, extra)))
    link = app_url()
    where = '<a href="%s">MusicDNA</a>' % html.escape(link, quote=True) if link else "MusicDNA"
    parts.append('<p style="color:#777;font-size:13px">Pour arrêter ce mail : %s, page Concerts, '
                 'onglet Réglages.</p>' % where)
    return subject, ('<div style="font-family:Arial,sans-serif;font-size:15px;max-width:600px">%s</div>'
                     % "".join(parts))


def send(to, subject, body, idempotency_key=None):
    """Envoie, ou lève RuntimeError avec un message lisible."""
    key = os.environ.get("RESEND_API_KEY", "").strip()
    if not key:
        raise RuntimeError("RESEND_API_KEY n'est pas configurée")
    headers = {"Authorization": "Bearer " + key}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    try:
        resp = requests.post(RESEND_URL, timeout=20, headers=headers, json={
            "from": os.environ.get("RESEND_FROM", "").strip() or "MusicDNA <onboarding@resend.dev>",
            "to": [to], "subject": subject, "html": body})
    except requests.RequestException as e:
        raise RuntimeError("Resend injoignable (%s)" % type(e).__name__) from None
    if resp.status_code == 409 and idempotency_key:
        return   # déjà accepté lors d'un essai précédent
    if resp.status_code == 403:
        raise RuntimeError("Resend refuse cet envoi. Sans domaine vérifié, on ne peut écrire "
                           "qu'à l'adresse du compte Resend.")
    if resp.status_code >= 300:
        raise RuntimeError("Resend a répondu http_%d" % resp.status_code)


# ── Envoi ────────────────────────────────────────────────────────────────────

def run_for_profile(pid, to, idempotency_key=None):
    """Cherche, compose et envoie. Renvoie False s'il n'y avait rien à envoyer."""
    raw = storage.load_history(pid)
    if not raw:
        return False
    view = exclusions.apply(raw, storage.get_setting(pid, "not_me") or [])
    if view["dfm"].empty:
        return False
    result = pipeline.run_pipeline(
        view["dfm"], months_ahead=MONTHS_AHEAD,
        excluded=storage.get_setting(pid, "cr_excluded") or [],
        songkick_feed=storage.get_setting(pid, "cr_songkick") or "")
    if not result["kpis"]["sources_used"]:
        raise RuntimeError("aucune source de concerts disponible")
    # Relu après la recherche, qui peut durer plusieurs minutes. Le suivi
    # synchronisé sert au mail seulement : c'est la page qui l'enregistre, pour
    # ne pas écraser un choix fait au même moment.
    tracked = tracking.sync(storage.get_setting(pid, "cr_tracking") or {}, result)
    seen = storage.get_setting(pid, "cr_seen") or {}
    today = now_local().date().isoformat()
    mine, close, followed = pick(result, tracked, seen, today)
    mail = build("", mine, close, followed)
    if mail:
        send(to, *mail, idempotency_key=idempotency_key)
    # Un concert "vu" est un concert réellement écrit dans le mail.
    kept = {k: d for k, d in seen.items() if d >= today}
    kept.update({tracking.key(e): str(e["date"]) for e in mine[:MAX_ROWS] + close[:MAX_ROWS]})
    storage.set_setting(pid, "cr_seen", kept)
    return bool(mail)


def tick(now=None, failures=None):
    """Un passage du planificateur."""
    now = now or now_local()
    failures = {} if failures is None else failures
    for pid in storage.profile_ids():
        settings = storage.get_setting(pid, "cr_digest")
        if not is_due(settings, now):
            continue
        task = "cr_digest_sent:" + slot(now).date().isoformat()
        if failures.get((pid, task), 0) >= MAX_TRIES or not storage.claim(pid, task):
            continue
        ok = False
        try:
            run_for_profile(pid, settings["email"], idempotency_key="%s-%s" % (pid, slot(now).date()))
            ok = True
        except Exception as e:   # un profil en échec ne bloque pas les autres
            failures[(pid, task)] = failures.get((pid, task), 0) + 1
            log.warning("mail hebdo en échec : %s: %s", type(e).__name__, e)
        finally:
            storage.finish(pid, task, ok)


def _loop():
    failures = {}
    while True:
        if is_available():
            try:
                tick(failures=failures)
            except Exception:
                log.exception("planificateur du mail hebdo")
        time.sleep(CHECK_EVERY)


_thread = None
_thread_lock = threading.Lock()


def start_scheduler():
    """Appelé par serve.py et par app.py : un seul planificateur par processus."""
    global _thread
    with _thread_lock:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_loop, name="concert-digest", daemon=True)
            _thread.start()
    return _thread
