# Setup

[← Back to the README](../README.md)

## Repository secrets and variables

Settings → Secrets and variables → Actions:

| Name | Type | |
|---|---|---|
| `ELVANTO_URL` | secret | Your Elvanto site, e.g. `yourchurch.elvanto.com.au` |
| `ELVANTO_USERNAME` | secret | Login email |
| `ELVANTO_PASSWORD` | secret | Login password (an account without MFA) |
| `CHARTS_PASSPHRASE` | secret | Encrypts the charts; you'll type it once per device in the app |
| `SERVICE_NAME_FILTER` | variable (optional) | Case-insensitive part of the service name to use |

## GitHub Pages

Settings → Pages → Deploy from a branch → `main`, folder `/docs`. The app is then at `https://<user>.github.io/<repo>/`.

## The schedule

`.github/workflows/setlist.yml` runs at 5pm Canberra time on Mon, Tue and Thu–Sat, and 3pm on Wed. Times are written in UTC for daylight saving (AEDT); the AEST equivalents are in a comment in the file.

Run it any time from Actions → Set list → Run workflow, with optional inputs:

- **date:** a specific Sunday (`YYYY-MM-DD`).
- **force_charts:** re-convert every chart, even unchanged ones (locked charts are still kept).

It commits only when something actually changed, with the message `Set list for YYYY-MM-DD`.

## Running it locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env   # fill in credentials (and CHARTS_PASSPHRASE)
python setlist.py
```

`.env` and `debug/` are gitignored. Never commit them: they contain credentials or personal data.

## Changing the charts passphrase

1. Add a repo secret `CHARTS_PASSPHRASE_NEW` with the new passphrase (at least 8 characters).
2. Actions → **Change passphrase** → **Run workflow**. Every chart and PDF is re-encrypted and committed. If any file fails, nothing changes.
3. Copy the new passphrase into `CHARTS_PASSPHRASE`, then delete `CHARTS_PASSPHRASE_NEW`. Do this straight away: until you do, scheduled runs can't update charts.

Each device asks for the new passphrase the next time it opens a chart. Charts it hasn't downloaded since the change won't open offline until it's online again.

Copies already in the repo's git history stay readable with the old passphrase, so a change protects new and updated charts, not past ones.

Locally, the same thing is `CHARTS_PASSPHRASE=old CHARTS_PASSPHRASE_NEW=new python songcharts.py rotate`.
