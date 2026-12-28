# MusicDNA
your stream Analysis by DhalsimStream

App perso, à partager avec des proches : goûts, évolution, podcasts, découvertes
(artistes, concerts, livres) et portrait, à partir des exports Spotify.

## Mise en ligne (Railway)

1. Ajouter un **volume** au service. Railway fournit son chemin à l'app, qui y
   range profils, historiques et caches. Sans volume, tout est perdu à chaque
   déploiement.
2. Créer tout de suite son profil : le premier est propriétaire, et trouve dans
   le menu le lien pour inviter ses proches. Les suivants ont besoin de ce lien.
   `INVITE_CODE` permet d'imposer son propre code à la place.
   Sans volume ni `INVITE_CODE`, l'app est ouverte à tous et n'enregistre rien.

| Variable | Sert à |
|---|---|
| `INVITE_CODE` | Facultatif avec un volume, impose son propre code d'invitation |
| `LASTFM_API_KEY` | Artistes à découvrir |
| `TICKETMASTER_API_KEY` | Concerts (source principale), clé gratuite sur developer.ticketmaster.com |
| `RESEND_API_KEY` | Mail hebdomadaire des concerts, clé sur resend.com |
| `RESEND_FROM` | Facultatif, expéditeur du mail. Sans domaine vérifié chez Resend, seul le titulaire du compte Resend peut recevoir le mail |
| `APP_URL` | Facultatif, lien vers l'app dans le mail (par défaut le domaine Railway) |
| `ANTHROPIC_API_KEY` | Portrait rédigé et conseils de lecture |
| `ANTHROPIC_MODEL` | Facultatif, modèle utilisé pour les livres |
| `GOOGLE_BOOKS_API_KEY` | Facultatif, plus de recherches de livres |
| `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `REDIRECT_URI` | Facultatif, Spotify en direct (5 personnes maximum) |
| `MUSICDNA_TZ` | Facultatif, fuseau horaire (`Europe/Paris` par défaut) |

## Organisation du code

- `app.py` : navigation. Une page = une ligne dans `SECTIONS`.
- `parsing.py` : lecture des exports, fichier par fichier. `storage.py` : profils et données.
- `memory.py` : rend la mémoire au système (plan gratuit : 0,5 Go).
- `exclusions.py` : filtre "Pas moi", appliqué avant toute analyse.
- `mon_evolution.py`, `decouvrir.py`, `miroir.py`, `book_match/`, `concert_radar/`.

L'archive envoyée par Spotify n'est jamais enregistrée : elle contient aussi
l'adresse, les paiements et les messages. Seul le résultat du tri est gardé.

Tests : `pip install -r requirements.txt pytest && pytest`

## Concert Radar

Page `À découvrir > Concerts` : les concerts à venir en Île-de-France, croisés
avec les écoutes. Chaque concert peut recevoir un statut (Intéressé, J'y vais,
Billet pris, Vu, Pas pour moi), gardé dans l'onglet « Mon suivi ».

### Sources

| Source | Activation | Remarque |
|---|---|---|
| Ticketmaster | `TICKETMASTER_API_KEY` | API officielle. Une recherche par semaine de calendrier autour de Paris, puis croisement local : aucun nom d'artiste n'est envoyé. |
| Songkick, calendrier personnel | Onglet Réglages de la page | Flux iCal que Songkick propose à chaque membre : dates des artistes suivis et concerts marqués. Ces derniers entrent dans le suivi sans écraser un choix fait dans l'app. |
| Bandsintown | `BANDSINTOWN_APP_ID` | Accès réservé aux artistes et à leurs représentants. Laisser vide sans accord de Bandsintown. |
| Songkick, site public | `CONCERT_RADAR_ENABLE_SONGKICK=true` | Lecture automatique des pages, que leurs conditions restreignent, et qui casse si le site change. À laisser éteint : le calendrier personnel la remplace. |

Une source en panne ne bloque pas les autres, et la page l'indique.

### Exclusions

- « Pas moi » (menu de gauche) : retire l'artiste de toute l'app.
- « Artistes à ne jamais proposer en concert » (Réglages) : seulement ici.
- « Pas pour moi » : masque un seul concert.

### Mail du jeudi

À activer par chaque personne dans Réglages. Il contient les nouveaux concerts
depuis le dernier mail et ceux qui sont suivis ; rien à dire, pas de mail.

- Envoi par l'API HTTPS de Resend, car Railway bloque le SMTP hors plan Pro.
- Le planificateur tourne dans l'app (un volume Railway n'est lisible que par un
  service). Commande de démarrage à utiliser : `python serve.py`.
- Sur le plan gratuit, l'app s'endort. `.github/workflows/reveil-mail.yml` la
  réveille le jeudi matin. GitHub coupe les tâches planifiées d'un repo public
  resté 60 jours sans activité : il suffit alors de la réactiver.
- Un seul envoi par semaine et par profil, même si les deux tournent.

### Scoring

- **Affinity score** (who counts as "my artists"):
  `log1p(total_hours) × recency_weight`, where
  `recency_weight = 0.5 + 0.5 × (hours_last_12m / total_hours)`.
  Rationale: raw total hours reward old loyalty, not current intent — an
  artist you played 169 hours of years ago and haven't touched since should
  not outrank someone you're actively listening to now. Eligible "my
  artists" = affinity rank in the top 200 AND ≥1 total hour (both
  configurable — see `concert_radar/profile.py`,
  `DEFAULT_TOP_RANK_LIMIT` / `DEFAULT_MIN_HOURS`).
- Deceased artists / ended groups are excluded from "my artists" regardless
  of hours, via a MusicBrainz life-span check (30-day cache) plus a manual
  `concert_radar/overrides.yaml` for cases MusicBrainz misses or gets wrong.
- **Similar-artist score**: `lastfm_match × parent_affinity` — a Last.fm
  match score alone doesn't account for how much you actually listen to the
  seed artist; weighting by their affinity keeps a 95%-match to an artist
  you played twice from outranking an 80%-match to your most-played artist.
- **Confidence** (why an event lands in "To verify"): homonym risk (short
  name + genre mismatch), tribute-act wording, venue name that's actually a
  production/booking company, being a support act, and artists of yours
  you listen to for under 1 hour. See
  `concert_radar/matching.py::classify_match` and
  `tests/concert_radar/test_matching.py` for the exact cases this is tuned
  against (Eve at Bataclan vs. Noname at Parc Floral, Maitre Gim's → GIMS,
  SOLEXPROD/Madoky as fake venues, Mario Canonge's 16-date residency, etc.).

### Editable config

- `concert_radar/aliases.yaml` — line-up name → canonical Spotify-history
  name (e.g. `maitre gims: gims`).
- `concert_radar/overrides.yaml` — manual touring-status overrides.
- `concert_radar/region_communes.yaml` — the commune list used to filter
  events into the target region (default Île-de-France + départements
  75/77/78/91/92/93/94/95 by postcode prefix).

### Pas encore fait

- Petites salles et festivals (New Morning, La Marbrerie, Africolor, etc.) et
  soirées DJ (Shotgun, Resident Advisor), peu présents chez Ticketmaster.
- Rayon en kilomètres : le filtre se fait par département.

### Tests

```
pip install -r requirements.txt pytest
pytest tests/concert_radar/ -v
```
Tests are all offline (MusicBrainz/Last.fm calls are mocked or bypassed via
`check_life_span=False` where the test isn't specifically about that
lookup).
