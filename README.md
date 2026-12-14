# Equippers Canberra set list

Fetches the upcoming Sunday's set list from Elvanto (web login via Playwright) and publishes it as JSON:

- `data/setlist.json` - the upcoming Sunday (Australia/Sydney), overwritten each run
- `data/history/YYYY-MM-DD.json` - archived copy per Sunday

Raw URL: `https://raw.githubusercontent.com/mcnamee/equippers-canberra-songlist/<branch>/data/setlist.json`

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
