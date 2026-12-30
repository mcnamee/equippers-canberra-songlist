#!/usr/bin/env python3
"""Convert a chord chart PDF to a number chart.

  chart.py extract IN.pdf -o song.cho [--columns 1|2]   PDF -> editable ChordPro text
  chart.py render song.cho -o index.html [--key B] [--minor relative|tonic] [--show bass|full]
  chart.py pdf index.html -o song.pdf                    A4 PDF through headless Chrome

song.cho is ChordPro: {title: ..}, {key: ..}, {section: VERSE 1}, [B/D#]lyric, [*(note)],
and bar lines written as  | [B/D#] [E2] . . | [F#7sus] :||
"""
import argparse, html, re, shutil, statistics, subprocess, sys
from collections import Counter
from pathlib import Path

NOTE = r"[A-G](?:#|b|♯|♭)?"
QUAL = r"(?:maj|min|dim|aug|sus|add|omit|no|alt|m|M|Δ|°|ø|o|\+|-|#|b|♯|♭|\d|\(|\)|,)*"
CHORD = re.compile(rf"^(\()?({NOTE})({QUAL}?)(?:/({NOTE}))?(\))?$")
MARK = re.compile(r"^(?:[|:‖]+|\.|/|//+|%|-|–|—|x\d+|\d+x|\(x\d+\)|\(\d+x\)|N\.?C\.?|\d+[.)]|→|>)$", re.I)
SECTION = re.compile(
    r"^[\[(]?(intro|verse|vs|v\d|chorus|pre[- ]?chorus|post[- ]?chorus|bridge|tag|turn ?around|instrumental|"
    r"inst|interlude|outro|ending|end|refrain|vamp|break ?down|break|channel|hook|coda|rap|solo|misc)\b"
    r"[\s\dA-Dx.:()\]&/-]*$", re.I)
FOOT = re.compile(r"(CCLI|©|\(c\) ?\d{4}|copyright|all rights reserved)", re.I)
KEY = re.compile(r"\bkey\b(?: of)?\s*[-–:=]?\s*(" + NOTE + r"\s*(?:minor|min|m(?!aj))?)(?![a-z])", re.I)


# ---------- chords -> numbers ----------
SEMI = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)
MAJOR = [0, 2, 4, 5, 7, 9, 11]
USUAL = {"1", "2", "3", "4", "5", "6", "7", "b2", "b3", "#4", "b5", "b6", "b7", "#1", "#2", "#5"}
BY_SEMI = ["1", "b2", "2", "b3", "3", "4", "#4", "5", "b6", "6", "b7", "7"]


def norm(n):
    return n.replace("♯", "#").replace("♭", "b")


def pitch(n):
    n = norm(n)
    return (SEMI[n[0]] + (n[1:] == "#") - (n[1:] == "b")) % 12


def parse_key(k):
    m = re.match(rf"({NOTE})\s*(m(?!aj)|min|minor)?", k.strip())
    if not m:
        sys.exit(f"Can't read the key {k!r}")
    return norm(m[1]), bool(m[2])


def tonic(key, minor_mode):
    """The note that is called 1. A minor key is numbered from its relative major by default."""
    root, minor = parse_key(key)
    if minor and minor_mode == "relative":
        letter = "CDEFGAB"[("CDEFGAB".index(root[0]) + 2) % 7]
        want = (pitch(root) + 3) % 12
        for acc in ("", "#", "b"):
            if pitch(letter + acc) == want:
                return letter + acc
    return root


def degree(n, one):
    n = norm(n)
    d = ("CDEFGAB".index(n[0]) - "CDEFGAB".index(one[0])) % 7
    semis = (pitch(n) - pitch(one)) % 12
    diff = (semis - MAJOR[d] + 6) % 12 - 6
    name = {0: "", 1: "#", -1: "b"}.get(diff, "?") + str(d + 1)
    return name if name in USUAL else BY_SEMI[semis]


def split_quality(q):
    """'m7(4)' -> ('m', '7(4)'): the minor sign stays on the line, the rest is raised."""
    m = re.match(r"^(min|m(?!aj)|-)?(.*)$", q)
    return ("m" if m[1] else ""), m[2]


def is_chord(t):
    m = CHORD.match(t)
    if not m or bool(m[1]) != bool(m[5]):   # an outer bracket must be closed
        # 'F#(4)' ends in ')' that belongs to the quality
        m2 = re.match(rf"^{NOTE}{QUAL}(?:/{NOTE})?$", t)
        return bool(m2) and t.count("(") == t.count(")")
    return t.count("(") == t.count(")")


def chord_parts(t):
    wrap = t.startswith("(") and t.endswith(")")
    if wrap:
        t = t[1:-1]
    m = re.match(rf"^({NOTE})({QUAL}?)(?:/({NOTE}))?$", t)
    return wrap, m[1], m[2], m[3]


def number(t, one):
    """Plain-text number, used in reports."""
    wrap, r, q, b = chord_parts(t)
    m, ext = split_quality(q)
    s = degree(r, one) + m + (f"^{ext}" if ext else "") + (f"/{degree(b, one)}" if b else "")
    return f"({s})" if wrap else s


def bass(t, one):
    wrap, r, _, b = chord_parts(t)
    s = degree(b or r, one)
    return f"({s})" if wrap else s


# ---------- PDF -> ChordPro ----------
def page_words(page):
    ws = page.extract_words(extra_attrs=["fontname", "size"], x_tolerance_ratio=0.15,
                            return_chars=True, keep_blank_chars=False)
    ws = [w for w in ws if w["text"].strip()]
    ws.sort(key=lambda w: (w["x0"], w["top"]))
    out, used = [], set()
    # Join pieces split by a font change: a raised '7sus' belongs to the 'F#' it touches.
    for i, w in enumerate(ws):
        if i in used:
            continue
        w = dict(w)
        grew = True
        while grew:
            grew = False
            for j in range(i + 1, len(ws)):
                v = ws[j]
                if j in used or v["x0"] < w["x1"] - 1.5:
                    continue
                if v["x0"] > w["x1"] + 1.2:
                    break
                mid = (v["top"] + v["bottom"]) / 2
                raised = v["size"] < w["size"] * .92 and w["top"] - .5 * w["size"] < mid < w["bottom"]
                level = abs(v["bottom"] - w["bottom"]) < 1.5
                if raised or level:
                    used.add(j)
                    w["text"] += v["text"]; w["x1"] = v["x1"]; w["chars"] = w["chars"] + v["chars"]
                    grew = True
                    break
        out.append(w)
    return out


def to_lines(words):
    lines = []
    for w in sorted(words, key=lambda w: (w["bottom"], w["x0"])):
        for l in reversed(lines[-4:]):
            if abs(l["bottom"] - w["bottom"]) < max(1.5, .2 * w["size"]):
                l["words"].append(w)
                break
        else:
            lines.append(dict(bottom=w["bottom"], words=[w]))
    for l in lines:
        l["words"].sort(key=lambda w: w["x0"])
        l["text"] = " ".join(w["text"] for w in l["words"])
        l["size"] = max(w["size"] for w in l["words"])
        l["x0"] = l["words"][0]["x0"]
        l["bold"] = all("bold" in w["fontname"].lower() for w in l["words"])
    return lines


def find_gutter(lines, width):
    """x of a two-column gutter, or None. Needs section headings starting on both sides."""
    heads = [l for l in lines for l in split_heads(l)]
    right = [x for x in heads if .4 * width < x < .7 * width]
    left = [x for x in heads if x < .3 * width]
    if not right or not left:
        return None
    g = min(right) - 4
    crossing = sum(any(w["x0"] < g - 2 and w["x1"] > g + 2 for w in l["words"]) for l in lines)
    return g if crossing <= .1 * len(lines) else None


def split_heads(line):
    """x positions in a line where a section heading starts after a clear gap."""
    ws, xs = line["words"], []
    for i, w in enumerate(ws):
        if i and w["x0"] - ws[i - 1]["x1"] < 3 * w["size"]:
            continue
        run = [w["text"]]
        for v in ws[i + 1:]:
            if v["x0"] - ws[ws.index(v) - 1]["x1"] > 3 * v["size"]:
                break
            run.append(v["text"])
        if SECTION.match(" ".join(run)):
            xs.append(w["x0"])
    return xs


def read_tokens(line):
    """Chord-line tokens [(kind, text, x)], or None when the line isn't a chord line."""
    out, chords, i, ws = [], 0, 0, line["words"]
    while i < len(ws):
        t, x = ws[i]["text"], ws[i]["x0"]
        glued = re.match(r"^([|:‖]+)(.+)$", t)
        if glued and is_chord(glued[2]):
            out += [("mark", glued[1], x), ("chord", glued[2], x)]; chords += 1
        elif is_chord(t):
            out.append(("chord", t, x)); chords += 1
        elif MARK.match(t):
            out.append(("mark", t, x))
        elif t.startswith("("):
            run = [t]
            while not run[-1].endswith(")") and i + 1 < len(ws):
                i += 1; run.append(ws[i]["text"])
            if not run[-1].endswith(")"):
                return None
            out.append(("note", " ".join(run), x))
        elif "italic" in ws[i]["fontname"].lower() or "oblique" in ws[i]["fontname"].lower():
            out.append(("note", t, x))
        else:
            return None
        i += 1
    bars = any("|" in t for k, t, _ in out if k == "mark")
    return out if chords or bars else None


def tag(kind, t):
    return f"[{t}]" if kind == "chord" else f"[*{t}]"


def merge(tokens, lyric):
    """Put each chord into the lyric line at the letter it sits above."""
    pieces = []                                  # (x, order, text, glue)
    words = lyric["words"]
    marks = sorted([(x, tag(k, t)) for k, t, x in tokens])
    out, mi = [], 0
    for w in words:
        tol = .18 * w["size"]
        while mi < len(marks) and marks[mi][0] < w["x0"] - tol:
            out.append(" " + marks[mi][1] + " "); mi += 1
        if w["text"] in "-–—" and out:           # 'be - cause' -> 'be-cause', kept whole
            out.append("\0-\0"); continue
        s = ""
        for c in w["chars"]:
            while mi < len(marks) and marks[mi][0] < c["x0"] + (c["x1"] - c["x0"]) * .6 and marks[mi][0] < w["x1"] - tol:
                s += marks[mi][1]; mi += 1
            s += c["text"]
        out.append(" " + s + " ")
    out += [" " + m + " " for _, m in marks[mi:]]
    s = "".join(out)
    s = re.sub(r"\s*\0-\0\s*", "-", s)
    return re.sub(r"\s+", " ", s).strip()


def alone(tokens):
    bars = any("|" in t for k, t, _ in tokens if k == "mark")
    s = " ".join(t if k == "mark" and bars else tag(k, t) for k, t, _ in tokens)
    return s if not bars or s.startswith(("|", ":", "‖")) else "| " + s


def extract(a):
    import pdfplumber
    warn, lines = [], []
    with pdfplumber.open(a.input) as pdf:
        for n, page in enumerate(pdf.pages):
            words = page_words(page)
            ls = to_lines(words)
            g = None
            if a.columns != "1":
                g = find_gutter(ls, page.width) or (page.width / 2 if a.columns == "2" else None)
            if g:
                first = min((l["bottom"] for l in ls if split_heads(l)), default=0) - 1
                foot = min((l["bottom"] for l in ls if FOOT.search(l["text"]) and l["bottom"] > page.height * .5), default=1e9) - 1
                top = [w for w in words if w["bottom"] < first]
                mid = [w for w in words if first <= w["bottom"] < foot]
                end = [w for w in words if w["bottom"] >= foot]
                groups = [top, [w for w in mid if w["x0"] < g], [w for w in mid if w["x0"] >= g], end]
                warn.append(f"page {n+1}: read as two columns")
            else:
                groups = [words]
            for gi, grp in enumerate(groups):
                for l in to_lines(grp):
                    l["block"] = (n, gi); lines.append(l)
    if not lines:
        sys.exit("No text in this PDF (probably a scan). Look at the pages and write the .cho file by hand.")

    # Header: everything before the first section heading or chord line.
    start = next((i for i, l in enumerate(lines) if SECTION.match(l["text"]) or
                  (read_tokens(l) and not KEY.search(l["text"]) and l["size"] < max(x["size"] for x in lines))), 0)
    head, body = lines[:start], lines[start:]
    # A cue printed beside the first heading can sort above it.
    cues = []
    while head and re.match(r"^\(.*\)$", head[-1]["text"]) and body and body[0]["bottom"] - head[-1]["bottom"] < body[0]["size"] \
            and body[0]["block"] == head[-1]["block"]:
        cues.insert(0, head.pop()); 
    body = cues + body
    out = []
    title = max(head, key=lambda l: l["size"]) if head else None
    out.append(f"{{title: {title['text'] if title else Path(a.input).stem}}}")
    joined = " | ".join(l["text"] for l in head)
    info = " | ".join(l["text"] for l in head if "original key" not in l["text"].lower())
    k = KEY.search(info)
    if k:
        out.append(f"{{key: {re.sub(r'\s+', '', k[1]).replace('minor', 'm').replace('min', 'm')}}}")
    else:
        warn.append("no key found in the header: add {key: ..} to the .cho file or pass --key")
    for name, rx in (("tempo", r"(?:tempo|bpm)\s*[-–:=]?\s*(\d{2,3})|(\d{2,3})\s*bpm"), ("time", r"\b(\d{1,2}/(?:2|4|8|16))\b")):
        m = re.search(rx, joined, re.I)
        if m:
            out.append(f"{{{name}: {next(x for x in m.groups() if x)}}}")
    for l in head:
        if l is not title and not KEY.search(l["text"]) and not re.search(r"tempo|bpm", l["text"], re.I) or \
                (l is not title and "original key" in l["text"].lower()):
            out.append(f"{{subtitle: {l['text']}}}")

    i, foot, body_size = 0, [], statistics.median(l["size"] for l in body) if body else 0
    while i < len(body):
        l = body[i]
        nxt = body[i + 1] if i + 1 < len(body) else None
        if foot or (FOOT.search(l["text"]) and l["size"] <= body_size):
            if not SECTION.match(l["text"]):
                foot.append(l["text"]); i += 1; continue
        cue = re.match(r"^\(.*\)$", l["text"])
        if cue and nxt and SECTION.match(nxt["text"]) and nxt["bottom"] - l["bottom"] < nxt["size"]:
            out += ["", f"{{section: {nxt['text']}}}", f"{{comment: {l['text'].strip('()')}}}"]; i += 2; continue
        sec = SECTION.match(l["text"])
        if sec:
            out += ["", f"{{section: {l['text'].strip('[]: ')}}}"]; i += 1; continue
        toks = read_tokens(l)
        if toks:
            bars = any("|" in t for k_, t, _ in toks if k_ == "mark")
            # A chord line over a lyric merges into it, even when it ends in bar marks ("2 / 6 / | 1 / 4");
            # only a line that starts with a bar is a bars-only line.
            if (not bars or not toks[0][1].startswith(("|", ":", "‖"))) and nxt and nxt["block"] == l["block"] and nxt["bottom"] - l["bottom"] < 2.2 * l["size"] \
                    and not SECTION.match(nxt["text"]) and not read_tokens(nxt) and not FOOT.search(nxt["text"]):
                out.append(merge(toks, nxt)); i += 2; continue
            out.append(alone(toks)); i += 1; continue
        out.append(merge([], l)); i += 1
    if foot:
        out += [""] + [f"{{footer: {t}}}" for t in foot]
    Path(a.output).write_text("\n".join(out) + "\n", encoding="utf-8")

    # Every chord in the PDF must reach the .cho file.
    want = Counter(t for l in body for k_, t, _ in (read_tokens(l) or []) if k_ == "chord")
    got = Counter(re.findall(r"\[([^*\]][^\]]*)\]", "\n".join(out)))
    if want != got:
        warn.append(f"chord count differs: PDF {sum(want.values())}, .cho {sum(got.values())}")
    print(f"{sum(got.values())} chords, {sum(o.startswith('{section') for o in out)} sections -> {a.output}")
    for w in warn:
        print("WARNING:", w)


# ---------- ChordPro -> HTML ----------
E = html.escape
ACC = lambda s: s.replace("b", "♭").replace("#", "♯")


def chord_html(t, one):
    wrap, r, q, b = chord_parts(t)
    m, ext = split_quality(q)
    num = ACC(degree(r, one)) + m + (f"<sup>{E(ACC_ext(ext))}</sup>" if ext else "") + (f"/{ACC(degree(b, one))}" if b else "")
    low, note = ACC(degree(b or r, one)), pretty(b or r)      # what a bass plays: the slash note, else the root
    if wrap:
        num, low, note = f"({num})", f"({low})", f"({note})"
    return (f'<b class="n"><span class="bass">{low}</span><span class="full">{num}</span></b>'
            f'<i class="c"><span class="bass">{E(note)}</span><span class="full">{E(pretty(t))}</span></i>')


def ACC_ext(s):
    return re.sub(r"b(?=\d)", "♭", s).replace("#", "♯")


def pretty(t):
    return re.sub(r"(?<=[A-G])b", "♭", ACC_ext(t)).replace("#", "♯")


def tag_html(t, one):
    if t.startswith("*"):
        return f'<em>{E(t[1:])}</em>'
    return chord_html(t, one) if is_chord(t) else f'<b class="n">{E(t)}</b>'


def lyric_html(line, one):
    """Each word stays whole; chords ride above the syllable they belong to, so lines can wrap."""
    words, glued = [], False
    for w in re.findall(r"(?:\[[^\]]*\]|[^\s\[])+", line):
        segs = re.findall(r"((?:\[[^\]]*\])*)([^\[]*)", w)
        h = ""
        for tags, text in segs:
            tags = re.findall(r"\[([^\]]*)\]", tags)
            if not tags and not text:
                continue
            top = "".join(f"<span>{tag_html(t, one)}</span>" for t in tags)
            top = f'<span class="t">{top}</span>' if top else ""
            h += f'<span class="s">{top}<span class="l">{E(text)}</span></span>'
        lone = not re.sub(r"\[[^\]]*\]", "", w)
        if lone and words and not glued:          # a chord held after a word wraps with that word
            words[-1] = words[-1][:-7] + h + "</span>"
        else:
            words.append(f'<span class="w">{h}</span>')
        glued = lone
    has = "[" in line
    only = has and not re.sub(r"\[[^\]]*\]|\s", "", line)
    return f'<p class="ly{"" if has else " plain"}{" only" if only else ""}">{" ".join(words)}</p>'


def bars_html(line, one):
    toks = re.findall(r"\[[^\]]*\]|[|:‖]+|[^\s\[|:‖]+", line)
    cells, cur, start = [], [], ""
    for t in toks:
        if re.match(r"^[|:‖]+$", t):
            if cur:
                cells.append((start, cur, ":" if t.startswith(":") else ""))
                cur, start = [], ""
            if t.endswith(":"):
                start = ":"
        else:
            cur.append(t)
    if cur:
        cells.append((start, cur, ""))
    h = ""
    for s, c, e in cells:
        inner = "".join(f"<span>{tag_html(t[1:-1], one)}</span>" if t[0] == "[" else f'<span class="d">{E(t)}</span>' for t in c)
        cls = " rs" if s else ""
        cls += " re" if e else ""
        lab = '<u>Repeat from here</u>' if s else ('<u>Repeat</u>' if e else "")
        h += f'<li class="bar{cls}">{lab}{inner}</li>'
    return f'<ol class="bars">{h}</ol>'


def render(a):
    text = Path(a.input).read_text(encoding="utf-8")
    meta, subs, foot, secs = {}, [], [], []
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"^\{(\w+):\s*(.*)\}$", line)
        if m:
            k, v = m[1].lower(), m[2]
            if k == "section": secs.append([v, "", []])
            elif k == "comment" and secs: secs[-1][1] = v
            elif k == "subtitle": subs.append(v)
            elif k == "footer": foot.append(v)
            else: meta[k] = v
        elif line:
            if not secs:
                secs.append(["", "", []])
            secs[-1][2].append(line)
    key = a.key or meta.get("key")
    chords = [c for c in re.findall(r"\[([^*\]][^\]]*)\]", text)]
    bad = sorted({c for c in chords if not is_chord(c)})
    chords = [c for c in chords if is_chord(c)]

    def fit(one):
        return sum(degree(chord_parts(c)[1], one) in "1234567" for c in chords) / max(1, len(chords))
    # Score majors by how many roots are in the key, then by how often 1, 4 and 5 are major chords.
    def score(one):
        s = 0
        for c in chords:
            _, r, q, _ = chord_parts(c)
            d, minor = degree(r, one), bool(split_quality(q)[0])
            s += (d in ("1", "4", "5") and not minor) * 2 + (d in ("2", "3", "6") and minor) * 2 - (len(d) > 1) * 2 + (d == "1")
        return s
    best = max(["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"], key=score) if chords else "C"
    if not key:
        sys.exit(f"No key given. The chords look like {best} major (or its relative minor). Confirm, then pass --key.")
    one = tonic(key, a.minor)
    minor = parse_key(key)[1]

    body = ""
    for name, cue, lines in secs:
        h = "".join(bars_html(l, one) if l[0] in "|:‖" else lyric_html(l, one) for l in lines)
        t = f"<h2>{E(name.capitalize() if name.isupper() else name)}" + (f" <em>{E(cue)}</em>" if cue else "") + "</h2>" if name else ""
        body += f"<section>{t}{h}</section>\n"
    flat = one in ("F", "Bb", "Eb", "Ab", "Db", "Gb", "Cb")
    names = "C Db D Eb E F Gb G Ab A Bb B".split() if flat else "C C# D D# E F F# G G# A A# B".split()
    scale = []
    for i, s in enumerate(MAJOR):                 # spell each step on its own letter
        L = "CDEFGAB"[("CDEFGAB".index(one[0]) + i) % 7]
        want = (pitch(one) + s) % 12
        scale.append(next((L + x for x in ("", "#", "b") if pitch(L + x) == want), names[want]))
    if minor and a.minor == "tonic":
        steps = "".join(f"<li><b>{ACC(degree(n, one))}</b>{pretty(n)}</li>" for n in
                        [one] + [scale_note(one, i, s) for i, s in ((1, 2), (2, 3), (3, 5), (4, 7), (5, 8), (6, 10))])
    else:
        steps = "".join(f"<li><b>{i+1}</b>{pretty(n)}</li>" for i, n in enumerate(scale))
    facts = [f"Key of {pretty(parse_key(key)[0])}{' minor' if minor else ''}"]
    if meta.get("tempo"): facts.append(f"{meta['tempo']} bpm")
    if meta.get("time"): facts.append(meta["time"])
    if minor: facts.append(f"numbered from {pretty(one)}" + (" (relative major)" if a.minor == "relative" else ""))
    title = meta.get("title", "Song")
    page = (Path(__file__).parent.parent / "assets/template.html").read_text(encoding="utf-8")
    for k, v in dict(TITLE=E(title), SHOW=a.show, FACTS="".join(f"<span>{E(f)}</span>" for f in facts), STEPS=steps, BODY=body,
                     CREDITS="".join(f"<p>{E(s)}</p>" for s in subs),
                     FOOTER="".join(f"<p>{E(f)}</p>" for f in foot)).items():
        page = page.replace("{{" + k + "}}", v)
    Path(a.output).write_text(page, encoding="utf-8")

    print(f"Title: {title} | Key: {key} | 1 = {one}")
    for c, n in Counter(chords).most_common():
        print(f"  {c:12} -> {number(c, one):10} bass {bass(c, one):4} x{n}")
    if bad: print("WARNING: not read as chords:", bad)
    if fit(one) < .75 or score(best) > score(one) * 1.3 + 2:
        print(f"WARNING: {fit(one):.0%} of chord roots are in {one} major; {best} major fits the chords " + ("better" if best != one else "best too") + ". Check the key.")


def scale_note(one, i, s):
    L = "CDEFGAB"[("CDEFGAB".index(one[0]) + i) % 7]
    return next((L + x for x in ("", "#", "b") if pitch(L + x) == (pitch(one) + s) % 12), L)


def pdf(a):
    exe = next((shutil.which(x) for x in ("google-chrome", "chromium", "chromium-browser", "chrome") if shutil.which(x)), None)
    if not exe:
        sys.exit("Chrome isn't installed here; print from the page instead.")
    subprocess.run([exe, "--headless", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer", "--virtual-time-budget=4000",
                    f"--print-to-pdf={Path(a.output).resolve()}", Path(a.input).resolve().as_uri()], check=True, capture_output=True, timeout=90)
    import pdfplumber
    with pdfplumber.open(a.output) as p:
        print(f"{len(p.pages)} page(s) -> {a.output}")


p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
sp = p.add_subparsers(required=True)
x = sp.add_parser("extract"); x.add_argument("input"); x.add_argument("-o", "--output", default="song.cho")
x.add_argument("--columns", choices=["auto", "1", "2"], default="auto"); x.set_defaults(f=extract)
x = sp.add_parser("render"); x.add_argument("input"); x.add_argument("-o", "--output", default="index.html")
x.add_argument("--key"); x.add_argument("--minor", choices=["relative", "tonic"], default="relative"); 
x.add_argument("--show", choices=["bass", "full"], default="bass", help="what the page opens on"); x.set_defaults(f=render)
x = sp.add_parser("pdf"); x.add_argument("input"); x.add_argument("-o", "--output", default="song.pdf"); x.set_defaults(f=pdf)
if __name__ == "__main__":
    a = p.parse_args()
    a.f(a)
