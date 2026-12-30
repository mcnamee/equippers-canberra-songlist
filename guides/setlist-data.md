# Set list data

[← Back to the README](../README.md)

## The feed

- `data/setlist.json`: the upcoming Sunday (Australia/Sydney), overwritten each run.
- `data/history/YYYY-MM-DD.json`: an archived copy for each Sunday.

Raw URL: `https://raw.githubusercontent.com/mcnamee/sunday-setlist/main/data/setlist.json`

```json
{
  "service_date": "2027-01-03",
  "status": "published",
  "generated_at": "2026-12-30T06:00:00Z",
  "services": [
    {"name": "Sunday 10AM", "start_time": "10:00",
     "songs": [{"order": 1, "title": "River Song", "artist": null, "key": "Eb", "arrangement": "Original",
                "id": "…", "bpm": "128", "time_signature": "4/4"}]}
  ]
}
```

`status` is `no_songs_yet` when the service exists but has no songs yet. The Spotify playlist and drum chart skills read this file.

## How the scraper works

After logging in, `setlist.py` calls `/roster/?all_services`, the same internal JSON the roster's "All Services" view loads, and keeps only song fields from `type: "song"` plan items. Volunteer names, notes and files are never written. Fallbacks: the UI's All Services switch, then the `Roster.init(...)` data embedded in `/roster/`.

```bash
python setlist.py                      # upcoming Sunday
python setlist.py --date 2027-01-03    # a specific Sunday (writes history only, unless it's the upcoming one)
python setlist.py --no-charts          # skip chart conversion
python setlist.py --headed --debug     # watch it; save screenshots/HTML/raw JSON to ./debug/
```

- Service found but no songs yet: writes `status: "no_songs_yet"` and exits 0.
- Login, MFA or captcha failure, a page failure, or no service that day: exits 1 and leaves the files untouched.
- Song field names (never values) are logged as `[fields] ...` so the mapping can be checked.

## Troubleshooting with discovery

```bash
python discover.py
```

Logs in with a visible browser, visits the services pages and opens links that mention the upcoming Sunday. Every page is screenshotted and saved as HTML, and every XHR response is saved to `./debug/` (gitignored: it contains personal data, never commit or share it). After the automated pass it drops into manual mode: click through in the browser and press Enter at the terminal to snapshot each page, `q` to finish.
