/* Chord -> number engine. A port of the number rules in the chord-chart-to-numbers
   skill (charts/chart.py), so the app and the skill number every chord the same way.
   Works in the browser (window.Chords) and in Node (module.exports) for tests. */
(function (root) {
  const NOTE = "[A-G](?:#|b|♯|♭)?";
  const QUAL = "(?:maj|min|dim|aug|sus|add|omit|no|alt|m|M|Δ|°|ø|o|\\+|-|#|b|♯|♭|\\d|\\(|\\)|,)*";
  const CHORD = new RegExp(`^(\\()?(${NOTE})(${QUAL}?)(?:/(${NOTE}))?(\\))?$`);
  const LOOSE = new RegExp(`^${NOTE}${QUAL}(?:/${NOTE})?$`);
  const PARTS = new RegExp(`^(${NOTE})(${QUAL}?)(?:/(${NOTE}))?$`);
  const SEMI = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
  const MAJOR = [0, 2, 4, 5, 7, 9, 11];
  const USUAL = new Set(["1", "2", "3", "4", "5", "6", "7", "b2", "b3", "#4", "b5", "b6", "b7", "#1", "#2", "#5"]);
  const BY_SEMI = ["1", "b2", "2", "b3", "3", "4", "#4", "5", "b6", "6", "b7", "7"];
  const L = "CDEFGAB";
  const mod = (a, n) => ((a % n) + n) % n;
  const count = (s, c) => s.split(c).length - 1;

  const norm = n => n.replace(/♯/g, "#").replace(/♭/g, "b");
  const pitch = n => { n = norm(n); return mod(SEMI[n[0]] + (n.slice(1) === "#") - (n.slice(1) === "b"), 12); };

  function parseKey(k) {
    const m = new RegExp(`^(${NOTE})\\s*(m(?!aj)|min|minor)?`).exec(String(k || "").trim());
    return m ? { root: norm(m[1]), minor: !!m[2] } : null;
  }

  /* The note called 1. A minor key is numbered from its relative major (worship-band practice). */
  function tonic(key) {
    const k = parseKey(key);
    if (!k) return null;
    if (!k.minor) return k.root;
    const letter = L[(L.indexOf(k.root[0]) + 2) % 7], want = (pitch(k.root) + 3) % 12;
    for (const acc of ["", "#", "b"]) if (pitch(letter + acc) === want) return letter + acc;
    return k.root;
  }

  function degree(n, one) {
    n = norm(n);
    const d = mod(L.indexOf(n[0]) - L.indexOf(one[0]), 7);
    const semis = mod(pitch(n) - pitch(one), 12);
    const diff = mod(semis - MAJOR[d] + 6, 12) - 6;
    const name = ({ 0: "", 1: "#", [-1]: "b" }[diff] ?? "?") + (d + 1);
    return USUAL.has(name) ? name : BY_SEMI[semis];
  }

  function splitQuality(q) {
    const m = /^(min|m(?!aj)|-)?(.*)$/.exec(q);
    return [m[1] ? "m" : "", m[2]];
  }

  function isChord(t) {
    const m = CHORD.exec(t);
    if (!m || !!m[1] !== !!m[5]) return LOOSE.test(t) && count(t, "(") === count(t, ")");
    return count(t, "(") === count(t, ")");
  }

  function parts(t) {
    const wrap = t.startsWith("(") && t.endsWith(")");
    if (wrap) t = t.slice(1, -1);
    const m = PARTS.exec(t);
    return m ? { wrap, r: m[1], q: m[2] || "", b: m[3] || null } : null;
  }

  /* Spell scale degree d ("b7", "#4", "6") as a note name in the key whose 1 is `one`. */
  function spell(d, one) {
    const m = /^([#b]?)(\d)$/.exec(d);
    if (!m) return "?";
    const i = +m[2] - 1, letter = L[(L.indexOf(one[0]) + i) % 7];
    const want = mod(pitch(one) + MAJOR[i] + (m[1] === "#") - (m[1] === "b"), 12);
    for (const acc of ["", "#", "b", "##", "bb"]) {
      const p = mod(SEMI[letter] + (acc.split("#").length - 1) - (acc.split("b").length - 1), 12);
      if (p === want) return letter + acc;
    }
    return letter;
  }

  /* Everything the page needs for one chord token. `one` numbers it; `outOne` spells the letters. */
  function chord(t, one, outOne) {
    const p = parts(t);
    if (!p) return null;
    const [m, ext] = splitQuality(p.q);
    const rd = degree(p.r, one), bd = p.b ? degree(p.b, one) : null;
    const lo = outOne || one;
    const w = s => (p.wrap ? `(${s})` : s);
    return {
      bass: w(bd || rd),                              // what a bass plays: the slash note, else the root
      num: { deg: rd, m, ext, slash: bd, wrap: p.wrap },
      bassLetter: w(spell(bd || rd, lo)),
      fullLetter: w(spell(rd, lo) + p.q + (bd ? "/" + spell(bd, lo) : "")),
    };
  }

  /* Plain-text number, matching chart.py's report format ("6m^7", "4/6"). */
  function numberText(t, one) {
    const c = chord(t, one);
    const n = c.num, s = n.deg + n.m + (n.ext ? "^" + n.ext : "") + (n.slash ? "/" + n.slash : "");
    return n.wrap ? `(${s})` : s;
  }

  const api = { parseKey, tonic, degree, splitQuality, isChord, parts, spell, chord, numberText, norm };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Chords = api;
})(this);
