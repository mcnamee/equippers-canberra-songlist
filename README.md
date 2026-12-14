# Equippers Canberra set list

Scrapes the upcoming Sunday's set list from Elvanto (web UI via Playwright) and publishes it as JSON in `data/`.

## Local setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env   # fill in credentials
```

## Step 1 - discovery

```bash
python discover.py
```

Logs in headed, visits the services pages, flags links that mention the upcoming Sunday and opens them. Every page is screenshotted and saved as HTML, and every XHR/fetch response is saved, to `./debug/` (gitignored - it contains personal data, never commit or share it publicly). `debug/net_index.jsonl` lists each request (form-post values redacted).

After the automated pass it drops into manual mode: click through to the service's song list in the browser and press Enter at the terminal to snapshot each page; `q` to finish.
