# nuvio-data

Data files for the Nuvio + IPTV app, kept up to date by GitHub Actions
(`.github/workflows/nuvio-data.yml`). The app only reads these files; it never contacts
TheSportsDB itself, so the key stays here.

## leagues.txt: every sport from TheSportsDB

One line per league. **To add a league or a whole new sport, add a line and commit.** After the next
daily run (or press Run workflow in the Actions tab) it's on everyone's Sports page. To remove one,
delete its line or put `#` in front of it. The top of the file explains the optional extras
(where it's shown, how TV guides name it, logos...).

The run's Summary page lists what each line found on TheSportsDB, with ids, and suggests names
when a line isn't found.

The only setting is the `TSDB_KEY` secret (your paid TheSportsDB key).

## sportsdb/

What the app reads:

- `sportsdb/index.json`: every league, its sport, where it's shown, and its teams.
- `sportsdb/<league id>.json`: its games (team sports, with scores and the table) or events
  (races, fight cards, wrestling shows), from a few weeks back to the end of the season.
- Full update once a day; scores every 5 minutes, only for leagues with a game on.
- `sportsdb/tv.json`: every game of the next week with its TV channels by country (from TheSportsDB's
  TV listings), made daily and again when over 8 hours old. The app adds the channels for your
  country to a game's own channels.
- `sportsdb/colors.json`: team colours for every team-sport league in `leagues.txt` (TheSportsDB's
  "Primary Colours"), each league re-read once a week. The app uses them when ESPN gives none.
- `sportsdb/games/<game id>.json`: a game's goals, team stats and line-ups (games on now and
  finished ones), for the game page.
- `sportsdb/players/`: the players of every team in the leagues of `players.txt` (number, position,
  country, birth date, height, photo, short bio), one file per team plus `index.json`. Filled a few
  dozen teams at a time and refreshed weekly; the team page in the app shows them.

## genres/ (On Demand's Tidy View)

`.github/workflows/genres.yml` runs once a week (or press Run workflow) and makes
`genres/tmdb.tsv.gz`: the genres of the most watched movies and shows on TMDB (about 150,000
titles), plus `genres/index.json` saying when it was made. The app downloads it once and sorts a
whole IPTV catalog into genres in a few seconds. Only kept in R2 (never in this repo). Needs the
`TMDB_KEY` secret (a TMDB API key) and the R2 secrets.

## R2 copy (what our apps read)

Our apps read the `sportsdb/`, `espn/` and `football/` files from the Cloudflare R2 bucket
`nuvio-sports`, through the livetv-cloud Worker (app key only), not from this repo. The two jobs copy
each file they change there (`scripts/r2-upload.sh`). **Copy all sports files to R2** (Actions tab)
copies everything, for the first fill or a repair. Secrets: `R2_ACCESS_KEY_ID`,
`R2_SECRET_ACCESS_KEY`, `R2_ENDPOINT`; without them nothing is copied and the jobs work as before.

## Keeping the files out of this repo (`PUBLIC_FILES`)

This repo is public, so anyone can read the sports files saved in it. The repo variable
`PUBLIC_FILES` (Settings > Secrets and variables > Actions > Variables) decides where they live:

- **Not set (or `on`)**: the files are saved in this repo, as always.
- **`off`**: the `sportsdb/`, `espn/` and `football/` files are taken out of this repo. Each job keeps
  its files between runs in one packed file in the R2 bucket (`_state/espn.tar.gz`,
  `_state/tsdb.tar.gz`; the Worker never hands these out) and still copies every changed file to R2
  for our apps. Older app versions and other builds, which read this repo, stop getting updates.
  `wrestling.json` stays here either way (the app still asks this repo for it now and then).

To undo, delete the variable (or set it to `on`): each job puts its files back in this repo on its
next run. All of it is in `scripts/state.sh`. If the packed file is ever missing or broken, the job
rebuilds from the separate files in R2; if R2 can't be reached at all, the run stops without
changing anything and the next one tries again.

## wrestling.json and football/ (older app versions)

The files older versions of the app read. They're still made until everyone has the new
version; then the two "Older app versions" steps in the workflow (and `scripts/wrestling.py`,
`scripts/football.py`) can be deleted. Their old optional variables (`WRESTLING_LEAGUES`,
`FOOTBALL_LEAGUES`, `OTHER_SPORTS`...) only affect these old files.

## check/ (ESPN check)

`.github/workflows/espn-check.yml` runs the app's Sports code (from NuvioPlusIPTV's dev branch)
against ESPN's feeds for every league and writes a report in the run summary. Run it by hand
from the Actions tab. It changes nothing.

## espn/ and espn-leagues.txt: a shared cache of ESPN's own scoreboard

Every installed copy of the app used to ask ESPN directly for its region's leagues' scores, over
and over, every few minutes. `.github/workflows/espn-schedule.yml` now asks once, every 5
minutes, for every league in `espn-leagues.txt`, and writes the raw answers to `espn/*.json`; the
app reads that file first and only asks ESPN itself for a league this cache hasn't reached yet,
or a live game it needs sooner than the cache's own refresh.

- `espn-leagues.txt`: one line per league, `<app league id>|<ESPN path>|<extra query string>`.
  Add a line here to add a league to the shared cache; see the notes at the top of the file for
  which leagues don't belong here (the ones ESPN's plain scoreboard endpoint doesn't cover).
- `espn/<league id>.json`: that league's ESPN scoreboard for yesterday to a week ahead, as ESPN
  itself returns it (uninterpreted) - the app parses it exactly as it always has. Yesterday,
  today and tomorrow refresh every few minutes; the rest of the week-ahead window every few
  hours, which is plenty for a schedule that isn't a live score.
- `espn/compact/`: the same games, already read by the app's own code (`compact/Compact.kt`,
  built from NuvioPlusIPTV's `dev` branch in the same workflow) and saved in the app's short
  form: `day/<league>.json` (yesterday to tomorrow), `week/<league>.json` (two days to a week
  ahead), and `index.json` with a fingerprint and fetch times per league. Newer app versions read
  the index and download only the leagues that changed; older ones keep reading `espn/<league>.json`.
- This is new and additive: it changes nothing in `sportsdb/`, `wrestling.json` or `football/`,
  so an app version from before this existed keeps working exactly as it did.

Sports data: TheSportsDB (thesportsdb.com); ESPN's own unofficial, unauthenticated scoreboard.
