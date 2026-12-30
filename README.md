# Equippers Canberra set list

Fetches the upcoming Sunday's set list from Elvanto (web login via Playwright) and publishes it as JSON:

- `data/setlist.json` - the upcoming Sunday (Australia/Sydney), overwritten each run
- `data/history/YYYY-MM-DD.json` - archived copy per Sunday

Raw URL: `https://raw.githubusercontent.com/mcnamee/sunday-setlist/<branch>/data/setlist.json`

App: https://mcnamee.github.io/sunday-setlist/

## How it works

After logging in, `setlist.py` calls `/roster/?all_services` - the same internal JSON the roster's "All Services" view loads - and keeps only song fields (title, artist, key, arrangement) from `type: "song"` plan items. Volunteer names, notes and files are never written. Fallbacks: the UI's All Services switch, then the `Roster.init(...)` data embedded in `/roster/`.

```bash
python setlist.py                      # upcoming Sunday
python setlist.py --date 2027-01-03    # override (writes history only, unless it is the upcoming Sunday)
python setlist.py --headed --debug     # watch it; save screenshots/HTML/raw JSON to ./debug/
```

- Service found, no songs yet: writes `status: "no_songs_yet"`, exit 0.
- Login/MFA/captcha failure, page failure or no service that day: exit 1, files untouched.
- `SERVICE_NAME_FILTER` (optional): case-insensitive substring on the service name.
- Song field names are logged (names only, never values) as `[fields] ...` so the mapping can be checked.

## GitHub Action

`.github/workflows/setlist.yml` runs at 5pm Canberra time (AEDT) Mon, Tue and Thu-Sat, and 3pm Wed, and on demand (optional date input). Needs repo secrets `ELVANTO_URL`, `ELVANTO_USERNAME`, `ELVANTO_PASSWORD`; optional repo variable `SERVICE_NAME_FILTER`. Commits only when the set list actually changes.

## Local setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env   # fill in credentials
```

## Discovery (troubleshooting)

```bash
python discover.py
```

Logs in headed, visits the services pages, flags links that mention the upcoming Sunday and opens them. Every page is screenshotted and saved as HTML, and every XHR/fetch response is saved, to `./debug/` (gitignored - it contains personal data, never commit or share it publicly). `debug/net_index.jsonl` lists each request (form-post values redacted).

After the automated pass it drops into manual mode: click through to the service's song list in the browser and press Enter at the terminal to snapshot each page; `q` to finish.

## Sunday Setlist app (`docs/`)

A phone/tablet web app for playing along live: each Sunday's set, playlists and a song library, shown as bass number charts (Nashville numbers) using the same rules as the chord-chart-to-numbers skill.

- **Live controls:** big Previous/Next buttons, swipe left/right between songs, Bluetooth page turner support (Down/Page Down scrolls, then moves to the next song; Left/Right change song), screen kept awake, dark stage theme, A−/A+ text size, Full chords and Letters toggles.
- **Keys:** numbers come from the chart; the key strip and letters use the key the band plays in (from Elvanto), so a chart written in G still reads correctly when the set is in A.
- **Offline:** a service worker keeps the app and charts working without signal. Add it to your home screen.
- **Encrypted:** charts include licensed lyrics, so they're stored AES-GCM encrypted (`docs/data/songs/`, `docs/data/pdf/`). The app asks for the passphrase once per device. Titles, keys and sets (`docs/data/index.json`) are plain.

How charts get made (in the same scheduled run, via `songcharts.py`): for each song in upcoming services, Elvanto's **ChordPro** export is used when it has chords; otherwise the arrangement's **PDF chart** is read with the skill's extractor (`charts/chart.py`, copied unchanged from the skill). The PDF is also kept so the app can open the original. Unchanged songs are skipped; `charts/manifest.json` tracks sources and any warnings.

Setup: add a repo secret `CHARTS_PASSPHRASE`, and turn on GitHub Pages (Settings, Pages, deploy from branch `main`, folder `/docs`).

Fixing a chart (set `CHARTS_PASSPHRASE` in `.env`):

```bash
python songcharts.py list
python songcharts.py edit "Song title"            # edit the ChordPro, saved encrypted and locked
python songcharts.py import "Song title" fix.cho  # or drop in a .cho made with the skill
python songcharts.py unlock "Song title"          # let the next run convert it again
```

Simple view: **Aa → Simple** shows each line as a short lyric cue plus just the numbers, lined up in one column for quick scanning on stage. It remembers the choice.

Practice changes: in a song, tap **Aa**, then **Key** to change the key or **Edit chords** to change, delete (tap a chord) or add (tap a letter) chords. Type a number (`4/6`, `6m`, `b7`) or a letter chord in the key being played. Changes are saved on that device only, per set or playlist, and **Reset changes** undoes them.

Extra library songs (not in a set): list titles in `data/library.json`, e.g. `{"songs": ["Praise", {"title": "Goodness of God", "key": "Ab"}]}`. Each run finds them in Elvanto's Songs area and converts their PDF charts.

Playlists: add `data/playlists/<name>.json` like `{"name": "Christmas", "songs": ["Joy to the World", "Hark the Herald Angels Sing"]}` (song titles; keys optional as `{"title": "...", "key": "G"}`).
