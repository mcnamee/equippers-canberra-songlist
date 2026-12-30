"""Fetch the upcoming Sunday's set list from Elvanto and write it to data/.

Logs in with Playwright (no API access), reads the roster's internal JSON
(`/roster/?all_services`, the same call the web app makes) and keeps song
fields only - the repo is public, so no volunteer names, notes or files.

    python setlist.py [--date YYYY-MM-DD] [--headed] [--debug]

Exit codes: 0 = written (published or no_songs_yet), 1 = error (files untouched).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from playwright.sync_api import Error as PWError, Page, TimeoutError as PWTimeout, sync_playwright

TZ = ZoneInfo("Australia/Sydney")
DATA = Path("data")
DEBUG = Path("debug")
NAV_TIMEOUT = 45_000


class SetlistError(Exception):
    pass


# ---------------------------------------------------------------- helpers

def upcoming_sunday(today: date | None = None) -> date:
    today = today or datetime.now(TZ).date()
    return today + timedelta(days=(6 - today.weekday()) % 7)


def goto(page: Page, url: str) -> None:
    """Navigate, retrying once on a timeout."""
    for attempt in (1, 2):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
            return
        except PWTimeout:
            if attempt == 2:
                raise SetlistError(f"timed out loading {urlparse(url).path} (after retry)")
            print(f"Timeout loading {urlparse(url).path}, retrying once...")
        except PWError as e:
            raise SetlistError(f"could not load {urlparse(url).path}: {str(e).splitlines()[0][:150]}")


def save_debug(page: Page, label: str, enabled: bool) -> None:
    if not enabled:
        return
    DEBUG.mkdir(exist_ok=True)
    try:
        page.screenshot(path=str(DEBUG / f"{label}.png"), full_page=True)
        (DEBUG / f"{label}.html").write_text(page.content())
        print(f"[debug] saved {DEBUG}/{label}.png/.html")
    except Exception as e:
        print(f"[debug] could not save {label}: {type(e).__name__}")


def text(v) -> str | None:
    """Clean a scalar (or {'name': ...} object) into a non-empty string or None."""
    if isinstance(v, dict):
        v = v.get("name") or v.get("title")
    if v is None or isinstance(v, (list, bool)):
        return None
    s = re.sub(r"<[^>]+>", "", str(v)).strip()
    return s or None


def pick(d: dict, *keys: str) -> str | None:
    for k in keys:
        if isinstance(d, dict) and (v := text(d.get(k))):
            return v
    return None


def to_24h(t: str | None) -> str | None:
    if not t:
        return None
    for fmt in ("%I:%M %p", "%I:%M%p", "%H:%M"):
        try:
            return datetime.strptime(t.strip().upper(), fmt).strftime("%H:%M")
        except ValueError:
            pass
    return t.strip()


# ------------------------------------------------------------------ login

def login(page: Page, base_url: str, username: str, password: str, debug: bool) -> str:
    """Log in and return the site origin we ended up on (Elvanto may redirect)."""
    goto(page, base_url.rstrip("/") + "/login/")
    try:
        user = page.locator("input[name='login_username'], input[type='email']").first
        user.wait_for(timeout=15_000)
        user.fill(username)
        page.locator("input[type='password']").first.fill(password)
        page.get_by_role("button", name=re.compile(r"log ?in|sign ?in", re.I)).first.click()
        page.wait_for_load_state("networkidle", timeout=NAV_TIMEOUT)
    except PWTimeout:
        save_debug(page, "login_error", debug)
        raise SetlistError("login form not found or login timed out")

    if page.locator("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile']").count():
        save_debug(page, "login_captcha", debug)
        raise SetlistError("login hit a captcha - log in manually once, then retry")
    body = page.inner_text("body").lower()
    if re.search(r"verification code|two-factor|2-step|authenticator|one-time code", body):
        save_debug(page, "login_mfa", debug)
        raise SetlistError("login requires MFA / a verification code - this account can't be automated")
    if "/login" in urlparse(page.url).path:
        save_debug(page, "login_failed", debug)
        raise SetlistError("login failed - still on the login page (check ELVANTO_* credentials)")
    u = urlparse(page.url)
    print("Logged in.")
    return f"{u.scheme}://{u.netloc}"


# -------------------------------------------------------------- fetching

def _valid(services) -> bool:
    return isinstance(services, list) and all(isinstance(s, dict) and "date" in s for s in services)


def fetch_services(page: Page, origin: str, debug: bool) -> list[dict]:
    """All upcoming services as Elvanto's roster JSON."""
    # 1. The internal endpoint the roster's "All Services" view calls.
    try:
        resp = page.request.get(
            origin + "/roster/?all_services",
            headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"},
            timeout=NAV_TIMEOUT,
        )
        if resp.ok and "json" in resp.headers.get("content-type", ""):
            data = resp.json()
            if _valid(data):
                print(f"Fetched {len(data)} upcoming services (roster JSON).")
                return data
        print(f"Roster JSON endpoint unusable (HTTP {resp.status}), falling back to the page.")
    except Exception as e:
        print(f"Roster JSON endpoint failed ({type(e).__name__}), falling back to the page.")

    # 2. Load /roster/ and switch to "All Services" in the UI, capturing its response.
    goto(page, origin + "/roster/")
    page.wait_for_load_state("networkidle", timeout=NAV_TIMEOUT)
    save_debug(page, "roster", debug)
    try:
        page.get_by_role("button", name=re.compile("^change$", re.I)).first.click(timeout=10_000)
        with page.expect_response(lambda r: "all_services" in r.url, timeout=20_000) as info:
            page.get_by_text("All Services", exact=True).first.click(timeout=10_000)
        data = info.value.json()
        if _valid(data):
            print(f"Fetched {len(data)} upcoming services (roster UI).")
            return data
    except Exception as e:
        print(f"'All Services' switch failed ({type(e).__name__}), using embedded roster data.")

    # 3. The data embedded in the page (only services you're rostered on).
    html = page.content()
    i = html.find("Roster.init(")
    if i < 0:
        save_debug(page, "roster_error", debug)
        raise SetlistError("could not find service data on /roster/ (page layout changed?)")
    obj, _ = json.JSONDecoder().raw_decode(html[i + len("Roster.init("):])
    services = obj.get("services")
    if not _valid(services):
        raise SetlistError("embedded roster data has an unexpected shape")
    print(f"Fetched {len(services)} services (embedded roster data - rostered services only).")
    return services


# -------------------------------------------------------------- extraction

def song_fields(item: dict, song: dict) -> dict:
    """Map an Elvanto song (field names not yet confirmed) defensively."""
    arr = song.get("arrangement") if isinstance(song.get("arrangement"), dict) else {}
    return {
        "title": pick(song, "title", "name", "song_title") or pick(item, "title", "name"),
        "artist": pick(song, "artist", "artist_name", "author", "authors") or pick(arr, "artist"),
        "key": pick(song, "key", "key_name", "song_key", "key_starting")
               or pick(arr, "key", "key_name", "key_starting") or pick(item, "key", "key_name"),
        "arrangement": pick(song, "arrangement_name", "arrangement") or pick(arr, "name", "title")
                       or pick(item, "arrangement_name", "arrangement"),
        "id": pick(song, "id"),
        "bpm": pick(song, "bpm"),
        "time_signature": pick(song, "meter"),
    }


def extract_songs(service: dict) -> list[dict]:
    rows: list[dict] = []
    plan_items = ((service.get("plan") or {}).get("items")) or []
    for item in plan_items:
        if isinstance(item, dict) and item.get("type") == "song":
            song = item.get("song") if isinstance(item.get("song"), dict) else {}
            rows.append(song_fields(item, song))
            _log_keys("plan song", song)
    if not rows:  # fall back to the service-level songs list
        for song in service.get("songs") or []:
            if isinstance(song, dict):
                rows.append(song_fields({}, song))
                _log_keys("service song", song)
    rows = [r for r in rows if r["title"]]
    return [{"order": n, **r} for n, r in enumerate(rows, 1)]


_seen_keys: set[str] = set()


def _log_keys(kind: str, d: dict) -> None:
    """Print field NAMES once (never values) so the mapping can be confirmed from logs."""
    sig = f"{kind}:{sorted(d)}"
    if d and sig not in _seen_keys:
        _seen_keys.add(sig)
        nested = {k: sorted(v) for k, v in d.items() if isinstance(v, dict)}
        print(f"[fields] {kind} keys: {sorted(d)} nested: {nested}")


def build(services: list[dict], target: date, name_filter: str | None) -> dict:
    todays = [s for s in services if str(s.get("date", ""))[:10] == target.isoformat()]
    if name_filter:
        f = name_filter.lower()
        todays = [s for s in todays if f in " ".join(
            str(s.get(k) or "") for k in ("name", "type")).lower()]
    if not todays:
        raise SetlistError(f"no service found on {target}" + (" matching SERVICE_NAME_FILTER" if name_filter else ""))

    out = []
    for s in sorted(todays, key=lambda s: to_24h(text(s.get("time"))) or ""):
        songs = extract_songs(s)
        out.append({"name": text(s.get("name")) or text(s.get("type")),
                    "start_time": to_24h(text(s.get("time"))),
                    "songs": songs})
        print(f"  {out[-1]['name']} {out[-1]['start_time']}: {len(songs)} song(s)")

    return {
        "service_date": target.isoformat(),
        "status": "published" if any(s["songs"] for s in out) else "no_songs_yet",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "services": out,
    }


# ------------------------------------------------------------------ output

def write_if_changed(path: Path, result: dict) -> bool:
    """Write unless only generated_at would change (avoids no-op commits)."""
    strip = lambda d: {k: v for k, v in d.items() if k != "generated_at"}
    if path.exists():
        try:
            if strip(json.loads(path.read_text())) == strip(result):
                return False
        except ValueError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return True


def discover_songs(page: Page, origin: str) -> None:
    """TEMP: log how a song is found and what its page offers (titles and structure only)."""
    from urllib.parse import parse_qs
    mask = lambda v: re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27,}|[A-Za-z0-9_-]{20,}", "*", v)[:110]
    def shape(o, d=0):
        if d > 3: return "…"
        if isinstance(o, dict): return {k: shape(v, d + 1) for k, v in list(o.items())[:30]}
        if isinstance(o, list): return [shape(o[0], d + 1), f"x{len(o)}"] if o else []
        return type(o).__name__
    def on_resp(r):
        u = r.url.replace(origin, "")
        if r.request.resource_type in ("xhr", "fetch") and u.startswith("/"):
            print(f"[songs] XHR {r.request.method} {urlparse(u).path} params={sorted(parse_qs(urlparse(u).query))} {r.headers.get('content-type','')[:25]}")
    page.on("response", on_resp)
    goto(page, origin + "/songs/?search=Praise")
    page.wait_for_load_state("networkidle", timeout=NAV_TIMEOUT)
    rows = page.eval_on_selector_all("a[href]", "els => els.map(e => [e.getAttribute('href'), e.innerText.trim().slice(0, 60)])")
    hits = [(h, t) for h, t in rows if re.match(r"^/songs/[^/?#]+/$", h or "") and h != "/songs/free/"]
    print(f"[songs] results: {[(mask(h), t) for h, t in hits][:15]}")
    rows_tr = page.locator("table tbody tr")
    print(f"[songs] table rows: {rows_tr.count()} first row cells: {[c[:40] for c in rows_tr.first.locator('td').all_inner_texts()] if rows_tr.count() else None}")
    pick = next((h for h, t in hits if t.lower().split("\n")[0].strip() == "praise"), hits[0][0] if hits else None)
    if not pick:
        return
    goto(page, origin + pick)
    page.wait_for_load_state("networkidle", timeout=NAV_TIMEOUT)
    html = page.content()
    print(f"[songs] song page {mask(page.url.replace(origin, ''))} title={page.title()!r} html={len(html)}")
    for m in re.finditer(r"([A-Z][A-Za-z]+)\.init\(", html):
        try:
            obj, _ = json.JSONDecoder().raw_decode(html[m.end():])
            print(f"[songs] inline {m[1]}.init shape={json.dumps(shape(obj))[:1500]}")
        except ValueError:
            pass
    links = page.eval_on_selector_all("a[href]", "els => els.map(e => [e.getAttribute('href'), e.innerText.trim().slice(0, 40)])")
    for h, t in links:
        if h and re.search(r"file|pdf|chord|arrangement|songs/", h, re.I):
            print(f"[songs] link {mask(h)!r} text={t!r}")
    print(f"[songs] headings: {[x[:50] for x in page.locator('h1,h2,h3,h4,.nav-tabs a,[role=tab]').all_inner_texts()][:30]}")
    page.remove_listener("response", on_resp)


def sync_charts(page: Page, origin: str, services: list[dict]) -> None:
    """Update the bass chart app's encrypted charts. Never fails the set list run."""
    passphrase = os.environ.get("CHARTS_PASSPHRASE", "")
    if not passphrase:
        print("[charts] CHARTS_PASSPHRASE not set - charts not updated")
        return
    try:
        import songcharts
        songcharts.sync(page, origin, services, passphrase, force=os.environ.get("FORCE_CHARTS") == "1")
    except BaseException as e:  # includes SystemExit from a passphrase mismatch
        if isinstance(e, KeyboardInterrupt):
            raise
        print(f"::warning::Charts not updated: {type(e).__name__}: {str(e).splitlines()[0][:150] if str(e) else ''}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date", help="service date YYYY-MM-DD (default: upcoming Sunday, Sydney time)")
    ap.add_argument("--headed", action="store_true", help="show the browser")
    ap.add_argument("--no-charts", action="store_true", help="skip the bass chart sync")
    ap.add_argument("--debug", action="store_true", help="save screenshots/HTML to ./debug/ on failure points")
    args = ap.parse_args()

    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    base = os.environ.get("ELVANTO_URL", "").strip()
    user = os.environ.get("ELVANTO_USERNAME", "")
    pw = os.environ.get("ELVANTO_PASSWORD", "")
    name_filter = os.environ.get("SERVICE_NAME_FILTER", "").strip() or None
    if not (base and user and pw):
        print("ERROR: ELVANTO_URL, ELVANTO_USERNAME and ELVANTO_PASSWORD must be set", file=sys.stderr)
        return 1
    # Accept "host", "https://host", "https://host/path" (and typo'd schemes): keep only the host.
    host = re.sub(r"^(?:[a-z]+:?/+)+", "", base.strip(), flags=re.I).split("/")[0]
    if re.fullmatch(r"(localhost|127\.0\.0\.1)(:\d+)?", host):  # local mock for testing
        base = f"http://{host}"
    elif not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host, flags=re.I):
        print("ERROR: ELVANTO_URL doesn't look like an Elvanto address (e.g. https://yourchurch.elvanto.com.au)",
              file=sys.stderr)
        return 1
    else:
        base = f"https://{host}"

    try:
        target = date.fromisoformat(args.date) if args.date else upcoming_sunday()
    except ValueError:
        print("ERROR: --date must be YYYY-MM-DD", file=sys.stderr)
        return 1
    print(f"Target date: {target} ({target:%A})")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=not args.headed,
                executable_path=os.environ.get("CHROMIUM_PATH") or None,
            )
            page = browser.new_context(timezone_id="Australia/Sydney").new_page()
            page.set_default_timeout(NAV_TIMEOUT)
            origin = login(page, base, user, pw, args.debug)
            services = fetch_services(page, origin, args.debug)
            if args.debug:
                DEBUG.mkdir(exist_ok=True)
                (DEBUG / "services.json").write_text(json.dumps(services, indent=1))
            if not args.no_charts:
                sync_charts(page, origin, services)
            if os.environ.get("DISCOVER_SONGS") == "1":
                discover_songs(page, origin)
            browser.close()
        result = build(services, target, name_filter)
    except SetlistError as e:
        print(f"ERROR: {e}. Existing files left unchanged.", file=sys.stderr)
        return 1
    except (PWTimeout, PWError) as e:
        print(f"ERROR: browser error ({str(e).splitlines()[0][:120]}). Existing files left unchanged.",
              file=sys.stderr)
        return 1

    written = []
    if target == upcoming_sunday() and write_if_changed(DATA / "setlist.json", result):
        written.append("data/setlist.json")
    if write_if_changed(DATA / "history" / f"{target}.json", result):
        written.append(f"data/history/{target}.json")
    print(f"Status: {result['status']}. Updated: {', '.join(written) or 'nothing (unchanged)'}.")
    try:
        import songcharts
        songcharts.build_index()
    except Exception as e:
        print(f"::warning::Couldn't rebuild the chart app index ({type(e).__name__}: {e})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
