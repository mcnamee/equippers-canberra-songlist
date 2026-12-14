"""Step 1 discovery: log into Elvanto and record what the services pages load.

Saves screenshots, page HTML and every XHR/fetch response to ./debug/ (gitignored).
Never prints credentials. Run headed (default) so you can watch / help it along:

    python discover.py              # automated pass, then manual mode
    python discover.py --no-manual  # automated pass only
    python discover.py --headless
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from playwright.sync_api import Page, Response, sync_playwright

DEBUG = Path("debug")
NET = DEBUG / "net"
TZ = ZoneInfo("Australia/Sydney")

# Candidate pages where Elvanto lists services (member area and admin area).
CANDIDATE_PATHS = ["/services/", "/roster/", "/admin/services/"]


def upcoming_sunday(today: date | None = None) -> date:
    today = today or datetime.now(TZ).date()
    return today + timedelta(days=(6 - today.weekday()) % 7)


def slug(text: str, limit: int = 60) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")[:limit] or "root"


class Recorder:
    """Saves XHR/fetch responses and page snapshots with a running index."""

    def __init__(self) -> None:
        NET.mkdir(parents=True, exist_ok=True)
        self.n = 0
        self.snap = 0
        self.index = (DEBUG / "net_index.jsonl").open("w")

    def on_response(self, resp: Response) -> None:
        req = resp.request
        ctype = resp.headers.get("content-type", "")
        if req.resource_type == "script" and re.search(r"cdn\.elvanto.*/(roster|member/app)", resp.url):
            (DEBUG / "js").mkdir(exist_ok=True)
            try:
                (DEBUG / "js" / slug(urlparse(resp.url).path, 120)).write_bytes(resp.body())
            except Exception:
                pass
            return
        if req.resource_type not in ("xhr", "fetch") and "json" not in ctype:
            return
        self.n += 1
        path = urlparse(resp.url).path
        ext = "json" if "json" in ctype else "html" if "html" in ctype else "txt"
        name = f"{self.n:03d}_{req.method}_{slug(path)}.{ext}"
        try:
            body = resp.body()
            if ext == "json":
                body = json.dumps(json.loads(body), indent=2).encode()
            (NET / name).write_bytes(body)
        except Exception as e:  # body may be unavailable (redirects etc.)
            name = f"(no body: {type(e).__name__})"
        self.index.write(json.dumps({
            "n": self.n, "method": req.method, "status": resp.status,
            "type": req.resource_type, "content_type": ctype,
            "url": resp.url, "post_data": _redact(req.post_data), "file": name,
        }) + "\n")
        self.index.flush()
        print(f"  [net] {req.method} {resp.status} {path} -> {name}")

    def snapshot(self, page: Page, label: str) -> None:
        self.snap += 1
        base = DEBUG / f"{self.snap:02d}_{slug(label)}"
        try:
            page.wait_for_load_state("networkidle", timeout=10_000)
        except Exception:
            pass
        page.screenshot(path=f"{base}.png", full_page=True)
        html = page.content()
        Path(f"{base}.html").write_text(html)
        i = html.find("Roster.init(")
        if i >= 0:  # the roster page embeds its data as JSON
            try:
                obj, _ = json.JSONDecoder().raw_decode(html[i + len("Roster.init("):])
                Path(f"{base}.roster.json").write_text(json.dumps(obj, indent=1))
            except ValueError:
                pass
        print(f"  [snap] {base.name} ({urlparse(page.url).path})")


def _redact(post_data: str | None) -> str | None:
    """Keep field names from form posts, drop values (could hold credentials)."""
    if not post_data:
        return None
    if "password" in post_data.lower() or "login" in post_data.lower():
        return re.sub(r"=([^&]*)", "=<redacted>", post_data)
    return post_data[:2000]


def login(page: Page, base_url: str, username: str, password: str) -> None:
    page.goto(urljoin(base_url, "/login/"), wait_until="domcontentloaded")
    user = page.locator("input[name='login_username'], input[type='email']").first
    if not user.count():
        user = page.get_by_label(re.compile("email|username", re.I)).first
    user.fill(username)
    page.locator("input[type='password']").first.fill(password)
    page.get_by_role("button", name=re.compile(r"log ?in|sign ?in", re.I)).first.click()
    page.wait_for_load_state("networkidle")

    text = page.inner_text("body").lower()
    if page.locator("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile']").count():
        sys.exit("ERROR: login hit a captcha")
    if re.search(r"verification code|two-factor|2-step|authenticator|one-time", text):
        sys.exit("ERROR: login requires MFA / verification code")
    if "/login" in urlparse(page.url).path:
        sys.exit("ERROR: still on the login page - check credentials (see debug/ screenshot)")
    print(f"Logged in, landed on {urlparse(page.url).path}")


def report_service_links(page: Page, target: date) -> list[str]:
    """Print links that look like services, flagging ones that mention the target date."""
    links = page.eval_on_selector_all(
        "a[href]", "els => els.map(e => [e.getAttribute('href'), e.innerText.trim()])"
    )
    date_pats = [target.strftime(f) for f in ("%d %b", "%d %B", "%Y-%m-%d", "%d/%m/%Y")]
    date_pats += [f"{target.day} {target.strftime('%b')}", f"{target.day} {target.strftime('%B')}"]
    hits = []
    for href, label in links:
        if not href or not re.search(r"service|plan|roster", href, re.I):
            continue
        flag = "*" if any(p.lower() in label.lower() for p in date_pats) else " "
        print(f"   {flag} {urlparse(href).path}?{urlparse(href).query}  |  {label[:70]!r}")
        if flag == "*":
            hits.append(urljoin(page.url, href))
    return hits


def explore_roster(page: Page, base: str, rec: Recorder) -> None:
    """Open the roster and try its previous/upcoming service switcher."""
    print("\n== roster explore")
    page.goto(base + "/roster/", wait_until="domcontentloaded")
    rec.snapshot(page, "roster_explore")
    change = page.get_by_role("button", name=re.compile("^change$", re.I))
    if not change.count():
        print("  no Change button")
        return
    change.first.click()
    page.wait_for_timeout(1500)
    rec.snapshot(page, "roster_change_open")
    opts = page.locator(".dropdown-menu:visible a, .dropdown-menu:visible li, [role=menuitem]:visible")
    labels = [t.strip() for t in opts.all_inner_texts() if t.strip()][:20]
    print(f"  options: {labels}")
    for want in ("All Services", "Previous"):
        for i, t in enumerate(labels):
            if want.lower() in t.lower():
                try:
                    if not page.locator(".dropdown-menu:visible").count():
                        change.first.click()
                        page.wait_for_timeout(800)
                    page.get_by_text(t, exact=True).first.click()
                    page.wait_for_timeout(2500)
                    rec.snapshot(page, f"roster_{want}")
                except Exception as e:
                    print(f"  click {t!r} failed: {type(e).__name__}")
                break


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--no-manual", action="store_true", help="skip interactive manual mode")
    ap.add_argument("--date", help="YYYY-MM-DD (default: upcoming Sunday)")
    args = ap.parse_args()

    load_dotenv()
    base = os.environ.get("ELVANTO_URL", "").rstrip("/")
    user, pw = os.environ.get("ELVANTO_USERNAME"), os.environ.get("ELVANTO_PASSWORD")
    if not (base and user and pw):
        sys.exit("ERROR: set ELVANTO_URL, ELVANTO_USERNAME, ELVANTO_PASSWORD in .env")
    target = date.fromisoformat(args.date) if args.date else upcoming_sunday()
    print(f"Target date: {target} ({target:%A})")

    DEBUG.mkdir(exist_ok=True)
    rec = Recorder()
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=args.headless,
            executable_path=os.environ.get("CHROMIUM_PATH") or None,  # optional override
        )
        ctx = browser.new_context(viewport={"width": 1400, "height": 1000}, timezone_id="Australia/Sydney")
        page = ctx.new_page()
        page.on("response", rec.on_response)

        login(page, base, user, pw)
        rec.snapshot(page, "after_login")

        explore_roster(page, base, rec)

        hits: list[str] = []
        for path in CANDIDATE_PATHS:
            print(f"\n== {path}")
            try:
                resp = page.goto(base + path, wait_until="domcontentloaded")
                print(f"  status {resp.status if resp else '?'} -> {urlparse(page.url).path}")
            except Exception as e:
                print(f"  failed: {type(e).__name__}")
                continue
            rec.snapshot(page, f"list{path}")
            hits += report_service_links(page, target)

        for url in dict.fromkeys(hits):  # de-dupe, keep order
            print(f"\n== service on {target}: {urlparse(url).path}?{urlparse(url).query}")
            page.goto(url, wait_until="domcontentloaded")
            rec.snapshot(page, "service")
            # Common Elvanto tabs on a service page; click if present.
            for tab in ("Plans", "Plan", "Songs", "Service Plan", "Order of Service"):
                loc = page.get_by_role("link", name=tab, exact=True).or_(
                    page.get_by_role("tab", name=tab, exact=True))
                if loc.count():
                    loc.first.click()
                    rec.snapshot(page, f"service_{tab}")
        if not hits:
            print(f"\nNo links mentioning {target} found automatically.")

        if not args.no_manual and not args.headless:
            print("\nManual mode: click through to the service's song list in the browser."
                  "\nPress Enter to snapshot the current page, or type q + Enter to finish.")
            while input("> ").strip().lower() != "q":
                rec.snapshot(page if not ctx.pages else ctx.pages[-1], "manual")

        browser.close()
    print(f"\nDone. {rec.n} network responses and {rec.snap} snapshots in {DEBUG}/")


if __name__ == "__main__":
    main()
