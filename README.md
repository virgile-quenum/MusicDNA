# MusicDNA
your stream Analysis by DhalsimStream

## Book Match

A module under "Beyond music" in the sidebar. No Spotify data required —
reachable immediately, independent of the zip-upload flow.

**Concept:** enter your top 5-10 favourite books (title + optional author).
The app identifies each one via the Google Books API, lets you confirm the
right match from a shortlist (rather than trusting a fuzzy auto-match —
unreliable for older, foreign, or historical titles), builds a taste
profile from the confirmed books' real metadata (categories, authors,
decades, page count, ratings), then asks an LLM to find the actual
connecting thread across your choices and recommend 6 further books that
fit it.

**Reliability rule:** every book the model recommends is re-searched
against Google Books before being shown. Anything it can't verify is
silently dropped from the UI, with the dropped count surfaced as a
transparency note. Nothing unverifiable ever reaches the screen.

### Setup

- `ANTHROPIC_API_KEY` — reused from the existing "Who You Are" feature;
  required for recommendations (without it, book identification and
  profile-building still work, only the recommendation step is disabled).
- `GOOGLE_BOOKS_API_KEY` — optional; the unauthenticated quota is enough
  for personal-scale use, the key only raises the rate limit if set.

No new dependencies: only `requests` (already in `requirements.txt`) and
the Python standard library (`sqlite3` for the on-disk 30-day metadata
cache, mirroring `concert_radar`'s cache pattern but kept self-contained
so Book Match works whether or not that branch is merged).

### Tests

```
python3 -m pytest tests/book_match/ -q
```

All tests run offline (Google Books and Anthropic calls are mocked) —
this sandbox's network egress is allowlisted and does not reach
`googleapis.com`, so live verification happens once deployed to Railway.

### Known limitations / TODO

- Recommendation quality depends on the model correctly identifying a
  real "thread" across varied/foreign titles — worth a manual QA pass
  once deployed, the same way Concert Radar needed one against a real
  Spotify export.
- No persistence of past Book Match sessions yet (profile/recommendations
  are session-only, like most other MusicDNA pages before a Spotify
  upload). 
