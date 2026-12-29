#!/usr/bin/env python3
"""
Every sport the Nuvio + IPTV Sports page gets from TheSportsDB, from one list: leagues.txt.
Add a line there to add a league; nothing else needs changing. The app only ever reads the files
this writes, so the TheSportsDB key stays in this repo's secrets.

Three modes:
  python scripts/sportsdb.py           Full: every league's season (games or events, teams,
                                       table). Run once a day.
  python scripts/sportsdb.py --scores  Scores: today's games, for leagues with a game on now.
                                       Run every 5 minutes.
  python scripts/sportsdb.py --check   Reads everything a full run would, reports, writes nothing.

Files (written only when something changed):
  sportsdb/index.json        Every league: name, sport, where it's shown, how guides name it,
                             teams (team sports), and which of the app's leagues it fills (app=).
  sportsdb/<league id>.json  Its games (team sports) or events (racing, fighting...), from a few
                             weeks back to the end of the season, and its table when there is one.
  sportsdb/colors.json       Team colours for every team-sport league in the list (each league
                             re-read once a week), so the app never has to guess them.

Settings: only the TSDB_KEY secret (your paid TheSportsDB key).

Only the Python standard library is used.
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import zuffa
import channels

KEY = (os.environ.get("TSDB_KEY") or "").strip() or "123"
FREE = KEY == "123"
BASE = "https://www.thesportsdb.com/api/v1/json/%s/" % KEY
V2 = "https://www.thesportsdb.com/api/v2/json/"
LIST_FILE = "leagues.txt"
OUT_DIR = "sportsdb"
CHECK = "--check" in sys.argv
GAP = [0.7 if not FREE else 3.5]
BUDGET_SECONDS = 15 * 60
STARTED = time.time()
EVERYWHERE = ["US", "UK", "IE", "CA", "AU", "OTHER"]
TEAM_DAYS_BACK = 45
EVENT_DAYS_BACK = 7
DAYS_AHEAD_MAX = 200

# TheSportsDB's sport -> the app's sport, and a game's or session's usual length.
SPORTS = {
    "soccer": ("FOOTBALL", 115), "motorsport": ("RACING", 150), "fighting": ("FIGHTING", 240),
    "rugby": ("RUGBY", 110), "cricket": ("CRICKET", 420), "ice hockey": ("HOCKEY", 150),
    "netball": ("NETBALL", 90), "gaelic": ("GAELIC", 100), "darts": ("DARTS", 300),
    "snooker": ("SNOOKER", 300), "golf": ("GOLF", 360), "tennis": ("TENNIS", 600),
    "basketball": ("BASKETBALL", 150), "american football": ("AMERICAN_FOOTBALL", 200),
    "baseball": ("BASEBALL", 180), "australian football": ("AUSSIE_RULES", 150),
    "volleyball": ("VOLLEYBALL", 120), "cycling": ("OTHER", 300), "lacrosse": ("LACROSSE", 120),
    # Handball: two 30-minute halves, a 10-15 minute break and time-outs; about 1 h 40 on TV.
    "handball": ("HANDBALL", 100),
}
APP_SPORTS = {v[0] for v in SPORTS.values()} | {"WRESTLING", "OTHER"}
# Lists searched when a league is given by name and TheSportsDB's search doesn't find it.
SEARCH_SPORTS = ["Motorsport", "Fighting", "Rugby", "Cricket", "Ice Hockey", "Netball", "Darts", "Snooker",
                 "Golf", "Tennis", "Cycling", "Handball", "Basketball", "American Football", "Baseball", "Australian Football", "Soccer"]

_last = [0.0]


def log(msg):
    print(msg, flush=True)


def time_left():
    return BUDGET_SECONDS - (time.time() - STARTED)


def get(path, v2=False, quiet404=False):
    """One request, spaced out and retried. None on failure. The key never appears in output."""
    url = (V2 + path) if v2 else BASE + path
    headers = {"User-Agent": "nuvio-data/2.0 (GitHub Actions)"}
    if v2:
        headers["X-API-KEY"] = KEY
    for attempt in range(4):
        wait = GAP[0] - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                body = r.read().decode("utf-8").strip()
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as e:
            if e.code == 429:
                GAP[0] = min(GAP[0] + 1.5, 8.0)
                log("  rate limited: waiting a minute")
                time.sleep(65)
                continue
            if e.code >= 500:
                time.sleep(10)
                continue
            if not (quiet404 and e.code == 404):
                log("  %s: HTTP %s" % (path.split("?")[0], e.code))
            return None
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            log("  %s: %s" % (path.split("?")[0], type(e).__name__))
            time.sleep(5)
    return None


def rows_of(data, *keys):
    for k in keys:
        v = (data or {}).get(k)
        if v:
            return v
    return []


# ------------------------------------------------------------------ leagues.txt

def split_list(s):
    return [p.strip() for p in (s or "").split(",") if p.strip()]


def parse_list(path):
    """leagues.txt -> [{"line", "id" or "name" or "group", options...}]."""
    out = []
    with open(path, encoding="utf-8") as f:
        for n, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("|")]
            head, opts = parts[0], parts[1:]
            item = {"line": n, "text": line}
            m = re.match(r"^([^/:]+)/([^:]+):(.+)$", head)
            if m:
                item["group"] = {"countries": split_list(m.group(1)), "sport": m.group(2).strip(), "words": split_list(m.group(3))}
            elif head.isdigit():
                item["id"] = head
            else:
                item["name"] = head
            for o in opts:
                if "=" in o:
                    k, v = o.split("=", 1)
                    item[k.strip().lower()] = v.strip()
                elif o:
                    item[o.strip().lower()] = True
            out.append(item)
    return out


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


_league_lists = {}


def league_list(sport=None, country=None):
    key = (sport, country)
    if key not in _league_lists:
        if sport is None and country is None:
            data = get("all_leagues.php") or {}
        else:
            q = []
            if country:
                q.append("c=%s" % urllib.parse.quote(country))
            if sport:
                q.append("s=%s" % urllib.parse.quote(sport))
            data = get("search_all_leagues.php?%s" % "&".join(q)) or {}
        _league_lists[key] = rows_of(data, "countries", "leagues")
    return _league_lists[key]


def names_of(row):
    return [row.get("strLeague") or ""] + split_list(row.get("strLeagueAlternate"))


def find_by_name(name):
    """(id, row, note). Exact name first, then every word of it in one league's name."""
    want = norm(name)
    pools = [league_list()]
    data = get("search/league/%s" % urllib.parse.quote(name), v2=True, quiet404=True)
    if data:
        pools.insert(0, rows_of(data, "search", "leagues"))
    for p in pools:
        for r in p:
            if any(norm(n) == want for n in names_of(r)):
                return str(r.get("idLeague")), r, None
    words = want.split()
    candidates = {}
    for sport in SEARCH_SPORTS:
        if time_left() < 60:
            break
        for r in league_list(sport):
            if any(norm(n) == want for n in names_of(r)):
                return str(r.get("idLeague")), r, None
            if all(w in norm(" ".join(names_of(r))).split() for w in words):
                candidates[str(r.get("idLeague"))] = r
        if candidates:
            break
    if len(candidates) == 1:
        lid, r = next(iter(candidates.items()))
        return lid, r, None
    if candidates:
        # The closest: the fewest other words ("FIA", "Championship" and the like don't count).
        filler = {"fia", "fim", "championship", "championships", "world", "series", "the", "of", "cup"}

        def extra(kv):
            nm = norm(kv[1].get("strLeague")).split()
            return (sum(1 for w in nm if w not in words and w not in filler), len(nm))
        lid, r = min(candidates.items(), key=extra)
        others = ", ".join("%s (%s)" % (v.get("strLeague"), k) for k, v in list(candidates.items())[:6] if k != lid)
        return lid, r, "picked the closest; others: %s" % others
    return None, None, "not found on TheSportsDB"


def resolve(items, summary):
    """Every line -> [(league id, item)] (a group line can give several)."""
    out = []
    seen = set()
    notes = []
    for it in items:
        found = []
        if "id" in it:
            found = [(it["id"], None)]
            notes.append("- line %d **%s**: by id" % (it["line"], it["id"]))
        elif "name" in it:
            lid, row, note = find_by_name(it["name"])
            if lid:
                found = [(lid, row)]
            notes.append("- line %d **%s**: %s" % (it["line"], it["name"], (
                "%s (%s)%s" % ((row or {}).get("strLeague") or it["name"], lid, ("; " + note) if note else "")) if lid else note))
        else:
            g = it["group"]
            skip = [norm(s) for s in split_list(it.get("skip"))]
            not_ids = set(split_list(it.get("not")))
            words = [norm(w) for w in g["words"]]
            for country in g["countries"]:
                for r in league_list(g["sport"], country):
                    nm = norm(r.get("strLeague"))
                    if any(w and (" " + w + " ") in (" " + nm + " ") or (len(w) > 4 and w in nm) for w in words) and \
                            not any(s and s in nm for s in skip) and str(r.get("idLeague")) not in not_ids:
                        found.append((str(r.get("idLeague")), r))
            notes.append("- line %d **%s**: %s" % (it["line"], it["text"].split("|")[0].strip(), ", ".join(
                "%s (%s)" % (r.get("strLeague"), lid) for lid, r in found) or "nothing matched"))
        for lid, row in found:
            if lid and lid not in seen:
                seen.add(lid)
                out.append((lid, it))
    summary += ["", "<details><summary>What each line of leagues.txt found</summary>", ""] + notes + ["", "</details>"]
    return out


# ------------------------------------------------------------------ games and events

FINISHED = {"ft", "aot", "aet", "pen", "match finished", "after pen.", "after extra time", "finished", "ap", "fin"}
OVERTIME = {"aot", "aet", "ap", "pen", "after extra time", "after pen."}
OFF = {"pst", "postponed", "canc", "cancelled", "canceled", "abd", "abandoned", "susp", "suspended", "awd", "wo"}
LIVE = {"1h", "2h", "ht", "et", "bt", "p", "live", "in play", "first half", "second half", "half time", "break time", "int"}


def to_int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def start_of(e):
    stamp = (e.get("strTimestamp") or "").strip()
    date = (e.get("dateEvent") or "").strip()
    tm = (e.get("strTime") or "").strip()
    if stamp:
        s, has_time = stamp.replace(" ", "T")[:19], True
    elif date and tm and tm[:5] != "00:00":
        s, has_time = "%sT%s" % (date, tm[:8]), True
    elif date:
        s, has_time = "%sT00:00:00" % date, False
    else:
        return None, False
    if len(s) == 16:
        s += ":00"
    try:
        return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S"), has_time
    except ValueError:
        return None, False


def state_of(status, hs, as_, start, now, minutes):
    st = (status or "").strip().lower()
    if st in OFF:
        return "off"
    if st in FINISHED:
        return "post"
    if st in LIVE or re.match(r"^\d{1,3}('|\+)", st):
        return "in"
    if hs is not None and as_ is not None and start is not None:
        return "post" if now - start > dt.timedelta(minutes=minutes + 20) else "in"
    return "pre"


def about(text):
    t = " ".join((text or "").split())
    if len(t) < 20:
        return None
    if len(t) <= 400:
        return t
    cut = t[:400]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:end + 1] if end > 120 else cut.rstrip() + "…"


def team_event(e, now, minutes):
    home, away = (e.get("strHomeTeam") or "").strip(), (e.get("strAwayTeam") or "").strip()
    if not home or not away:
        return None
    start, has_time = start_of(e)
    if start is None:
        return None
    hs, as_ = to_int(e.get("intHomeScore")), to_int(e.get("intAwayScore"))
    status = (e.get("strStatus") or "").strip()
    state = state_of(status, hs, as_, start, now, minutes)
    out = {
        "id": str(e.get("idEvent") or ""),
        "home": home, "homeId": str(e.get("idHomeTeam") or home),
        "away": away, "awayId": str(e.get("idAwayTeam") or away),
        "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "hasTime": has_time, "state": state,
    }
    if state in ("in", "post") and hs is not None and as_ is not None:
        out["hs"], out["as"] = hs, as_
    progress = (e.get("strProgress") or "").strip()
    if state == "in":
        out["status"] = (progress + "'") if progress.isdigit() else (status.upper() if status else "LIVE")
    elif state == "off":
        out["status"] = "Postponed" if status.lower().startswith("p") else (status or "Off")
    if state == "post" and status.lower() in OVERTIME:
        out["ot"] = True
    rnd = to_int(e.get("intRound"))
    if rnd:
        out["round"] = rnd
    venue = (e.get("strVenue") or "").strip()
    if venue:
        out["venue"] = venue
    return out if out["id"] else None


def team_label(item, name):
    """A team's name as guides write it: "Canada U20 Ice Hockey" with drop=U20 Ice Hockey -> "Canada"."""
    n = (name or "").strip()
    drop = item.get("drop")
    if isinstance(drop, str) and n.lower().endswith(" " + drop.lower()):
        n = n[:-len(drop)].strip()
    for pair in split_list(item.get("rename")):
        a, _, b = pair.partition(">")
        if b.strip() and a.strip().lower() == n.lower():
            return b.strip()
    return n


def with_labels(item, ev):
    if ev and "home" in ev:
        ev["home"], ev["away"] = team_label(item, ev["home"]), team_label(item, ev["away"])
    return ev


GROUP_ROUNDS = 20            # TheSportsDB numbers knockout rounds higher (125, 150, 200...)


def group_table(events, first):
    """
    A tournament's group tables worked out from its own results (tables line of leagues.txt), for
    when TheSportsDB has none. Teams that meet in the group rounds are one group; [first] names a
    team from Group A, B... in order. Ice hockey points: 3 a win, 2 in overtime, 1 for losing there.
    """
    games = [e for e in events if 0 < (e.get("round") or 0) <= GROUP_ROUNDS and e.get("state") != "off"]
    names, group = {}, {}
    for e in games:
        for k in ("home", "away"):
            names[e[k + "Id"]] = e[k]
            group.setdefault(e[k + "Id"], {e[k + "Id"]})
        a, b = group[e["homeId"]], group[e["awayId"]]
        if a is not b:
            a |= b
            for t in b:
                group[t] = a
    groups = []
    for g in group.values():
        if not any(g is x for x in groups):
            groups.append(g)
    if not groups or any(len(g) < 3 for g in groups):
        return []
    order = [next((g for g in groups if any(names[t].lower() == f.lower() for t in g)), None) for f in first]
    known = len(order) == len(groups) and all(g is not None for g in order) and len({id(g) for g in order}) == len(groups)
    if known:
        groups = order
    done = [e for e in games if e.get("state") == "post" and e.get("hs") is not None and e.get("as") is not None]

    def tally(team, among):
        t = {"p": 0, "w": 0, "l": 0, "gd": 0, "gf": 0, "pts": 0}
        for e in done:
            if team == e["homeId"] and e["awayId"] in among:
                f, a = e["hs"], e["as"]
            elif team == e["awayId"] and e["homeId"] in among:
                f, a = e["as"], e["hs"]
            else:
                continue
            t["p"] += 1
            t["w"] += f > a
            t["l"] += f < a
            t["gd"] += f - a
            t["gf"] += f
            t["pts"] += ((2 if e.get("ot") else 3) if f > a else (1 if e.get("ot") else 0))
        return t

    out = []
    for i, g in enumerate(groups):
        full = {t: tally(t, g) for t in g}

        def key(t):
            tied = {x for x in g if full[x]["pts"] == full[t]["pts"]}
            h = tally(t, tied)
            return (-full[t]["pts"], -h["pts"], -h["gd"], -full[t]["gd"], -full[t]["gf"], names[t].lower())
        for pos, t in enumerate(sorted(g, key=key), 1):
            f = full[t]
            out.append({"pos": pos, "id": t, "name": names[t], "p": f["p"], "w": f["w"], "l": f["l"],
                        "gd": f["gd"], "pts": f["pts"], "group": chr(65 + i) if known else str(i + 1)})
    return out


def best_table(item, events, rows):
    """TheSportsDB's table, unless ours (tables=) knows of more games played."""
    if not isinstance(item.get("tables"), str):
        return rows
    ours = group_table(events, split_list(item["tables"]))

    def played(t):
        return sum(x.get("p") or 0 for x in t)
    if rows and len(rows) >= len(ours) and all(x.get("group") for x in rows) and played(rows) >= played(ours):
        return rows
    return ours or rows


def named_event(e, now, minutes, races=False):
    """
    A race session, a fight card, a wrestling show: a name, not two teams. [races] (winter sports):
    midnight means no start time is known yet, and the place is added to names that leave it out.
    """
    if (e.get("strStatus") or "").strip().lower() in OFF:
        return None
    name = (e.get("strEvent") or "").strip()
    start, has_time = start_of(e)
    if not name or start is None:
        return None
    if races:
        if (start.hour, start.minute) == (0, 0):
            has_time = False
        place = (e.get("strCity") or e.get("strVenue") or "").strip()
        if place and " at " not in name and norm(place) not in norm(name):
            name = "%s at %s" % (name, place)
    out = {"id": str(e.get("idEvent") or "%s:%s" % (name, start.isoformat())), "name": name,
           "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "hasTime": has_time}
    for k, f in (("venue", "strVenue"), ("city", "strCity"), ("country", "strCountry")):
        v = (e.get(f) or "").strip()
        if v:
            out[k] = v
    a = about(e.get("strDescriptionEN"))
    if a:
        out["about"] = a
    rnd = to_int(e.get("intRound"))
    if rnd:
        out["round"] = rnd
    return out


def season_events(lid, info, today, races=False):
    """
    The current season's events (with TheSportsDB's season names tried in every form). [races]: a
    winter still labelled "2026" when it's over is followed by "2026-2027", not "2027".
    """
    season = (info.get("strCurrentSeason") or "").strip()
    tried = []
    y = today.year
    for s in [season, str(y), "%d-%d" % (y, y + 1), "%d-%d" % (y - 1, y), str(y + 1)]:
        if not s or s in tried:
            continue
        tried.append(s)
        rows = rows_of(get("eventsseason.php?id=%s&s=%s" % (lid, urllib.parse.quote(s))), "events")
        if rows:
            # A season that's over: the next one too, when it's already listed.
            more = []
            m = re.match(r"^(\d{4})(?:-(\d{4}))?$", s)
            if m and max((r.get("dateEvent") or "") for r in rows) < today.isoformat():
                a = int(m.group(1)) + 1
                nxt = "%d-%d" % (a, int(m.group(2)) + 1) if m.group(2) else str(a)
                if races and not m.group(2):
                    nxt = "%d-%d" % (a - 1, a)
                more = rows_of(get("eventsseason.php?id=%s&s=%s" % (lid, urllib.parse.quote(nxt))), "events")
                if more:
                    s = nxt
            return rows + more, s
    rows = rows_of(get("eventspastleague.php?id=%s" % lid), "events") + rows_of(get("eventsnextleague.php?id=%s" % lid), "events")
    return rows, season or str(y)


def read_table(lid, season, use_logos):
    rows = rows_of(get("lookuptable.php?l=%s&s=%s" % (lid, urllib.parse.quote(season)), quiet404=True), "table")
    out = []
    for r in rows:
        tid = str(r.get("idTeam") or "").strip()
        name = (r.get("strTeam") or "").strip()
        if not tid or not name:
            continue
        row = {"pos": to_int(r.get("intRank")) or len(out) + 1, "id": tid, "name": name,
               "p": to_int(r.get("intPlayed")), "w": to_int(r.get("intWin")), "d": to_int(r.get("intDraw")),
               "l": to_int(r.get("intLoss")), "gd": to_int(r.get("intGoalDifference")), "pts": to_int(r.get("intPoints"))}
        form = re.sub(r"[^WDLwdl]", "", r.get("strForm") or "").upper()
        if form:
            row["form"] = form[-5:]
        note = (r.get("strDescription") or "").strip()
        if note:
            row["note"] = note
        group = (r.get("strGroup") or "").strip()
        if group:
            row["group"] = re.sub(r"^group\s+", "", group, flags=re.I)
        badge = (r.get("strBadge") or "").strip()
        if use_logos and badge.startswith("https://"):
            row["badge"] = badge
        out.append({k: v for k, v in row.items() if v is not None})
    return sorted(out, key=lambda x: x["pos"])


def team_rows(lid, league_name):
    data = get("list/teams/%s" % lid, v2=True, quiet404=True) or {}
    rows = rows_of(data, "list", "teams")
    if not rows:
        rows = rows_of(get("search_all_teams.php?l=%s" % urllib.parse.quote(league_name), quiet404=True), "teams")
    return rows


BRAND_DROP = {"mens", "men", "womens", "women", "wrestling", "tag", "team", "division", "brand", "the"}


def brands_of(lid, info):
    """Wrestling: a promotion's shows (NXT, Raw...) and their logos, from its teams."""
    league_words = {w.lower() for w in (info.get("strLeague") or "").split()}
    best = {}
    for t in team_rows(lid, info.get("strLeague") or ""):
        badge = (t.get("strBadge") or t.get("strTeamBadge") or "").strip()
        name = (t.get("strTeam") or "").strip()
        if not badge.startswith("https://") or not name:
            continue
        words = [w for w in name.lower().replace("'", "").split() if w not in BRAND_DROP and w not in league_words]
        if not words:
            continue
        womens = "women" in name.lower()
        if words[0] not in best or (best[words[0]][0] and not womens):
            best[words[0]] = (womens, {"word": words[0], "name": name, "badge": badge})
    return [v[1] for _, v in sorted(best.items())]


def short_name(name):
    n = re.sub(r"^English\s+", "", name or "", flags=re.I)
    if re.search(r"national league", n, re.I):
        rest = re.sub(r"national league", "", n, flags=re.I).strip()
        return ("NL " + rest[:1].upper()).strip() if rest else "NL"
    words = [w for w in re.split(r"[\s\-]+", n) if w and w.lower() not in ("league", "division", "football", "the", "of", "championship", "fia", "world")]
    if len(words) == 1:
        return words[0][:7].upper()
    return "".join(w[0].upper() for w in words)[:5] or n[:5].upper()


def clean_name(name):
    return re.sub(r"^English\s+", "", (name or "").strip(), flags=re.I)


def app_sport(item, info):
    s = (item.get("sport") or "").strip().upper().replace(" ", "_")
    if s in APP_SPORTS:
        return s
    app = item.get("app") or ""
    if app in ("guide/wwe", "guide/aew", "guide/wrestling") or "wrestl" in (info.get("strLeague") or "").lower():
        return "WRESTLING"
    if app == "guide/boxing":
        return "FIGHTING"
    if app == "guide/motogp":
        return "RACING"
    return SPORTS.get((info.get("strSport") or "").strip().lower(), ("OTHER", 150))[0]


def full_run():
    summary = ["## " + ("Check: TheSportsDB data (nothing written)" if CHECK else "Sports from TheSportsDB (full)"), ""]
    if FREE:
        summary.append("No TSDB_KEY secret: the free key can't read whole seasons, so nothing was done.")
        return summary
    if not os.path.exists(LIST_FILE):
        summary.append("No leagues.txt: upload nuvio-data.zip first.")
        return summary
    now = dt.datetime.utcnow()
    today = now.date()
    leagues = resolve(parse_list(LIST_FILE), summary)
    log("Leagues: %s" % ", ".join(lid for lid, _ in leagues))
    os.makedirs(OUT_DIR, exist_ok=True)
    index, table = [], []
    for lid, item in leagues:
        if time_left() < 90:
            table.append("| %s | | | | | | out of time: kept from last run |" % lid)
            old = old_index_entry(lid)
            if old:
                index.append(old)
            continue
        info = (rows_of(get("lookupleague.php?id=%s" % lid), "leagues") or [{}])[0] or {}
        listed = clean_name(info.get("strLeague") or item.get("name") or lid)
        name = item.get("title") or listed
        sport = app_sport(item, info)
        minutes = to_int(item.get("minutes")) or SPORTS.get((info.get("strSport") or "").strip().lower(), ("", 150))[1]
        log("Reading %s (%s)..." % (name, lid))
        races = bool(item.get("races"))
        rows, season = season_events(lid, info, today, races)
        teams_kind = sum(1 for e in rows if e.get("strHomeTeam") and e.get("strAwayTeam")) * 2 > len(rows) if rows else False
        keep_from = (now - dt.timedelta(days=TEAM_DAYS_BACK if teams_kind else EVENT_DAYS_BACK)).strftime("%Y-%m-%d")
        keep_to = (now + dt.timedelta(days=DAYS_AHEAD_MAX)).strftime("%Y-%m-%d")
        events = {}
        for e in rows:
            ev = with_labels(item, team_event(e, now, minutes)) if teams_kind else named_event(e, now, minutes, races)
            if ev and keep_from <= ev["start"][:10] <= keep_to:
                events[ev["id"]] = ev
        events = sorted(events.values(), key=lambda x: (x["start"], x.get("home") or x.get("name")))
        if not teams_kind:
            # The same show listed twice a day apart (TheSportsDB does this): once.
            seen, unique = {}, []
            for ev in events:
                # Races: the same discipline again the next day is another race.
                k = norm(ev["name"]) + (ev["start"][:10] if races else "")
                when = dt.datetime.strptime(ev["start"], "%Y-%m-%dT%H:%M:%SZ")
                if k in seen and when - seen[k][0] <= dt.timedelta(days=2):
                    first = seen[k][1]
                    if ev["hasTime"] and not first["hasTime"]:
                        # Keep the copy with a time on it.
                        both = dict(first, **ev)
                        unique[unique.index(first)] = both
                        seen[k] = (when, both)
                    continue
                seen[k] = (when, ev)
                unique.append(ev)
            events = unique
        if item.get("app") == "guide/boxing":
            # Zuffa Boxing's cards, which TheSportsDB lists late and without their fights.
            try:
                with open(os.path.join(OUT_DIR, "%s.json" % lid), encoding="utf-8") as f:
                    old_events = json.load(f).get("events") or []
            except (OSError, ValueError):
                old_events = []
            events, zuffa_note = zuffa.merge(events, today, keep_from[:10], keep_to[:10], old_events, log)
            summary.append("Zuffa Boxing (from Wikipedia): %s." % zuffa_note)
        use_logos = bool(item.get("logos"))
        teams = {}
        badges = {}
        if teams_kind:
            for ev in events:
                teams[ev["homeId"]] = ev["home"]
                teams[ev["awayId"]] = ev["away"]
            if use_logos:
                for t in team_rows(lid, info.get("strLeague") or name):
                    b = (t.get("strBadge") or t.get("strTeamBadge") or "").strip()
                    if b.startswith("https://") and t.get("idTeam"):
                        badges[str(t["idTeam"])] = b
        upcoming = sum(1 for e in events if e.get("state", "pre") == "pre" and (
            e["start"] >= now.strftime("%Y-%m-%dT%H:%M:%SZ") if e["hasTime"] else e["start"][:10] >= today.isoformat()))
        table_rows = read_table(lid, season, use_logos) if teams_kind and events else []
        for t in table_rows:
            t["name"] = team_label(item, t["name"])
        if teams_kind:
            table_rows = best_table(item, events, table_rows)
        verdict = "good" if upcoming else ("no events: left out" if not events else "nothing coming up (off season?)")
        table.append("| %s | %s | %s | %s | %s | %d | %d | %s |" % (
            name, sport.title().replace("_", " "), lid, "games" if teams_kind else "events", season, len(events), upcoming, verdict))
        if not events or CHECK:
            continue
        data = {"league": lid, "season": season, "events": events}
        if table_rows:
            data["table"] = table_rows
        write_if_changed(os.path.join(OUT_DIR, "%s.json" % lid), data)
        regions = item.get("regions")
        regions = EVERYWHERE if (regions or "").strip().lower() == "everywhere" else split_list(regions)
        words = [w for w in [name, listed] + split_list(info.get("strLeagueAlternate")) + split_list(item.get("words")) if w]
        entry = {
            "id": lid, "name": name, "short": item.get("short") or short_name(name), "season": season,
            "sport": sport, "kind": "teams" if teams_kind else "event", "regions": regions,
            "words": list(dict.fromkeys(words)), "minutes": minutes,
            "tsdbSport": (info.get("strSport") or "").strip(),
            "games": len(events), "upcoming": upcoming,
        }
        badge = (info.get("strBadge") or "").strip()
        if use_logos and badge.startswith("https://"):
            entry["badge"] = badge
        if item.get("app"):
            entry["app"] = item["app"]
        if item.get("brands") and use_logos:
            entry["brands"] = brands_of(lid, info)
        if teams_kind:
            entry["teams"] = [dict({"id": tid, "name": tn}, **({"badge": badges[tid]} if tid in badges else {}))
                              for tid, tn in sorted(teams.items(), key=lambda kv: kv[1].lower())]
        index.append(entry)
    summary += ["| League | Sport | Id | Kind | Season | Kept | Coming up | Verdict |", "|---|---|---|---|---|---|---|---|"] + table
    if CHECK:
        summary += ["", "Check only: nothing was written."]
    elif index:
        write_if_changed(os.path.join(OUT_DIR, "index.json"), {"source": "TheSportsDB (thesportsdb.com)", "format": 2, "leagues": index})
        # Files of leagues no longer in the list go.
        keep = {"index.json", COLORS_FILE} | {"%s.json" % e["id"] for e in index}
        for f in os.listdir(OUT_DIR):
            if f.endswith(".json") and f not in keep:
                os.remove(os.path.join(OUT_DIR, f))
    else:
        summary += ["", "No leagues found, so nothing was changed."]
    return summary


def old_index_entry(lid):
    try:
        with open(os.path.join(OUT_DIR, "index.json"), encoding="utf-8") as f:
            for e in json.load(f).get("leagues") or []:
                if e.get("id") == lid:
                    return e
    except (OSError, ValueError):
        pass
    return None


# ------------------------------------------------------------------ scores run

OFTEN_MINUTES = 60           # how old a league marked "often" gets before its games are read again


def often_items():
    try:
        return {it["id"]: it for it in parse_list(LIST_FILE) if it.get("often") and it.get("id")}
    except OSError:
        return {}


def read_again(item, data, now, minutes):
    """
    A tournament whose later games are only listed once the teams are known ("often"): its season
    again, about once an hour while it's on. True when the file has to be written.
    """
    near = [(now + dt.timedelta(days=d)).strftime("%Y-%m-%d") for d in (-4, 2)]
    evs = data.get("events") or []
    if not any(near[0] <= (e.get("start") or "")[:10] <= near[1] for e in evs):
        return False
    try:
        if now - dt.datetime.strptime(data.get("read") or "", "%Y-%m-%dT%H:%M:%SZ") < dt.timedelta(minutes=OFTEN_MINUTES):
            return False
    except ValueError:
        pass
    season = data.get("season") or ""
    rows = rows_of(get("eventsseason.php?id=%s&s=%s" % (item["id"], urllib.parse.quote(season))), "events")
    if not rows:
        return False
    keep_from = (now - dt.timedelta(days=TEAM_DAYS_BACK)).strftime("%Y-%m-%d")
    have = {e["id"]: e for e in evs}
    for r in rows:
        ev = with_labels(item, team_event(r, now, minutes))
        if not ev or ev["start"][:10] < keep_from:
            continue
        old = have.get(ev["id"])
        # The live feed can be ahead of the season list: never back from a score to "not started".
        if old and ev["state"] == "pre" and old.get("state") in ("in", "post"):
            continue
        have[ev["id"]] = ev
    data["events"] = sorted(have.values(), key=lambda x: (x["start"], x["home"]))
    data["read"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    return True

def scores_run():
    summary = ["## Sports scores", ""]
    if FREE:
        summary.append("No TSDB_KEY secret: skipped.")
        return summary
    path = os.path.join(OUT_DIR, "index.json")
    if not os.path.exists(path):
        summary.append("No sportsdb/index.json yet: run the full update first.")
        return summary
    with open(path, encoding="utf-8") as f:
        index = json.load(f)
    now = dt.datetime.utcnow()
    files, busy, length, sport_of = {}, [], {}, {}
    often = often_items()
    for lg in index.get("leagues") or []:
        if lg.get("kind") != "teams":
            continue
        p = os.path.join(OUT_DIR, "%s.json" % lg["id"])
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        files[lg["id"]] = (p, data)
        length[lg["id"]] = lg.get("minutes", 115)
        item = often.get(lg["id"])
        if item and read_again(item, data, now, length[lg["id"]]):
            data["table"] = best_table(item, data["events"], data.get("table") or [])
            write_if_changed(p, data)
        sport_of[lg["id"]] = (lg.get("tsdbSport") or "soccer").lower().replace(" ", "_")
        for ev in data.get("events") or []:
            try:
                start = dt.datetime.strptime(ev["start"], "%Y-%m-%dT%H:%M:%SZ")
            except (KeyError, ValueError):
                continue
            if ev.get("state") == "in" or (ev.get("state") == "pre" and
                                          start - dt.timedelta(minutes=20) <= now <= start + dt.timedelta(minutes=length[lg["id"]] + 60)):
                busy.append(lg["id"])
                break
    if not busy:
        summary.append("No games on right now.")
        log(summary[-1])
        return summary
    log("Games on in: %s" % ", ".join(busy))
    updates = {}
    days = {now.strftime("%Y-%m-%d")}
    if now.hour < 3:
        days.add((now - dt.timedelta(days=1)).strftime("%Y-%m-%d"))
    for lid in busy:
        for d in sorted(days):
            for e in rows_of(get("eventsday.php?d=%s&l=%s" % (d, lid)), "events"):
                ev = team_event(e, now, length.get(lid, 115))
                if ev:
                    updates[ev["id"]] = ev
    n_live = 0
    for sport in sorted({sport_of[l] for l in busy}):
        live = get("livescore/%s" % sport, v2=True, quiet404=True) or {}
        for e in rows_of(live, "livescore", "events"):
            lid = str(e.get("idLeague") or "")
            if lid not in files:
                continue
            ev = team_event(e, now, length.get(lid, 115))
            if not ev:
                continue
            if ev["state"] == "pre":
                ev["state"], ev["status"] = "in", "LIVE"
            n_live += 1
            updates[ev["id"]] = dict(updates.get(ev["id"], {}), **ev)
    changed = 0
    for lid, (p, data) in files.items():
        evs = data.get("events") or []
        touched = False
        for i, ev in enumerate(evs):
            u = updates.get(ev.get("id"))
            if not u:
                continue
            merged = dict(ev)
            for k in ("state", "status", "hs", "as", "start", "hasTime", "ot"):
                if k in u:
                    merged[k] = u[k]
            if merged.get("state") not in ("in", "off"):
                merged.pop("status", None)
            if merged != ev:
                evs[i] = merged
                touched = True
                changed += 1
        if touched:
            if lid in often:
                data["table"] = best_table(often[lid], evs, data.get("table") or [])
            write_if_changed(p, data)
    summary.append("Checked %d league(s); live feeds had %d of our games; %d game(s) changed." % (len(busy), n_live, changed))
    log(summary[-1])
    return summary


# ------------------------------------------------------------------ game details

GAMES_DIR = os.path.join(OUT_DIR, "games")
DETAIL_RETRY_HOURS = 36      # a finished game with no details yet is asked again until then
DETAIL_MAX_PER_RUN = 150     # finished games filled in per run (the rest next run)


def yes(v):
    return str(v or "").strip().lower() in ("yes", "true", "1", "home")


def game_details(e_id):
    """A game's goals and cards, team stats and line-ups, in the shape the app reads. None: nothing listed."""
    def read(v1, v2, *keys):
        d = get(v1, quiet404=True)
        if d is None:  # the older address refused: the newer one
            d = get(v2, v2=True, quiet404=True)
        return rows_of(d, *keys)
    tl = read("lookuptimeline.php?id=%s" % e_id, "lookup/event_timeline/%s" % e_id, "timeline", "lookup")
    st = read("lookupeventstats.php?id=%s" % e_id, "lookup/event_stats/%s" % e_id, "eventstats", "lookup")
    lu = read("lookuplineup.php?id=%s" % e_id, "lookup/event_lineup/%s" % e_id, "lineup", "lookup")
    out = {}
    moments = []
    for r in sorted(tl, key=lambda r: to_int(r.get("intTime")) or 0):
        m = {"kind": (r.get("strTimeline") or "").strip(), "home": yes(r.get("strHome"))}
        for k, src in (("detail", "strTimelineDetail"), ("player", "strPlayer"), ("assist", "strAssist")):
            v = (r.get(src) or "").strip()
            if v:
                m[k] = v
        t = to_int(r.get("intTime"))
        if t is not None:
            m["min"] = str(t)
        if m["kind"]:
            moments.append(m)
    if moments:
        out["moments"] = moments
    stats = [{"name": (r.get("strStat") or "").strip(), "home": str(r.get("intHome") or "0"), "away": str(r.get("intAway") or "0")}
             for r in st if (r.get("strStat") or "").strip()]
    if stats:
        out["stats"] = stats
    if lu:
        sides = {"home": [], "away": []}
        for r in lu:
            name = (r.get("strPlayer") or "").strip()
            if not name:
                continue
            p = {"name": name, "sub": yes(r.get("strSubstitute"))}
            num = to_int(r.get("intSquadNumber"))
            if num is not None:
                p["num"] = str(num)
            pos = (r.get("strPosition") or "").strip()
            if pos:
                p["pos"] = pos
            sides["home" if yes(r.get("strHome")) else "away"].append(p)
        if sides["home"] or sides["away"]:
            out["lineups"] = sides
    return out or None


def update_game_details(full):
    """Details files for games on now and games just finished (the app's game page reads them)."""
    if FREE or CHECK:
        return []
    path = os.path.join(OUT_DIR, "index.json")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        index = json.load(f)
    now = dt.datetime.utcnow()
    back = dt.timedelta(days=TEAM_DAYS_BACK if full else 3)
    live, done = [], []
    for lg in index.get("leagues") or []:
        if lg.get("kind") != "teams":
            continue
        p = os.path.join(OUT_DIR, "%s.json" % lg["id"])
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        for ev in data.get("events") or []:
            try:
                start = dt.datetime.strptime(ev["start"], "%Y-%m-%dT%H:%M:%SZ")
            except (KeyError, ValueError):
                continue
            if not ev.get("id") or not str(ev["id"]).isdigit():
                continue
            if ev.get("state") == "in":
                live.append((ev["id"], start, False))
            elif ev.get("state") == "post" and now - back <= start <= now:
                done.append((ev["id"], start, True))
    os.makedirs(GAMES_DIR, exist_ok=True)
    wanted = list(live)
    for gid, start, _ in sorted(done, key=lambda x: x[1], reverse=True):
        f = os.path.join(GAMES_DIR, "%s.json" % gid)
        if os.path.exists(f):
            try:
                with open(f, encoding="utf-8") as fh:
                    old = json.load(fh)
            except ValueError:
                old = {}
            if old.get("final"):
                continue
            # Asked a short while ago and nothing yet: not again for a few hours.
            tried = old.get("tried")
            if tried and now - dt.datetime.strptime(tried, "%Y-%m-%dT%H:%M:%SZ") < dt.timedelta(hours=3):
                continue
        wanted.append((gid, start, True))
    wanted = wanted[:len(live) + DETAIL_MAX_PER_RUN]
    written = 0
    for gid, start, finished in wanted:
        if time_left() < 60:
            break
        d = game_details(gid) or {}
        if finished:
            settled = now - start > dt.timedelta(hours=DETAIL_RETRY_HOURS)
            if settled or d.get("moments") or d.get("stats"):
                d["final"] = True
            else:
                d["tried"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        elif not d:
            continue
        if write_if_changed(os.path.join(GAMES_DIR, "%s.json" % gid), d):
            written += 1
    line = "Game details: %d on now, %d finished to fill in, %d file(s) written." % (len(live), len(wanted) - len(live), written)
    log(line)
    return ["", line]


# ------------------------------------------------------------------ TV listings

TV_FILE = os.path.join(OUT_DIR, "tv.json")
TV_DAYS_BACK = 1
TV_DAYS_AHEAD = 7
TV_REFRESH_HOURS = 8


def tv_start(r):
    """A TV listing's start as an ISO time in UTC (TheSportsDB's timestamps are UTC), or None."""
    ts = (r.get("strTimeStamp") or "").strip().replace(" ", "T")
    if not ts and r.get("dateEvent"):
        ts = "%sT%s" % (r["dateEvent"], (r.get("strTime") or "00:00:00").strip())
    m = re.match(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::(\d{2}))?", ts)
    if not m:
        return None
    return "%sT%s:%sZ" % (m.group(1), m.group(2), m.group(3) or "00")


def update_tv_listings(full):
    """
    sportsdb/tv.json: every game with its TV channels, by country, for the next week (the app
    adds the ones for your country to a game's channels, so foreign channels are found too).
    Made by the daily update, and again when it's over a few hours old.
    """
    if FREE or CHECK:
        return []
    now = dt.datetime.utcnow()
    if not full and os.path.exists(TV_FILE):
        try:
            with open(TV_FILE, encoding="utf-8") as f:
                made = dt.datetime.strptime(json.load(f).get("made", ""), "%Y-%m-%dT%H:%M:%SZ")
            if now - made < dt.timedelta(hours=TV_REFRESH_HOURS):
                return []
        except (OSError, ValueError):
            pass
    games = {}
    days_read = 0
    for i in range(-TV_DAYS_BACK, TV_DAYS_AHEAD + 1):
        if time_left() < 60:
            break
        day = (now + dt.timedelta(days=i)).strftime("%Y-%m-%d")
        data = get("filter/tv/day/%s" % day, v2=True, quiet404=True)
        rows = rows_of(data, "tvevents", "tvevent", "filter", "lookup", "events", "tv")
        if data is None:
            continue
        days_read += 1
        for r in rows:
            ch = (r.get("strChannel") or "").strip()
            name = (r.get("strEvent") or "").strip()
            country = (r.get("strCountry") or "").strip()
            start = tv_start(r)
            if not (ch and name and country and start):
                continue
            g = games.setdefault(str(r.get("idEvent") or "%s|%s" % (name, start)),
                                 {"n": name, "t": start, "s": (r.get("strSport") or "").strip(), "c": {}})
            lst = g["c"].setdefault(country, [])
            if ch not in lst:
                lst.append(ch)
    line = "TV listings: %d game(s) from %d day(s)" % (len(games), days_read)
    if not games or days_read < (TV_DAYS_BACK + TV_DAYS_AHEAD + 1) // 2:
        # Too little to replace the last file with.
        line += ": too little, kept the old file."
        log(line)
        return ["", line]
    out = {"made": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "events": sorted(games.values(), key=lambda g: (g["t"], g["n"]))}
    line += ", file %s." % ("written" if write_if_changed(TV_FILE, out) else "unchanged")
    log(line)
    return ["", line]


# ------------------------------------------------------------------ team colours

COLORS_FILE = "colors.json"
COLORS_EVERY_DAYS = 7


def hex_colour(v):
    """"#EF0107", "ef0107", "#fff" -> "EF0107"; anything else (blank, "None") -> None."""
    h = (v or "").strip().lstrip("#").upper()
    if re.fullmatch(r"[0-9A-F]{3}", h):
        h = "".join(c * 2 for c in h)
    return h if re.fullmatch(r"[0-9A-F]{6}", h) else None


def update_team_colors(full):
    """Every team-sport league's team colours (TheSportsDB's "Primary Colours"), into colors.json."""
    if FREE or CHECK or not full:
        return []
    path = os.path.join(OUT_DIR, "index.json")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        leagues = [lg for lg in (json.load(f).get("leagues") or []) if lg.get("kind") == "teams"]
    out = os.path.join(OUT_DIR, COLORS_FILE)
    try:
        with open(out, encoding="utf-8") as f:
            old = json.load(f).get("leagues") or {}
    except (OSError, ValueError):
        old = {}
    today = dt.datetime.utcnow().date()
    stale_before = (today - dt.timedelta(days=COLORS_EVERY_DAYS)).isoformat()
    result, read, teams_with = {}, 0, 0
    for lg in leagues:
        lid = str(lg["id"])
        had = old.get(lid)
        if had and (had.get("updated") or "") > stale_before:
            result[lid] = had
            continue
        if time_left() < 60:
            if had:
                result[lid] = had
            continue
        rows = rows_of(get("lookup_all_teams.php?id=%s" % lid, quiet404=True), "teams")
        if not rows:
            if had:
                result[lid] = had
            continue
        read += 1
        teams = []
        for t in rows:
            tid = str(t.get("idTeam") or "").strip()
            name = (t.get("strTeam") or "").strip()
            c1 = hex_colour(t.get("strColour1"))
            c2 = hex_colour(t.get("strColour2"))
            if not tid or not name or not (c1 or c2):
                continue
            row = {"id": tid, "name": name}
            alt = [a for a in split_list(t.get("strTeamAlternate")) if a and a != name]
            short = (t.get("strTeamShort") or "").strip()
            if alt:
                row["alt"] = alt[:4]
            if short:
                row["short"] = short
            if c1:
                row["c"] = c1
            if c2:
                row["c2"] = c2
            teams.append(row)
        teams_with += len(teams)
        result[lid] = {"updated": today.isoformat(), "teams": sorted(teams, key=lambda x: x["name"].lower())}
    if not result:
        return []
    write_if_changed(out, {"source": "TheSportsDB (thesportsdb.com)", "format": 1, "leagues": result})
    total = sum(len(v.get("teams") or []) for v in result.values())
    return ["", "Team colours: %d leagues, %d teams (%d leagues read again today, %d teams in those)." % (
        len(result), total, read, teams_with)]


# ------------------------------------------------------------------ highlight videos

HL_FILE = os.path.join(OUT_DIR, "highlights.json")
HL_DAYS = 7                 # days kept in highlights.json (the file every game page reads)
HL_RECENT_MINUTES = 30      # today and yesterday are asked again this often
HL_OLDER_HOURS = 6          # the two days before that
# Older games: every day's videos are also kept by month in sportsdb/highlights/<yyyy-mm>.json,
# which the apps read only for a game older than the last few days. Days before the archive
# started are asked for a few at a time (newest first) until a whole season and more is there.
HL_ARCHIVE_DIR = os.path.join(OUT_DIR, "highlights")
HL_ARCHIVE_DAYS = 400       # how far back the archive reaches
HL_BACKFILL_PER_RUN = 12    # older days asked per run


def _hl_month_path(month):
    return os.path.join(HL_ARCHIVE_DIR, month + ".json")


def _hl_read(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _hl_rows(data):
    """TheSportsDB's answer for one day, as the rows we keep."""
    rows = []
    seen = set()
    for r in rows_of(data, "tvhighlights", "highlights", "events"):
        video = (r.get("strVideo") or "").strip()
        if "youtu" not in video or video in seen:
            continue
        seen.add(video)
        row = {"id": str(r.get("idEvent") or ""), "event": (r.get("strEvent") or "").strip(), "video": video}
        for k, src in (("sport", "strSport"), ("league", "strLeague"), ("thumb", "strThumb")):
            v = (r.get(src) or "").strip()
            if v:
                row[k] = v
        rows.append(row)
    return rows


def update_highlight_archive(days, asked_at, yt_rows, now):
    """Keeps every day's videos (TheSportsDB's and the channels') by month, and fills in older days."""
    cutoff = now.date() - dt.timedelta(days=HL_ARCHIVE_DAYS - 1)
    months = {}

    def month(m):
        if m not in months:
            d = _hl_read(_hl_month_path(m))
            months[m] = {"at": dict(d.get("at") or {}), "days": dict(d.get("days") or {}), "yt": list(d.get("yt") or [])}
        return months[m]

    # This run's days (and any just leaving highlights.json).
    for day, rows in days.items():
        try:
            if dt.date.fromisoformat(day) < cutoff:
                continue
        except ValueError:
            continue
        a = month(day[:7])
        # An empty answer doesn't replace videos the day already had.
        if rows or day not in a["days"]:
            a["days"][day] = rows
        if asked_at.get(day):
            a["at"][day] = asked_at[day]
    # The channels' videos, by the month they were put up (the channel feeds only hold the last
    # 15 uploads, so these can't be filled in afterwards: kept from now on).
    for r in yt_rows:
        if not isinstance(r, dict) or not r.get("v"):
            continue
        try:
            put_up = dt.datetime.fromtimestamp(int(r.get("at") or 0), dt.timezone.utc).date()
        except (ValueError, OverflowError, OSError):
            continue
        if put_up < cutoff:
            continue
        a = month(put_up.isoformat()[:7])
        if all(x.get("v") != r["v"] for x in a["yt"]):
            a["yt"].append(r)

    # Older days nobody has asked TheSportsDB for yet, newest first.
    filled = 0
    if not FREE:
        for i in range(HL_DAYS, HL_ARCHIVE_DAYS):
            if filled >= HL_BACKFILL_PER_RUN or time_left() < 60:
                break
            day = (now.date() - dt.timedelta(days=i)).isoformat()
            a = month(day[:7])
            if day in a["at"]:
                continue
            # No answer (TheSportsDB has nothing for that day, or kept failing after its retries)
            # counts as an empty day, so one bad day can't stop the rest being filled in.
            data = get("eventshighlights.php?d=%s" % day, quiet404=True)
            filled += 1
            rows = _hl_rows(data) if data is not None else []
            if rows or day not in a["days"]:
                a["days"][day] = rows
            a["at"][day] = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    written = 0
    for m, a in months.items():
        out = {"v": 1,
               "at": {d: a["at"][d] for d in sorted(a["at"])},
               "days": {d: a["days"][d] for d in sorted(a["days"])},
               "yt": sorted(a["yt"], key=lambda x: int(x.get("at") or 0))}
        if not out["days"] and not out["yt"] and not os.path.exists(_hl_month_path(m)):
            continue
        os.makedirs(HL_ARCHIVE_DIR, exist_ok=True)
        if write_if_changed(_hl_month_path(m), out):
            written += 1
    # Months older than the archive reaches.
    removed = 0
    if os.path.isdir(HL_ARCHIVE_DIR):
        oldest = cutoff.isoformat()[:7]
        for name in os.listdir(HL_ARCHIVE_DIR):
            if name.endswith(".json") and name[:-5] < oldest:
                os.remove(os.path.join(HL_ARCHIVE_DIR, name))
                removed += 1
    total = 0
    if os.path.isdir(HL_ARCHIVE_DIR):
        for name in os.listdir(HL_ARCHIVE_DIR):
            if name.endswith(".json"):
                total += len(_hl_read(os.path.join(HL_ARCHIVE_DIR, name)).get("at") or {})
    return "Highlight archive: %d older day(s) asked, %d day(s) kept in all, %d month file(s) written%s." % (
        filled, total, written, ", %d removed" % removed if removed else "")


def update_highlights(full):
    """The YouTube highlights TheSportsDB lists for each of the last days' games (the app's game page plays them)."""
    if CHECK:
        return []
    old = {}
    if os.path.exists(HL_FILE):
        try:
            with open(HL_FILE, encoding="utf-8") as f:
                old = json.load(f)
        except ValueError:
            old = {}
    days = old.get("days") or {}
    asked_at = old.get("at") or {}
    now = dt.datetime.utcnow()
    wanted = [(now.date() - dt.timedelta(days=i)).isoformat() for i in range(HL_DAYS)]
    asked = 0
    for i, day in enumerate(wanted):
        if FREE:
            break  # TheSportsDB's list needs the paid key (the free one only gives 2 videos)
        if time_left() < 45:
            break
        last = asked_at.get(day)
        if last:
            try:
                age = now - dt.datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                age = dt.timedelta(days=99)
            if i < 2:
                due = full or age >= dt.timedelta(minutes=HL_RECENT_MINUTES)
            elif i < 4:
                due = age >= dt.timedelta(hours=HL_OLDER_HOURS)
            else:
                due = False
            if not due:
                continue
        data = get("eventshighlights.php?d=%s" % day, quiet404=True)
        if data is None:
            continue
        asked += 1
        rows = _hl_rows(data)
        # A day that came back empty keeps what it had (a bad answer shouldn't wipe a day's videos).
        if rows or day not in days:
            days[day] = rows
        asked_at[day] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    # The sports' own YouTube channels (UFC, Formula 1, the boxing promoters...): scripts/channels.py.
    yt, yt_at, read = channels.update(old, now, time_left, log)
    out = {"v": 1,
           "at": {d: asked_at[d] for d in wanted if d in asked_at},
           "days": {d: days[d] for d in wanted if d in days},
           "yt": yt, "ytat": yt_at}
    changed = False
    if asked or read:
        changed = write_if_changed(HL_FILE, out)
    line = "Highlight videos: %d day(s) asked, %d video(s) listed; %d channel(s) read, %d channel video(s) kept%s." % (
        asked, sum(len(v) for v in out["days"].values()), read, len(yt), ", file written" if changed else "")
    log(line)
    # Kept by month for older games too (the videos leaving highlights.json included).
    old_yt = [r for r in (old.get("yt") or []) if isinstance(r, dict)]
    arch = update_highlight_archive(days, asked_at, old_yt + list(yt), now)
    log(arch)
    return ["", line, arch]


# ------------------------------------------------------------------ files

# ------------------------------------------------------------------ live rugby

RUGBY_LIVE_FILE = os.path.join(OUT_DIR, "rugby-live.json")


def update_rugby_live():
    """
    Every rugby game TheSportsDB has on right now (union and league, any competition): its score,
    the match minute and the half. ESPN's rugby feed leaves the match minute at 1' all game, so the
    app shows TheSportsDB's minute for the same game instead (matched by teams and kick-off).
    One request a run. Each game also keeps what TheSportsDB sent as it was ("raw"), so what the
    live feed gives for rugby can be checked in the file.
    """
    summary = ["", "## Live rugby", ""]
    if FREE:
        summary.append("No TSDB_KEY secret: skipped.")
        return summary
    live = get("livescore/rugby", v2=True, quiet404=True)
    if live is None:
        summary.append("TheSportsDB's live rugby feed couldn't be read.")
        return summary
    now = dt.datetime.utcnow()
    games = []
    for e in rows_of(live, "livescore", "events"):
        home, away = (e.get("strHomeTeam") or "").strip(), (e.get("strAwayTeam") or "").strip()
        start, _ = start_of(e)
        if not home or not away or start is None:
            continue
        g = {
            "id": str(e.get("idEvent") or ""),
            "league": (e.get("strLeague") or "").strip(), "leagueId": str(e.get("idLeague") or ""),
            "home": home, "away": away, "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": (e.get("strStatus") or "").strip(), "progress": (e.get("strProgress") or "").strip(),
        }
        hs, as_ = to_int(e.get("intHomeScore")), to_int(e.get("intAwayScore"))
        if hs is not None and as_ is not None:
            g["hs"], g["as"] = hs, as_
        g["raw"] = {k: v for k, v in e.items()
                    if v not in (None, "", "null") and not re.search(r"(?i)badge|logo|thumb|banner", k)}
        games.append(g)
    old_games = None
    if os.path.exists(RUGBY_LIVE_FILE):
        try:
            with open(RUGBY_LIVE_FILE, encoding="utf-8") as f:
                old_games = json.load(f).get("games")
        except (OSError, ValueError):
            pass
    # Nothing on and nothing on last time: leave the file alone (no change to save every 5 minutes).
    if not games and old_games == []:
        summary.append("No rugby on right now.")
        return summary
    os.makedirs(OUT_DIR, exist_ok=True)
    write_if_changed(RUGBY_LIVE_FILE, {"at": int(time.time()), "games": games})
    with_minute = sum(1 for g in games if g["progress"])
    summary.append("%d rugby game(s) on; %d with a match minute." % (len(games), with_minute))
    for g in games[:20]:
        summary.append("- %s v %s (%s): status %r, minute %r" % (g["home"], g["away"], g["league"], g["status"], g["progress"]))
    log("\n".join(summary[3:]))
    return summary


def write_if_changed(path, obj):
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return True


def write_summary(lines):
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    scores = "--scores" in sys.argv
    lines = scores_run() if scores else full_run()
    lines += update_game_details(full=not scores)
    lines += update_tv_listings(full=not scores)
    lines += update_team_colors(full=not scores)
    lines += update_highlights(full=not scores)
    lines += update_rugby_live()
    write_summary(lines)
