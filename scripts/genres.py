#!/usr/bin/env python3
"""
The genre file for the app's On Demand "Tidy View": which genres each movie and show has, for the
most watched titles on TMDB, so the app can sort a whole IPTV catalog into genres in a few seconds
instead of asking TMDB about every title.

Reads TMDB's discover lists genre by genre (most popular first, then most voted, to catch older
well-known titles too), up to TMDB's limit of 500 pages per list, and writes:

  genres/tmdb.tsv.gz   one line per title:  kind  tmdb id  year  genre ids  title  [original title]
                       kind is m (movie) or s (series); genre ids are TMDB's, comma separated.
  genres/index.json    {"v": 1, "made": <unix seconds>, "movies": n, "series": n}

Needs TMDB_KEY (a TMDB v3 API key). Standard library only.
"""
import concurrent.futures
import gzip
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

KEY = os.environ.get("TMDB_KEY", "").strip()
API = "https://api.themoviedb.org/3/"
PAGES = int(os.environ.get("GENRE_PAGES", "500"))
WORKERS = 8
OUT = "genres"

MOVIE_GENRES = [28, 12, 16, 35, 80, 99, 18, 10751, 14, 36, 27, 10402, 9648, 10749, 878, 53, 10752, 37]
TV_GENRES = [10759, 16, 35, 80, 99, 18, 10751, 10762, 9648, 10764, 10765, 10767, 10768, 37, 10766]
SORTS = ["popularity.desc", "vote_count.desc"]

_pace = threading.Lock()
_last = [0.0]


def get(path, params):
    """One TMDB request (about 35 a second across all threads), retried on errors and 429s."""
    q = dict(params)
    q["api_key"] = KEY
    url = API + path + "?" + urllib.parse.urlencode(q)
    for attempt in range(6):
        with _pace:
            wait = _last[0] + 1 / 35 - time.time()
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(e.headers.get("Retry-After") or 2))
                continue
            if e.code in (400, 404, 422):
                return None
            time.sleep(1 + attempt)
        except Exception:
            time.sleep(1 + attempt)
    return None


def year_of(date):
    try:
        y = int((date or "")[:4])
        return y if y > 1800 else ""
    except ValueError:
        return ""


def clean(text):
    return " ".join((text or "").replace("\t", " ").split())


def read_list(kind, genre, sort, found):
    """Every page of one discover list, into found[id]."""
    path = "discover/movie" if kind == "m" else "discover/tv"
    page, last = 1, PAGES
    while page <= last:
        data = get(path, {"with_genres": genre, "sort_by": sort, "page": page, "include_adult": "false"})
        if not data:
            break
        last = min(PAGES, int(data.get("total_pages") or 0))
        results = data.get("results") or []
        if not results:
            break
        for r in results:
            title = clean(r.get("title") or r.get("name"))
            if not title:
                continue
            original = clean(r.get("original_title") or r.get("original_name"))
            found[r["id"]] = (
                year_of(r.get("release_date") or r.get("first_air_date")),
                ",".join(str(g) for g in (r.get("genre_ids") or [])),
                title,
                original if original and original != title else "",
            )
        page += 1


def main():
    if not KEY:
        print("::error::Add the TMDB_KEY secret (a TMDB API key) first.")
        sys.exit(1)
    found = {"m": {}, "s": {}}
    lists = [(k, g, s) for k, genres in (("m", MOVIE_GENRES), ("s", TV_GENRES)) for g in genres for s in SORTS]
    started = time.time()
    # Each list goes into its own dict, merged at the end (no shared writes between threads).
    parts = []
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        jobs = []
        for k, g, s in lists:
            part = {}
            parts.append((k, part))
            jobs.append(pool.submit(read_list, k, g, s, part))
        for j in concurrent.futures.as_completed(jobs):
            j.result()
    for k, part in parts:
        found[k].update(part)
    movies, series = len(found["m"]), len(found["s"])
    print(f"Read {len(lists)} lists in {int(time.time() - started)} s: {movies:,} movies, {series:,} series.")
    if movies < 20000 or series < 5000:
        print("::error::Far fewer titles than expected (TMDB didn't answer?): nothing written.")
        sys.exit(1)
    os.makedirs(OUT, exist_ok=True)
    with gzip.open(os.path.join(OUT, "tmdb.tsv.gz"), "wt", encoding="utf-8", compresslevel=9) as f:
        for k in ("m", "s"):
            for tid in sorted(found[k]):
                y, g, t, o = found[k][tid]
                f.write(f"{k}\t{tid}\t{y}\t{g}\t{t}" + (f"\t{o}" if o else "") + "\n")
    with open(os.path.join(OUT, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"v": 1, "made": int(time.time()), "movies": movies, "series": series}, f)
    size = os.path.getsize(os.path.join(OUT, "tmdb.tsv.gz"))
    print(f"Wrote genres/tmdb.tsv.gz ({size / 1e6:.1f} MB).")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as s:
            s.write(f"### Genre file\n\n{movies:,} movies and {series:,} series ({size / 1e6:.1f} MB).\n")


if __name__ == "__main__":
    main()
