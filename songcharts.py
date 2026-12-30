"""Number charts for the bass chart web app (docs/).

During each Elvanto run, `sync()` fetches every upcoming song's chart, turns it into the
ChordPro text the chord-chart-to-numbers skill uses, and stores it AES-GCM encrypted under
docs/data/ (the charts carry licensed lyrics and this repo is public). Sources, best first:

  1. Elvanto's ChordPro export of the arrangement - chords are already on their syllables.
  2. The arrangement's PDF chart, read with the skill's own extractor (charts/chart.py).

The preferred PDF is also stored, encrypted, so the app can open the original.
`build_index()` writes docs/data/index.json (titles, keys, sets, playlists - no lyrics).

Local commands (passphrase from CHARTS_PASSPHRASE or .env):

    python songcharts.py list                  # songs, sources, warnings
    python songcharts.py show  "Song title"    # print a chart's ChordPro
    python songcharts.py edit  "Song title"    # fix it in $EDITOR; locks it against re-conversion
    python songcharts.py import "Song title" fixed.cho   # replace with a corrected .cho (e.g. from the skill)
    python songcharts.py unlock "Song title"   # let the next run convert it again
    python songcharts.py build                 # rebuild docs/data/index.json
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import html
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "docs" / "data"
MANIFEST = ROOT / "charts" / "manifest.json"
HISTORY = ROOT / "data" / "history"
PLAYLISTS = ROOT / "data" / "playlists"
LIBRARY = ROOT / "data" / "library.json"
ITERATIONS = 310_000
CONVERTER = 4  # bump when conversion improves, so cached songs are converted again
CHECK = b"equippers-bass-charts"

sys.path.insert(0, str(ROOT / "charts"))
import chart as skill  # noqa: E402  the chord-chart-to-numbers skill's script, unchanged


# ------------------------------------------------------------------ crypto

def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


class Vault:
    """PBKDF2-SHA256 -> AES-256-GCM, matching the browser's WebCrypto code in docs/app.js."""

    def __init__(self, passphrase: str, create: bool = False, fresh: bool = False):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

        path = OUT / "crypto.json"
        self.params = None
        if fresh:  # new salt, written only by save_params() (passphrase change)
            params = {"v": 1, "salt": _b64(os.urandom(16)), "iterations": ITERATIONS}
        elif path.exists():
            params = json.loads(path.read_text())
        elif create:
            params = {"v": 1, "salt": _b64(os.urandom(16)), "iterations": ITERATIONS}
        else:
            raise SystemExit("docs/data/crypto.json is missing - no charts have been encrypted yet")
        kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=base64.b64decode(params["salt"]),
                         iterations=params["iterations"])
        self.aes = AESGCM(kdf.derive(passphrase.encode()))
        if fresh:
            params["check"] = self.encrypt(CHECK)
            self.params = params
        elif "check" in params:
            try:
                assert self.decrypt(params["check"]) == CHECK
            except Exception:
                raise SystemExit("CHARTS_PASSPHRASE doesn't match the one the charts were encrypted with")
        else:
            params["check"] = self.encrypt(CHECK)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(params, indent=1) + "\n")

    def save_params(self) -> None:
        _write_json(OUT / "crypto.json", self.params)

    def encrypt(self, data: bytes) -> dict:
        iv = os.urandom(12)
        return {"iv": _b64(iv), "ct": _b64(self.aes.encrypt(iv, data, None))}

    def decrypt(self, blob: dict) -> bytes:
        return self.aes.decrypt(base64.b64decode(blob["iv"]), base64.b64decode(blob["ct"]), None)


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n")


def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}


def save_manifest(m: dict) -> None:
    _write_json(MANIFEST, dict(sorted(m.items(), key=lambda kv: kv[1].get("title", "").lower())))


def song_path(sid: str) -> Path:
    return OUT / "songs" / f"{sid}.json"


def pdf_path(sid: str) -> Path:
    return OUT / "pdf" / f"{sid}.json"


def save_cho(vault: Vault, sid: str, cho: str) -> None:
    _write_json(song_path(sid), vault.encrypt(json.dumps({"cho": cho}, ensure_ascii=False).encode()))


def load_cho(vault: Vault, sid: str) -> str:
    return json.loads(vault.decrypt(json.loads(song_path(sid).read_text())))["cho"]


# ------------------------------------------------------- ChordPro handling

SECTION_DIR = re.compile(r"^(?:start_of_|so)(\w+)$")
SHORT = {"c": "comment", "ci": "comment", "cb": "comment", "comment_italic": "comment", "comment_box": "comment",
         "highlight": "comment", "t": "title", "st": "subtitle", "sov": "start_of_verse", "soc": "start_of_chorus",
         "sob": "start_of_bridge", "sot": "start_of_tab", "sog": "start_of_grid", "eov": "end", "eoc": "end",
         "eob": "end", "eot": "end", "eog": "end"}


def chord_count(cho: str) -> int:
    return sum(skill.is_chord(c) for c in re.findall(r"\[([^*\]][^\]]*)\]", cho))


def normalise_chordpro(text: str, fallback_key: str | None) -> tuple[str, list[str], dict]:
    """Elvanto's ChordPro export -> the skill's .cho dialect ({section: ..}, {comment: ..}, [*notes])."""
    out, foot, warnings, seen = [], [], [], {}
    meta: dict[str, str] = {}
    in_section = False
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line or line.startswith("#"):
            if out and out[-1] != "":
                out.append("")
            continue
        m = re.match(r"^\{\s*([\w-]+)\s*(?::\s*(.*?))?\s*\}$", line)
        if m:
            name, val = m[1].lower(), (m[2] or "").strip()
            name = SHORT.get(name, name)
            seen[name] = seen.get(name, 0) + 1
            if name in ("title", "key", "tempo", "time"):
                meta.setdefault(name, val)
            elif name in ("subtitle", "artist", "composer", "lyricist", "album"):
                if val:
                    out.append(f"{{subtitle: {val}}}")
            elif name in ("copyright", "ccli", "footer", "ccli_license"):
                if val:
                    foot.append(f"CCLI {val}" if name == "ccli" and val.isdigit() else val)
            elif name == "comment":
                if skill.SECTION.match(val):
                    out += ["", f"{{section: {val.rstrip(':')}}}"]; in_section = True
                elif in_section and out and out[-1].startswith("{section"):
                    out.append(f"{{comment: {val}}}")
                else:
                    out.append(f"[*{val}]")
            elif (s := SECTION_DIR.match(name)) or name == "chorus":
                kind = "chorus" if name == "chorus" else s[1]
                if kind in ("tab", "grid", "abc", "ly", "svg", "textblock"):
                    continue
                out += ["", f"{{section: {val or kind.replace('_', ' ').title()}}}"]; in_section = True
                if name == "chorus":
                    out.append("{comment: repeat}")
            continue  # end_of_*, capo, new_page and other layout directives
        # A bare heading line: "Verse 1", "CHORUS:", "[Bridge]"
        bare = re.sub(r"^\[(.*)\]$", r"\1", line).strip().rstrip(":")
        if skill.SECTION.match(bare) and not skill.is_chord(bare):
            out += ["", f"{{section: {bare}}}"]; in_section = True
            continue
        out.append(line)

    key = meta.get("key") or fallback_key
    if not meta.get("key"):
        warnings.append(f"no key in Elvanto's ChordPro - assumed the arrangement key ({key})" if key else "no key found")
    head = [f"{{title: {meta.get('title', '')}}}"] if meta.get("title") else []
    head += [f"{{key: {key}}}"] if key else []
    head += [f"{{tempo: {meta['tempo']}}}"] if meta.get("tempo") else []
    head += [f"{{time: {meta['time']}}}"] if meta.get("time") else []
    body = "\n".join(out).strip()
    body = re.sub(r"\n{3,}", "\n\n", body)
    cho = "\n".join(head) + "\n\n" + body + "\n" + ("\n" + "\n".join(f"{{footer: {f}}}" for f in foot) + "\n" if foot else "")
    return cho, warnings, seen


# ---- PDF quirks the skill's extractor doesn't handle on its own (patched in here) ----

# Section headings with a badge in front: "V1 VERSE 1", "C CHORUS", "Rf2 REFRAIN".
BADGE = r"(?:[A-Z][a-z]?\d{0,2}\s+(?=[A-Z]{3}))?"
skill.SECTION = re.compile("^" + BADGE + "(?i:" + skill.SECTION.pattern.lstrip("^") + ")")
_find_gutter = skill.find_gutter
skill.find_gutter = lambda lines, width: (lambda g: g - 3 if g else g)(_find_gutter(lines, width))


def _drawn_sharps(page) -> list[dict]:
    """Some chart PDFs draw a sharp as a shape, not a character: a small filled outline with a
    square hole, raised just after a note letter. Return a '#' char for each, so 'G m7' reads 'G#m7'."""
    small = [c for c in page.objects.get("curve", []) + page.objects.get("rect", [])
             if c["x1"] - c["x0"] < 6 and c["bottom"] - c["top"] < 9]
    outlines = [c for c in small if c["object_type"] == "curve" and len(c.get("pts") or []) > 20]
    holes = [c for c in small if c["object_type"] == "rect" or len(c.get("pts") or []) <= 6]
    letters = [ch for ch in page.chars if ch["text"] in "ABCDEFG"]
    out = []
    for o in outlines:
        if not any(h["x0"] >= o["x0"] - .3 and h["x1"] <= o["x1"] + .3 and h["top"] >= o["top"] - .3
                   and h["bottom"] <= o["bottom"] + .3 for h in holes):
            continue  # no square hole: not a sharp (a flat's hole is round)
        near = [ch for ch in letters if -.8 <= o["x0"] - ch["x1"] <= 2.5
                and ch["top"] - 1 <= o["top"] and o["bottom"] <= ch["bottom"] + 1]
        if near:
            l = min(near, key=lambda ch: o["x0"] - ch["x1"])
            out.append({**l, "text": "#", "x0": o["x0"], "x1": max(o["x1"], o["x0"] + .1)})
    return out


class _SharpPage:
    """A pdfplumber page whose words include drawn sharps."""
    def __init__(self, page):
        self._page = page
        self.chars = sorted(page.chars + _drawn_sharps(page), key=lambda c: (c["doctop"], c["x0"]))

    def __getattr__(self, name):
        return getattr(self._page, name)

    def extract_words(self, **kw):
        from pdfplumber.utils import extract_words
        return extract_words(self.chars, **kw)


_page_words = skill.page_words
skill.page_words = lambda page: _page_words(_SharpPage(page))


def _tidy_sections(cho: str) -> str:
    cho = re.sub(r"^\{section: [A-Z][a-z]?\d{0,2}\s+(?=[A-Z]{3})", "{section: ", cho, flags=re.M)
    out = []
    for line in cho.split("\n"):
        # Beat marks (/ and |) merged into a lyric line land mid-word; the chords carry the timing there.
        if not line.startswith(("{", "|", ":", "‖")) and re.sub(r"\[[^\]]*\]|\s", "", line):
            line = re.sub(r" {2,}", " ", re.sub(r"\[\*(?:/+|[|:‖]+)\]", "", line)).strip()
        out.append(line)
    return "\n".join(out)


def extract_pdf(pdf: bytes) -> tuple[str | None, list[str]]:
    """Run the skill's extractor on a PDF; returns (.cho text, warnings)."""
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d) / "chart.pdf", Path(d) / "song.cho"
        src.write_bytes(pdf)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                skill.extract(SimpleNamespace(input=str(src), output=str(dst), columns="auto"))
        except SystemExit as e:
            return None, [str(e)]
        warnings = [l[len("WARNING: "):] for l in buf.getvalue().splitlines() if l.startswith("WARNING:")]
        return (_tidy_sections(dst.read_text(encoding="utf-8")) if dst.exists() else None), warnings


DEG = r"[b#♭♯]?[1-7]"
NUMCHORD = re.compile(rf"^(\()?({DEG})({skill.QUAL}?)(?:/({DEG}))?(\))?$")


def _is_number_chord(t: str) -> bool:
    m = NUMCHORD.match(t)
    return bool(m) and bool(m[1]) == bool(m[5]) and t.count("(") == t.count(")")


def spell(deg: str, one: str) -> str:
    """Scale degree ('b7', '4') -> note name in the key whose 1 is `one` (inverse of the skill's degree())."""
    deg = deg.replace("♭", "b").replace("♯", "#")
    acc, i = deg[:-1], int(deg[-1]) - 1
    letter = "CDEFGAB"[("CDEFGAB".index(one[0]) + i) % 7]
    want = (skill.pitch(one) + skill.MAJOR[i] + (acc == "#") - (acc == "b")) % 12
    for a in ("", "#", "b"):
        if skill.pitch(letter + a) == want:
            return letter + a
    flat = one in ("F", "Bb", "Eb", "Ab", "Db", "Gb")
    return ("C Db D Eb E F Gb G Ab A Bb B" if flat else "C C# D D# E F F# G G# A A# B").split()[want]


def numbers_to_letters(cho: str, key: str) -> tuple[str, int]:
    """[4/6] -> [Ab/C] in Eb. Numbers are read from the key's relative major, like the skill writes them."""
    one = skill.tonic(key, "relative")

    def sub(m):
        t = m[1]
        n = NUMCHORD.match(t)
        if not n or not _is_number_chord(t):
            return m[0]
        letters = spell(n[2], one) + n[3] + (f"/{spell(n[4], one)}" if n[4] else "")
        return f"[({letters})]" if n[1] else f"[{letters}]"
    out, k = re.subn(r"\[([^*\]][^\]]*)\]", sub, cho)
    return out, k


def extract_numbers_pdf(pdf: bytes, fallback_key: str | None) -> tuple[str | None, list[str]]:
    """A Nashville-number PDF has the chord-chart layout with numbers in place of letters: read it with the
    skill's extractor taught to accept numbers as chords, then write the chords out as letters in the key."""
    original = skill.is_chord
    skill.is_chord = lambda t: original(t) or _is_number_chord(t)
    try:
        cho, warnings = extract_pdf(pdf)
    finally:
        skill.is_chord = original
    if not cho:
        return None, warnings
    m = re.search(r"^\{key:\s*(.+?)\}", cho, re.M)
    key = m[1].strip() if m else fallback_key
    if not key:
        return None, warnings + ["numbers chart with no key, can't turn the numbers into chords"]
    if not m:
        warnings.append(f"no key printed on the numbers PDF - assumed {key}")
        cho = _ensure_key(cho, key)
    cho, _ = numbers_to_letters(cho, key)
    return cho, warnings + ["converted from a Nashville numbers PDF"]


def _ensure_key(cho: str, key: str | None) -> str:
    if re.search(r"^\{key:", cho, re.M) or not key:
        return cho
    m = re.search(r"^\{title:.*\}$", cho, re.M)
    at = m.end() if m else 0
    return cho[:at] + ("\n" if at else "") + f"{{key: {key}}}" + ("" if at else "\n") + cho[at:]


KEYNAME = re.compile(r"^\s*([A-G](?:#|b)?m?)\s*$")


def _pick_pdf(charts: list[dict], key: str | None) -> tuple[dict | None, dict | None]:
    """(chart to convert, chart to show) among the arrangement's uploaded PDFs."""
    pdfs = [c for c in charts if c.get("type") == "chart" and str(c.get("data", "")).lower().split("?")[0].endswith(".pdf")]
    nash = [c for c in pdfs if re.search(r"nashville|number", c.get("name", ""), re.I)]
    rest = [c for c in pdfs if c not in nash and not re.search(r"lyric|vocal|lead sheet|melody", c.get("name", ""), re.I)]
    rank = lambda c: (0 if key and c.get("name", "").strip().lower() == key.lower() else
                      1 if re.search(r"chord", c.get("name", ""), re.I) else 2)
    convert = min(rest, key=rank) if rest else None
    return convert, (nash[0] if nash else convert)


def _clean_err(e: Exception) -> str:
    msg = str(e).splitlines()[0] if str(e) else ""
    msg = re.sub(r"https?://\S+|/[\w/.-]*\?\S*", "<url>", msg)[:120]  # no tokens or URLs in public logs
    return f"{type(e).__name__}: {msg}"


# ---------------------------------------------------------- library songs

def library_requests() -> list[dict]:
    """data/library.json: {"songs": ["Praise", {"title": "Goodness of God", "key": "Ab"}]}"""
    if not LIBRARY.exists():
        return []
    out = []
    for s in json.loads(LIBRARY.read_text()).get("songs", []):
        s = {"title": s} if isinstance(s, str) else s
        if s.get("title"):
            out.append(s)
    return out


def past_set_requests() -> list[dict]:
    """Songs from past sets (data/history), newest first, so each gets a chart too."""
    out, seen = [], set()
    for f in sorted(HISTORY.glob("*.json"), reverse=True):
        for svc in json.loads(f.read_text()).get("services", []):
            for x in svc.get("songs", []):
                t = str(x.get("title") or "").strip()
                if t and t.lower() not in seen:
                    seen.add(t.lower())
                    out.append({"title": t, "key": x.get("key"), "past": True})
    return out


def find_library_song(page, origin: str, req: dict) -> dict | None:
    """Find a song in Elvanto's member Songs area and describe it like a roster plan song."""
    from urllib.parse import parse_qs, quote, urlparse as up
    title = req["title"].strip()
    want = title.lower()
    norm = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())

    def open_song(path: str) -> bool:
        r = page.goto(origin + path, wait_until="domcontentloaded", timeout=45_000)
        t = page.title().strip()  # "<Title> • Songs • <Church>"
        return bool(r and r.ok) and norm(t.split(" Songs ")[0]) == norm(title)

    path = f"/songs/{_slug(title)}/"
    if not open_song(path):
        # The Songs page's own search request (an HTML fragment of result rows).
        words = re.sub(r"[^\w\s]", "", title).split()
        tries = [" ".join(words[:3]), max(words, key=len)] if words else []
        rows, path = [], None
        for q in dict.fromkeys(tries):
            r = page.request.get(origin + "/songs/?load_data=1&set_view=search&keywords=" + quote(q),
                                 headers={"X-Requested-With": "XMLHttpRequest"}, timeout=45_000)
            frag = (r.text() if r.ok else "").replace("\\/", "/").replace('\\"', '"')
            for h, inner in re.findall(r'href="(/songs/[^"/?#]+/)"[^>]*>(.*?)</a>', frag, re.S):
                t = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", inner)).split())
                if t and (h, t) not in rows:
                    rows.append((h, t))
            exact = [h for h, t in rows if norm(t) == norm(title)]
            prefix = [h for h, t in rows if norm(t).startswith(norm(title))]  # e.g. "Title (Live)"
            path = exact[0] if exact else prefix[0] if len(prefix) == 1 else None
            if path:
                break
        if not path or not open_song(path):
            print(f"[charts] library '{title}': searched {tries}, found {[t for _, t in rows][:6]}")
            return None

    links = page.eval_on_selector_all("a[href]", "els => els.map(e => [e.getAttribute('href'), e.innerText.trim()])")
    slug = path.strip("/").split("/")[-1]
    pdfs = [(h, t) for h, t in links if h and re.match(rf"^/songs/{re.escape(slug)}/[^?#]+\.pdf$", h, re.I)]
    sid = next((parse_qs(up(h).query).get("id", [None])[0] for h, _ in links if h and h.startswith("/songs/pdf/?")), None)
    names = [t for _, t in pdfs]
    key = req.get("key") or next((t for t in names if KEYNAME.match(t)), None)
    return {"id": sid or "lib-" + slug, "title": title, "key": key, "bpm": None, "meter": None,
            "arrangement": None, "charts": [{"type": "chart", "name": t, "data": h} for h, t in pdfs]}


# ------------------------------------------------------------------- sync

def sync(page, origin: str, services: list[dict], passphrase: str, force: bool = False) -> None:
    """Fetch and convert charts for every song in the upcoming services."""
    vault = Vault(passphrase, create=True)
    manifest = load_manifest()
    songs: dict[str, dict] = {}
    for svc in services:
        for item in ((svc.get("plan") or {}).get("items")) or []:
            song = item.get("song") if isinstance(item, dict) and item.get("type") == "song" else None
            if isinstance(song, dict) and song.get("id") and song.get("title"):
                songs.setdefault(str(song["id"]), song)
    print(f"[charts] {len(songs)} song(s) in upcoming services")
    listed = {r["title"].strip().lower() for r in library_requests()}
    for req in library_requests() + [r for r in past_set_requests() if r["title"].lower() not in listed]:
        want = req["title"].strip().lower()
        known = next((k for k, v in manifest.items() if v.get("title", "").strip().lower() == want
                      and v.get("library")), None)
        if any(s.get("title", "").strip().lower() == want for s in songs.values()):
            continue  # it's in a set already
        if req.get("past") and not force and any(v.get("title", "").strip().lower() == want
                                                 and (v.get("conv") == CONVERTER or v.get("locked") or not v.get("pdf"))
                                                 for v in manifest.values()):
            continue  # past-set song already converted with this version of the converter
        try:
            found = find_library_song(page, origin, req)
        except Exception as e:
            print(f"[charts] library '{req['title']}': lookup failed ({_clean_err(e)})")
            continue
        if not found:
            print(f"[charts] library '{req['title']}': not found in Elvanto's Songs")
            continue
        found["library"] = True
        songs.setdefault(str(found["id"]), found)
        print(f"[charts] library '{req['title']}': found, {len(found['charts'])} PDF(s)" + ("" if known else " (new)"))

    def get(path: str):
        url = path if path.startswith("http") else origin + path
        r = page.request.get(url, timeout=45_000)
        if not r.ok:
            raise RuntimeError(f"HTTP {r.status}")
        return r

    for sid, song in songs.items():
        title = str(song.get("title")).strip()
        charts = [c for c in song.get("charts") or [] if isinstance(c, dict)]
        sig = hashlib.sha256(json.dumps(
            [CONVERTER, song.get("key"), song.get("arrangement"), sorted((c.get("type"), c.get("name"), str(c.get("data")).split("?")[0]) for c in charts)],
            default=str).encode()).hexdigest()[:16]
        entry = manifest.get(sid, {})
        entry.update(title=title, key=song.get("key") or entry.get("key") or None,
                     bpm=str(song.get("bpm") or "") or entry.get("bpm") or None,
                     meter=song.get("meter") or entry.get("meter") or None,
                     arrangement=song.get("arrangement") or entry.get("arrangement") or None)
        if song.get("library"):
            entry["library"] = True
        manifest[sid] = entry
        if entry.get("locked"):
            print(f"[charts] {title}: locked (manually corrected) - kept")
            continue
        if not force and entry.get("sig") == sig and (song_path(sid).exists() or not entry.get("chart")):
            continue

        cho, source, warnings, stored_pdf = None, None, [], False
        try:
            cp = next((c for c in charts if re.search(r"chord ?pro", c.get("name", ""), re.I)), None)
            if cp and cp.get("data"):
                text = get(cp["data"]).text()
                if re.match(r"\s*<(!doctype|html)", text, re.I):
                    warnings.append("Elvanto's ChordPro link returned a web page, not ChordPro")
                else:
                    c, w, seen = normalise_chordpro(text, song.get("key"))
                    n = chord_count(c)
                    print(f"[charts] {title}: ChordPro {n} chords, directives {sorted(seen)}")
                    if n >= 4:
                        cho, source, warnings = c, "chordpro", w

            convert, show = _pick_pdf(charts, song.get("key"))
            show_pdf = None
            if show:
                pdf = show_pdf = get(show["data"]).body()
                if pdf[:4] == b"%PDF":
                    _write_json(pdf_path(sid), vault.encrypt(pdf))
                    stored_pdf = True
            if not cho and convert:
                pdf = pdf if (show is convert and stored_pdf) else get(convert["data"]).body()
                if pdf[:4] == b"%PDF":
                    c, w = extract_pdf(pdf)
                    if c and chord_count(c) >= 4:
                        assumed = convert.get("name") if KEYNAME.match(convert.get("name", "")) else song.get("key")
                        if not re.search(r"^\{key:", c, re.M):
                            w.append(f"no key printed on the PDF - assumed {assumed}")
                        cho, source, warnings = _ensure_key(c, assumed), "pdf", w
                        print(f"[charts] {title}: PDF '{convert.get('name')}' {chord_count(c)} chords"
                              + (f", {len(w)} warning(s)" if w else ""))
                    else:
                        print(f"[charts] {title}: PDF '{convert.get('name')}' had no readable chords")
            if not cho and show is not None and show is not convert and stored_pdf:
                c, w = extract_numbers_pdf(show_pdf, song.get("key"))
                if c and chord_count(c) >= 4:
                    cho, source, warnings = c, "numbers-pdf", w
                    print(f"[charts] {title}: numbers PDF '{show.get('name')}' {chord_count(c)} chords")
                else:
                    print(f"[charts] {title}: numbers PDF '{show.get('name')}' had no readable numbers")
        except Exception as e:  # one bad song mustn't stop the others (or the set list)
            print(f"[charts] {title}: failed ({_clean_err(e)})")
            continue

        if cho:
            save_cho(vault, sid, cho)
        elif song_path(sid).exists():
            song_path(sid).unlink()
        if not stored_pdf and pdf_path(sid).exists():
            pdf_path(sid).unlink()
        entry.update(chart="cho" if cho else None, pdf=stored_pdf, source=source, warnings=warnings, sig=sig, conv=CONVERTER,
                     updated=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        if not cho:
            print(f"[charts] {title}: no number chart" + (" (PDF stored)" if stored_pdf else ""))
    save_manifest(manifest)


# ------------------------------------------------------------------ index

def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def build_index() -> None:
    manifest = load_manifest()
    by_title = {v["title"].strip().lower(): k for k, v in manifest.items() if v.get("title")}
    songs = {k: {f: v.get(f) for f in ("title", "key", "bpm", "meter", "arrangement", "chart", "pdf", "source", "warnings")}
             for k, v in manifest.items()}

    def ref(s) -> dict:
        s = {"title": s} if isinstance(s, str) else s
        sid = str(s.get("id") or by_title.get(str(s.get("title", "")).strip().lower()) or "t-" + _slug(str(s.get("title", ""))))
        songs.setdefault(sid, {"title": s.get("title"), "key": s.get("key"), "chart": None, "pdf": False})
        return {"id": sid, "title": s.get("title") or songs[sid]["title"], "key": s.get("key") or songs[sid].get("key")}

    sets = []
    for f in sorted(HISTORY.glob("*.json"), reverse=True):
        d = json.loads(f.read_text())
        sets.append({"date": d["service_date"], "status": d.get("status"), "services": [
            {"name": s.get("name"), "start_time": s.get("start_time"), "songs": [ref(x) for x in s.get("songs", [])]}
            for s in d.get("services", [])]})
    playlists = []
    for f in sorted(PLAYLISTS.glob("*.json")):
        d = json.loads(f.read_text())
        playlists.append({"slug": _slug(f.stem), "name": d.get("name", f.stem), "songs": [ref(x) for x in d.get("songs", [])]})
    body = {"songs": songs, "sets": sets, "playlists": playlists}
    path = OUT / "index.json"
    if path.exists():  # keep the old timestamp when nothing else changed, so runs don't make empty commits
        old = json.loads(path.read_text())
        if {k: v for k, v in old.items() if k != "generated_at"} == body:
            return
    _write_json(path, {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **body})


# -------------------------------------------------------------------- CLI

def _find(manifest: dict, q: str) -> str:
    if q in manifest:
        return q
    hits = [k for k, v in manifest.items() if q.lower() in v.get("title", "").lower()]
    if len(hits) != 1:
        raise SystemExit(f"{'No' if not hits else 'Several'} songs match {q!r}" +
                         (": " + ", ".join(manifest[h]["title"] for h in hits) if hits else ""))
    return hits[0]


def rotate(old: str, new: str) -> int:
    """Re-encrypt every chart and PDF with a new passphrase. All-or-nothing: everything is
    decrypted first, and nothing is written unless every file decrypts with the old passphrase."""
    if not new or len(new) < 8:
        raise SystemExit("The new passphrase must be at least 8 characters")
    if new == old:
        raise SystemExit("The new passphrase is the same as the current one")
    src = Vault(old)  # exits if the old passphrase is wrong
    files = sorted((OUT / "songs").glob("*.json")) + sorted((OUT / "pdf").glob("*.json"))
    plain = {}
    for f in files:
        try:
            plain[f] = src.decrypt(json.loads(f.read_text()))
        except Exception:
            raise SystemExit(f"Couldn't decrypt {f.relative_to(ROOT)} with the current passphrase - nothing changed")
    dst = Vault(new, fresh=True)
    for f, data in plain.items():
        _write_json(f, dst.encrypt(data))
    dst.save_params()
    Vault(new)  # read back: the new crypto.json must accept the new passphrase
    for f in files:
        assert dst.decrypt(json.loads(f.read_text())) == plain[f]
    return len(files)


_KEEP = re.compile(r"^(?:intro|verse|chorus|pre|bridge|tag|outro|ending|interlude|instrumental|turnaround|vamp|"
                   r"refrain|coda|key|tempo|bpm|capo|add|sus|maj|min|dim|aug|no|omit|x\d+|\d+x)\W*$", re.I)


def _mask(text: str) -> str:
    """Hide lyric words for public logs; keep chords, marks, section words and anything with a digit."""
    def one(w):
        core = w.strip("()[]{}.,:;!?\"'")
        if not core or skill.is_chord(core) or skill.MARK.match(w) or _KEEP.match(core) or re.search(r"\d", w):
            return w
        return re.sub(r"[A-Za-z]", "x", w)
    return re.sub(r"\S+", lambda m: one(m[0]), text)


def inspect(vault: Vault, sid: str, entry: dict) -> None:
    """Print a song's chart and its PDF's raw lines with lyrics masked, to debug a conversion."""
    print({k: entry.get(k) for k in ("title", "key", "source", "warnings", "locked")})
    if song_path(sid).exists():
        print("---- .cho (lyrics masked)")
        for line in load_cho(vault, sid).splitlines():
            d = re.match(r"^\{(\w+):\s*(.*)\}$", line)
            if d:
                show = d[1] in ("section", "comment", "key", "tempo", "time")
                print(f"{{{d[1]}: {_mask(d[2]) if show else '…'}}}")
                continue
            print(re.sub(r"(\[[^\]]*\])|([^\[]+)", lambda m: m[1] or _mask(m[2]), line))
    if pdf_path(sid).exists():
        import pdfplumber
        print("---- PDF lines: y, x, size, flags | text (lyrics masked) | chord line?")
        with pdfplumber.open(io.BytesIO(vault.decrypt(json.loads(pdf_path(sid).read_text())))) as pdf:
            if os.environ.get("INSPECT_CHARS"):  # glyphs without text (e.g. a ♯ drawn as a shape)
                pg = pdf.pages[0]
                small = [o for o in pg.objects.get("curve", []) + pg.objects.get("line", []) + pg.objects.get("rect", [])
                         if o["x1"] - o["x0"] < 12 and o["bottom"] - o["top"] < 16 and 170 < o["bottom"] < 215]
                for o in small[:12]:
                    print("small glyph:", o["object_type"], round(o["x0"], 1), round(o["x1"], 1), round(o["top"], 1), round(o["bottom"], 1),
                          "fill" if o.get("fill") else "", "stroke" if o.get("stroke") else "", len(o.get("pts") or []), [(round(x, 1), round(y, 1)) for x, y in (o.get("pts") or [])][:14])
                print("all small glyphs p1:", len([o for o in pg.objects.get("curve", []) if o["x1"] - o["x0"] < 12 and o["bottom"] - o["top"] < 16]))
                print("non-ascii chars p1:", sorted({(c["text"], c["fontname"].split("+")[-1][:18]) for c in pg.chars if not c["text"].isascii() or not c["text"].isprintable()})[:20])
            for n, page in enumerate(pdf.pages):
                print(f"== page {n + 1} ({page.width:.0f}x{page.height:.0f})")
                for l in skill.to_lines(skill.page_words(page)):
                    fonts = {w["fontname"].split("+")[-1] for w in l["words"]}
                    flags = ("B" if l["bold"] else "") + ("I" if any(re.search("italic|oblique", f, re.I) for f in fonts) else "")
                    words = "  ".join(f"{_mask(w['text'])}@{w['x0']:.0f}" for w in l["words"])
                    if os.environ.get("INSPECT_CHARS") and flags.startswith("B") and l["bottom"] < 260 and n == 0:
                        for w in l["words"]:  # chord font only: no lyrics here
                            print("        chars:", [(c["text"], f"U+{ord(c['text'][0]):04X}" if c["text"] else "", round(c["x0"]), round(c["x1"]), round(c["bottom"], 1), round(c["size"], 1), c["fontname"].split("+")[-1][:18]) for c in w["chars"]])
                    print(f"{l['bottom']:6.1f} {l['x0']:5.0f} {l['size']:4.1f} {flags:2} | {words} | "
                          f"{'CHORDS' if skill.read_tokens(l) else ''}{' SECTION' if skill.SECTION.match(l['text']) else ''}")


def _passphrase() -> str:
    with contextlib.suppress(ImportError):
        from dotenv import load_dotenv
        load_dotenv()
    p = os.environ.get("CHARTS_PASSPHRASE")
    if not p:
        raise SystemExit("Set CHARTS_PASSPHRASE (in .env or the environment)")
    return p


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list"); sub.add_parser("build")
    sub.add_parser("rotate", help="re-encrypt everything: CHARTS_PASSPHRASE -> CHARTS_PASSPHRASE_NEW")
    for c in ("show", "edit", "unlock", "inspect"):
        sub.add_parser(c).add_argument("song")
    imp = sub.add_parser("import"); imp.add_argument("song"); imp.add_argument("file")
    a = ap.parse_args()
    m = load_manifest()

    if a.cmd == "rotate":
        n = rotate(_passphrase(), os.environ.get("CHARTS_PASSPHRASE_NEW", ""))
        print(f"Re-encrypted {n} file(s) with the new passphrase. Now set CHARTS_PASSPHRASE to it."); return
    if a.cmd == "build":
        build_index(); print("docs/data/index.json rebuilt"); return
    if a.cmd == "list":
        for k, v in m.items():
            flag = "locked " if v.get("locked") else ""
            print(f"{v['title'][:38]:38} {v.get('key') or '':4} {flag}{v.get('source') or 'no chart':9} "
                  f"{'pdf ' if v.get('pdf') else ''}{'; '.join(v.get('warnings') or [])[:60]}")
        return
    sid = _find(m, a.song)
    if a.cmd == "unlock":
        m[sid]["locked"] = False; m[sid]["sig"] = None; save_manifest(m)
        print(f"{m[sid]['title']} will be converted again on the next run"); return
    vault = Vault(_passphrase())
    if a.cmd == "show":
        print(load_cho(vault, sid)); return
    if a.cmd == "inspect":
        inspect(vault, sid, m[sid]); return
    if a.cmd == "edit":
        with tempfile.NamedTemporaryFile("w+", suffix=".cho", delete=False, encoding="utf-8") as t:
            t.write(load_cho(vault, sid) if song_path(sid).exists() else f"{{title: {m[sid]['title']}}}\n{{key: {m[sid].get('key') or ''}}}\n")
        subprocess.call([os.environ.get("EDITOR", "nano"), t.name])
        cho = Path(t.name).read_text(encoding="utf-8"); os.unlink(t.name)
    else:
        cho = Path(a.file).read_text(encoding="utf-8")
    save_cho(vault, sid, cho)
    m[sid].update(chart="cho", locked=True, source="manual", warnings=[])
    save_manifest(m); build_index()
    print(f"Saved and locked {m[sid]['title']} ({chord_count(cho)} chords). Commit docs/ and charts/ to publish.")


if __name__ == "__main__":
    main()
