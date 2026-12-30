/* Sunday Setlist: Sunday sets, playlists and a song library, rendered as number charts.
   Charts are AES-GCM encrypted (they carry licensed lyrics); the passphrase is entered
   once per device. Everything is static - GitHub Pages serves it, a service worker
   keeps it working without signal. */
(() => {
  "use strict";
  const C = window.Chords;
  const $ = (s, el = document) => el.querySelector(s);
  const app = $("#app");
  const E = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const store = {
    get(k, d = null) { try { const v = localStorage.getItem("bc-" + k); return v === null ? d : v; } catch { return d; } },
    set(k, v) { try { localStorage.setItem("bc-" + k, v); } catch {} },
    del(k) { try { localStorage.removeItem("bc-" + k); } catch {} },
  };
  const root = document.documentElement;
  const settings = {
    full: store.get("full") === "1",
    letters: store.get("letters") === "1",
    fs: +store.get("fs", 20),
    theme: store.get("theme", "dark"),
    tools: store.get("tools") === "1",
    simple: store.get("simple") === "1",
  };
  root.dataset.theme = settings.theme;

  let INDEX = null, KEY = null, view = null, wakeLock = null;
  const songCache = new Map();

  /* ---------------- data ---------------- */
  async function getJSON(url, fresh) {
    const r = await fetch(url, fresh ? { cache: "no-cache" } : {});
    if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
    return r.json();
  }
  async function loadIndex() {
    INDEX = await getJSON("data/index.json", true);
    return INDEX;
  }

  /* ---------------- crypto ---------------- */
  const b64 = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
  async function deriveKey(pass) {
    const p = await getJSON("data/crypto.json", true);
    const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(pass), "PBKDF2", false, ["deriveKey"]);
    const key = await crypto.subtle.deriveKey({ name: "PBKDF2", salt: b64(p.salt), iterations: p.iterations, hash: "SHA-256" },
      base, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
    await decrypt(p.check, key); // throws if the passphrase is wrong
    return key;
  }
  async function decrypt(blob, key = KEY) {
    return crypto.subtle.decrypt({ name: "AES-GCM", iv: b64(blob.iv) }, key, b64(blob.ct));
  }
  async function unlock() {
    if (KEY) return KEY;
    const saved = store.get("pass");
    if (saved) { try { return (KEY = await deriveKey(saved)); } catch { store.del("pass"); } }
    const dlg = $("#unlock"), input = $("#pass"), err = $("#unlock-err");
    err.hidden = true; input.value = "";
    return new Promise(resolve => {
      const done = async () => {
        if (dlg.returnValue !== "ok") { dlg.removeEventListener("close", done); return resolve(null); }
        try {
          KEY = await deriveKey(input.value);
          store.set("pass", input.value);
          dlg.removeEventListener("close", done);
          resolve(KEY);
        } catch { err.hidden = false; input.value = ""; dlg.showModal(); }
      };
      dlg.addEventListener("close", done);
      dlg.showModal();
      input.focus();
    });
  }
  /* Fetch and decrypt a file. If it won't decrypt, the passphrase may have been changed:
     re-fetch it past the offline cache, then re-check the passphrase (asking for the new one if needed). */
  async function openFile(path) {
    try { return await decrypt(await getJSON(path)); } catch {}
    const blob = await getJSON(path, true);
    try { return await decrypt(blob); } catch {}
    KEY = null; songCache.clear();
    if (!(await unlock())) return null;
    return decrypt(await getJSON(path, true));
  }
  async function songData(id) {
    if (songCache.has(id)) return songCache.get(id);
    const meta = INDEX.songs[id];
    if (!meta || !meta.chart) return null;
    if (!(await unlock())) return { locked: true };
    const buf = await openFile(`data/songs/${encodeURIComponent(id)}.json`);
    if (!buf) return { locked: true };
    const data = JSON.parse(new TextDecoder().decode(buf));
    songCache.set(id, data);
    return data;
  }
  async function openPdf(id) {
    if (!(await unlock())) return;
    const buf = await openFile(`data/pdf/${encodeURIComponent(id)}.json`);
    if (!buf) return;
    const url = URL.createObjectURL(new Blob([buf], { type: "application/pdf" }));
    window.open(url, "_blank") || (location.href = url);
  }

  /* ---------------- ChordPro -> HTML (port of chart.py render) ---------------- */
  const ACC = s => s.replace(/b/g, "♭").replace(/#/g, "♯");
  const ACCext = s => s.replace(/b(?=\d)/g, "♭").replace(/#/g, "♯");
  const pretty = t => ACCext(t).replace(/(?<=[A-G])b/g, "♭").replace(/#/g, "♯");

  function chordHtml(t, one, out) {
    const c = C.chord(t, one, out);
    const n = c.num, w = s => (n.wrap ? `(${s})` : s);
    const num = w(ACC(n.deg) + n.m + (n.ext ? `<sup>${E(ACCext(n.ext))}</sup>` : "") + (n.slash ? "/" + ACC(n.slash) : ""));
    return `<b class="n"><span class="bass">${ACC(c.bass)}</span><span class="full">${num}</span></b>` +
      `<i class="c"><span class="bass">${E(pretty(c.bassLetter))}</span><span class="full">${E(pretty(c.fullLetter))}</span></i>`;
  }
  /* A tag knows where it sits in the ChordPro text (a = start of "[", z = after "]") so it can be edited.
     A "!" inside the brackets marks a chord changed on this device. */
  function tagHtml(t, one, out, a) {
    const ed = t.startsWith("!");
    if (ed) t = t.slice(1);
    const at = a == null ? "" : ` data-a="${a}" data-z="${a + t.length + 2 + ed}"`;
    if (t.startsWith("*")) return `<span${at}><em>${E(t.slice(1))}</em></span>`;
    const inner = C.isChord(t) && C.parts(t) ? chordHtml(t, one, out) : `<b class="n">${E(t)}</b>`;
    return `<span class="${ed ? "ed" : ""}"${at}>${inner}</span>`;
  }
  function lyricHtml(line, off, one, out) {
    const words = [];
    let glued = false;
    for (const wm of line.matchAll(/(?:\[[^\]]*\]|[^\s\[])+/g)) {
      const w = wm[0], wAt = off + wm.index;
      let h = "";
      for (const m of w.matchAll(/((?:\[[^\]]*\])*)([^\[]*)/g)) {
        const text = m[2], segAt = wAt + m.index;
        const tags = [...m[1].matchAll(/\[([^\]]*)\]/g)].map(x => [x[1], segAt + x.index]);
        if (!tags.length && !text) continue;
        const top = tags.length ? `<span class="t">${tags.map(([t, a]) => tagHtml(t, one, out, a)).join("")}</span>` : "";
        h += `<span class="s">${top}<span class="l" data-p="${segAt + m[1].length}">${E(text)}</span></span>`;
      }
      const lone = !w.replace(/\[[^\]]*\]/g, "");
      if (lone && words.length && !glued) words[words.length - 1].push(h); // a held chord wraps with its word
      else words.push([h]);
      glued = lone;
    }
    const has = line.includes("["), only = has && !line.replace(/\[[^\]]*\]|\s/g, "");
    return `<p class="ly${has ? "" : " plain"}${only ? " only" : ""}">${words.map(p => `<span class="w">${p.join("")}</span>`).join(" ")}</p>`;
  }
  function barsHtml(line, off, one, out) {
    const cells = [];
    let cur = [], start = "";
    for (const m of line.matchAll(/\[[^\]]*\]|[|:‖]+|[^\s\[|:‖]+/g)) {
      const t = m[0];
      if (/^[|:‖]+$/.test(t)) {
        if (cur.length) { cells.push([start, cur, t.startsWith(":")]); cur = []; start = ""; }
        if (t.endsWith(":")) start = ":";
      } else cur.push([t, off + m.index]);
    }
    if (cur.length) cells.push([start, cur, false]);
    return `<ol class="bars">${cells.map(([s, c, e]) => {
      const inner = c.map(([t, a]) => t[0] === "[" ? tagHtml(t.slice(1, -1), one, out, a) : `<span class="d">${E(t)}</span>`).join("");
      const lab = s ? '<span class="vh">Repeat from here</span>' : e ? '<span class="vh">Repeat</span>' : "";
      return `<li class="bar${s ? " rs" : ""}${e ? " re" : ""}">${lab}${inner}</li>`;
    }).join("")}</ol>`;
  }
  function parseCho(text) {
    const meta = {}, subs = [], foot = [], secs = [];
    let at = 0;
    for (const raw of text.split("\n")) {
      const off = at + (raw.length - raw.trimStart().length);
      at += raw.length + 1;
      const line = raw.trim();
      const m = /^\{(\w+):\s*(.*)\}$/.exec(line);
      if (m) {
        const k = m[1].toLowerCase(), v = m[2];
        if (k === "section") secs.push([v, "", []]);
        else if (k === "comment" && secs.length) secs[secs.length - 1][1] = v;
        else if (k === "subtitle") subs.push(v);
        else if (k === "footer") foot.push(v);
        else meta[k] = v;
      } else if (line) {
        if (!secs.length) secs.push(["", "", []]);
        secs[secs.length - 1][2].push([line, off]);
      }
    }
    return { meta, subs, foot, secs };
  }
  /* Simplified view: a short lyric cue in a fixed-width column, then just the numbers. */
  function simpleHtml(line, off, one, out) {
    const bars = "|:‖".includes(line[0]);
    const nums = [];
    for (const m of line.matchAll(/\[([^\]]*)\]|[|:‖]+/g)) {
      if (m[1] != null) nums.push(tagHtml(m[1], one, out, off + m.index));
      else if (bars && nums.length) nums.push(`<span class="d">|</span>`);
    }
    while (nums.length && nums[nums.length - 1].includes('class="d"')) nums.pop();
    if (!nums.length) return "";
    const words = bars ? [] : line.replace(/\[[^\]]*\]/g, "").replace(/[^\w'’\s-]/g, "").split(/\s+/).filter(Boolean);
    const cue = words.slice(0, 3).join(" ") + (words.length > 3 ? "…" : "");
    return `<p class="sl"><span class="cue">${E(cue)}</span><span class="sn">${nums.join("")}</span></p>`;
  }
  const titleCase = s => (s === s.toUpperCase() ? s.charAt(0) + s.slice(1).toLowerCase() : s);
  function renderChart(cho, one, out, simple) {
    const { secs, subs, foot } = parseCho(cho);
    const body = secs.map(([name, cue, lines]) => {
      const h = lines.map(([l, off]) => simple ? simpleHtml(l, off, one, out)
        : "|:‖".includes(l[0]) ? barsHtml(l, off, one, out) : lyricHtml(l, off, one, out)).join("");
      const t = name ? `<h2 class="sec">${E(titleCase(name))}${cue ? ` <em>${E(cue)}</em>` : ""}</h2>` : "";
      return `<section>${t}${h}</section>`;
    }).join("\n");
    return { body, credits: [...subs, ...foot].map(s => `<p>${E(s)}</p>`).join("") };
  }

  /* ---------------- this device's changes, per set (or playlist) and song ---------------- */
  const ctxKey = ctx => (ctx && ctx.base) || "#/library";
  const ovName = (ctx, id) => `ov:${ctxKey(ctx)}:${id}`;
  function getOv(ctx, id) { try { return JSON.parse(store.get(ovName(ctx, id)) || "{}"); } catch { return {}; } }
  function setOv(ctx, id, ov) {
    const clean = Object.fromEntries(Object.entries(ov).filter(([, v]) => v != null && v !== ""));
    if (!clean.key && !clean.cho) store.del(ovName(ctx, id)); else store.set(ovName(ctx, id), JSON.stringify(clean));
  }
  /* This device's edits to a set's song list (added, removed, reordered), per set or playlist. */
  const listName = base => `list:${base}`;
  function getList(base) { try { return JSON.parse(store.get(listName(base)) || "null"); } catch { return null; } }
  function setList(base, songs, original) {
    const slim = l => JSON.stringify(l.map(({ id, title, key }) => ({ id, title, key: key || null })));
    if (!songs || slim(songs) === slim(original)) store.del(listName(base)); else store.set(listName(base), slim(songs));
  }
  const songsFor = (base, original) => getList(base) || original;
  const playKeyOf = (ctx, s) => getOv(ctx, s.id).key || s.key || (INDEX.songs[s.id] || {}).key || "";
  const hash = s => { let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0; return String(h); };
  const MAJORS = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"];
  const MINORS = ["Cm", "C#m", "Dm", "Ebm", "Em", "Fm", "F#m", "Gm", "G#m", "Am", "Bbm", "Bm"];
  const NUM = /^(\()?([b#]?[1-7])((?:maj|min|dim|aug|sus|add|m|M|Δ|°|ø|\+|-|#|b|\d|\(|\)|,)*?)(?:\/([b#]?[1-7]))?(\))?$/;

  /* What the user typed -> a chord written in the chart's key. Numbers are key-free; letters are read in the key being played. */
  function toChartChord(input, one, out) {
    const t = input.trim().replace(/♭/g, "b").replace(/♯/g, "#").replace(/\s+/g, "");
    if (!t) return null;
    const n = NUM.exec(t);
    if (n) {
      const c = C.spell(n[2], one) + n[3] + (n[4] ? "/" + C.spell(n[4], one) : "");
      return n[1] && n[5] ? `(${c})` : c;
    }
    const p = C.isChord(t) && C.parts(t);
    if (p) {
      const c = C.spell(C.degree(p.r, out), one) + p.q + (p.b ? "/" + C.spell(C.degree(p.b, out), one) : "");
      return p.wrap ? `(${c})` : c;
    }
    return null;
  }
  function modal(html) {
    const d = document.createElement("dialog");
    d.innerHTML = html;
    document.body.append(d);
    d.addEventListener("close", () => d.remove());
    d.showModal();
    return d;
  }

  /* ---------------- routing ---------------- */
  function today() {
    return new Intl.DateTimeFormat("en-CA", { timeZone: "Australia/Sydney" }).format(new Date());
  }
  const fmtDate = d => new Date(d + "T12:00:00").toLocaleDateString("en-AU", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const upcoming = () => INDEX.sets.filter(s => s.date >= today()).sort((a, b) => a.date.localeCompare(b.date))[0] || INDEX.sets[0];

  /* A context is an ordered list of songs: a service in a set, or a playlist. */
  function context(parts) {
    if (parts[0] === "set") {
      const set = INDEX.sets.find(s => s.date === parts[1]);
      const svc = set && set.services[+parts[2] || 0];
      if (!svc) return null;
      const base = `#/set/${set.date}/${+parts[2] || 0}`;
      return { kind: "set", base, title: svc.name, sub: fmtDate(set.date), songs: songsFor(base, svc.songs), original: svc.songs, back: "#/" };
    }
    if (parts[0] === "pl") {
      const pl = INDEX.playlists.find(p => p.slug === parts[1]);
      if (!pl) return null;
      const base = `#/pl/${pl.slug}`;
      return { kind: "pl", base, title: pl.name, sub: "Playlist", songs: songsFor(base, pl.songs), original: pl.songs, back: "#/" };
    }
    return null;
  }

  async function route() {
    releaseWake();
    const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
    try {
      if (!INDEX) await loadIndex();
    } catch (e) {
      app.innerHTML = `<div class="wrap"><h1>Sunday Setlist</h1><p class="err">Couldn't load the song index (${E(e.message)}).</p></div>`;
      return;
    }
    if (parts[0] === "song" && parts[1]) {
      const meta = INDEX.songs[parts[1]] || { title: "Unknown song" };
      return showSong({ kind: "song", base: null, title: "Library", songs: [{ id: parts[1], title: meta.title, key: meta.key }], back: "#/library" }, 0);
    }
    if ((parts[0] === "set" || parts[0] === "pl") && parts[parts.length - 1] === "edit") {
      const ctx = context(parts.slice(0, -1));
      if (ctx) return showList(ctx, true);
    }
    if ((parts[0] === "set" && parts.length >= 4) || (parts[0] === "pl" && parts.length >= 3)) {
      const ctx = context(parts);
      if (ctx) return showSong(ctx, +parts[parts[0] === "set" ? 3 : 2] || 0);
    }
    if (parts[0] === "set" || parts[0] === "pl") {
      const ctx = context(parts);
      if (ctx) return showList(ctx);
    }
    if (parts[0] === "library") return showLibrary();
    showHome();
  }

  /* ---------------- views ---------------- */
  function songRows(ctx) {
    return `<ol class="songs">${ctx.songs.map((s, i) => {
      const m = INDEX.songs[s.id] || {};
      const flag = m.chart ? "" : ` <span class="none">${m.pdf ? "PDF only" : "no chart"}</span>`;
      const ov = getOv(ctx, s.id), changed = ov.key || ov.cho ? " *" : "";
      return `<li><a href="${ctx.base}/${i}">${E(s.title)}${flag}<span class="k">${E(pretty(playKeyOf(ctx, s)))}${changed}${m.bpm ? ` · ${E(m.bpm)}` : ""}</span></a></li>`;
    }).join("")}</ol>`;
  }
  function setCard(set, big) {
    const svcs = set.services.filter(s => s.songs.length);
    if (!svcs.length) return `<div class="card"><h2>${E(fmtDate(set.date))}</h2><p class="when">No songs in Elvanto yet.</p></div>`;
    return svcs.map(svc => {
      const i = set.services.indexOf(svc), base = `#/set/${set.date}/${i}`, ctx = { base, songs: songsFor(base, svc.songs) };
      return `<div class="card"><div class="cardhead"><h2>${E(svc.name)}</h2><a class="btn small" href="${base}/edit">Edit set</a></div>
        <p class="when">${E(fmtDate(set.date))}${svc.start_time ? " · " + E(svc.start_time) : ""}${getList(base) ? ` · <span class="warn">changed on this device</span>` : ""}</p>
        ${songRows(ctx)}${big ? `<a class="btn primary start" href="${ctx.base}/0">Start set</a>` : ""}</div>`;
    }).join("");
  }
  function showHome() {
    view = null;
    const up = upcoming();
    const past = INDEX.sets.filter(s => s !== up && s.services.some(v => v.songs.length));
    app.innerHTML = `<div class="wrap home">
      <h1>Sunday Setlist</h1><p class="sub">Equippers Canberra</p>
      ${up ? setCard(up, true) : `<p class="sub">No sets yet.</p>`}
      ${INDEX.playlists.length ? `<h3>Playlists</h3><ul class="list">${INDEX.playlists.map(p => `<li><a href="#/pl/${E(p.slug)}">${E(p.name)}<span class="k">${p.songs.length} songs</span></a></li>`).join("")}</ul>` : ""}
      ${past.length ? `<h3>Past sets</h3><ul class="list">${past.map(s => `<li><a href="#/set/${s.date}/0">${E(fmtDate(s.date))}<span class="k">${s.services.reduce((n, v) => n + v.songs.length, 0)} songs</span></a></li>`).join("")}</ul>` : ""}
      <h3>Library</h3><ul class="list"><li><a href="#/library">All songs<span class="k">${Object.keys(INDEX.songs).length}</span></a></li></ul>
      <p class="foot">Updated ${E(new Date(INDEX.generated_at).toLocaleString("en-AU"))}.
        <button id="forget">${store.get("pass") ? "Forget passphrase" : "Passphrase not saved"}</button></p>
    </div>`;
    $("#forget").onclick = () => { store.del("pass"); KEY = null; songCache.clear(); toast("Passphrase forgotten on this device"); showHome(); };
    if (up) prefetch(up.services.flatMap(s => s.songs));
  }
  function showList(ctx, edit) {
    view = null;
    const edited = !!getList(ctx.base);
    if (!edit) {
      app.innerHTML = `<div class="wrap home"><p><a href="#/">‹ Home</a></p><h1>${E(ctx.title)}</h1>
        <p class="sub">${E(ctx.sub)}${edited ? ` · <span class="warn">changed on this device</span>` : ""}</p>
        <div class="card">${songRows(ctx)}<a class="btn primary start" href="${ctx.base}/0">Start</a>
        <a class="btn wide" href="${ctx.base}/edit">Edit set</a></div></div>`;
      prefetch(ctx.songs);
      return;
    }
    // Edit mode: add, remove and reorder; every change is saved straight away.
    const songs = ctx.songs.slice();
    const save = () => { setList(ctx.base, songs, ctx.original); ctx.songs = songsFor(ctx.base, ctx.original); paint(); };
    function paint() {
      const changed = !!getList(ctx.base);
      app.innerHTML = `<div class="wrap home"><p><a href="${ctx.base}">‹ Done</a></p><h1>Edit set</h1>
        <p class="sub">${E(ctx.title)} · ${E(ctx.sub)}. Saved on this device only.</p>
        <div class="card"><ol class="songs edit">${songs.map((s, i) => `<li>
          <span class="st">${E(s.title)}<span class="k">${E(pretty(playKeyOf(ctx, s)))}</span></span>
          <button data-up="${i}" aria-label="Move ${E(s.title)} up" ${i ? "" : "disabled"}>↑</button>
          <button data-down="${i}" aria-label="Move ${E(s.title)} down" ${i < songs.length - 1 ? "" : "disabled"}>↓</button>
          <button data-del="${i}" aria-label="Remove ${E(s.title)}">✕</button></li>`).join("") || `<li class="empty">No songs.</li>`}</ol>
        <button id="add" class="primary wide">+ Add a song</button>
        <a class="btn wide" href="${ctx.base}">Done</a>
        ${changed ? `<button id="resetlist" class="wide">Reset to Elvanto's set</button>` : ""}</div></div>`;
      for (const b of app.querySelectorAll("[data-up]")) b.onclick = () => { const i = +b.dataset.up; [songs[i - 1], songs[i]] = [songs[i], songs[i - 1]]; save(); };
      for (const b of app.querySelectorAll("[data-down]")) b.onclick = () => { const i = +b.dataset.down; [songs[i + 1], songs[i]] = [songs[i], songs[i + 1]]; save(); };
      for (const b of app.querySelectorAll("[data-del]")) b.onclick = () => { songs.splice(+b.dataset.del, 1); save(); };
      $("#add").onclick = addSong;
      if ($("#resetlist")) $("#resetlist").onclick = () => {
        if (!confirm("Put this set back the way it is in Elvanto?")) return;
        setList(ctx.base, null, ctx.original); songs.splice(0, songs.length, ...ctx.original); ctx.songs = ctx.original; paint();
      };
    }
    function addSong() {
      const all = Object.entries(INDEX.songs).sort((a, b) => a[1].title.localeCompare(b[1].title));
      const d = modal(`<form method="dialog" class="addform"><h2>Add a song</h2>
        <input type="search" placeholder="Search songs" aria-label="Search songs" autocomplete="off">
        <ul class="list picks">${all.map(([id, m]) => `<li data-t="${E(m.title.toLowerCase())}"><button value="${E(id)}">${E(m.title)}<span class="k">${E(pretty(m.key || ""))}${m.chart ? "" : m.pdf ? " · PDF" : " · no chart"}</span></button></li>`).join("")}</ul>
        <div class="row"><button value="">Cancel</button></div></form>`);
      const q = d.querySelector("input");
      q.oninput = () => { const v = q.value.toLowerCase().trim(); for (const li of d.querySelectorAll(".picks li")) li.hidden = v && !li.dataset.t.includes(v); };
      d.addEventListener("close", () => {
        const id = d.returnValue, m = INDEX.songs[id];
        if (!m) return;
        songs.push({ id, title: m.title, key: m.key || null }); save();
        toast(`Added ${m.title}`);
      });
      setTimeout(() => q.focus(), 50);
    }
    paint();
  }
  function showLibrary() {
    view = null;
    const songs = Object.entries(INDEX.songs).sort((a, b) => a[1].title.localeCompare(b[1].title));
    app.innerHTML = `<div class="wrap home"><p><a href="#/">‹ Home</a></p><h1>Library</h1>
      <input class="search" type="search" placeholder="Search songs" aria-label="Search songs">
      <ul class="list" id="lib">${songs.map(([id, s]) => `<li data-t="${E(s.title.toLowerCase())}"><a href="#/song/${encodeURIComponent(id)}">${E(s.title)}<span class="k">${E(s.key || "")}${s.chart ? "" : s.pdf ? " · PDF" : " · no chart"}</span></a></li>`).join("")}</ul></div>`;
    $(".search").oninput = e => {
      const q = e.target.value.toLowerCase().trim();
      for (const li of $("#lib").children) li.hidden = q && !li.dataset.t.includes(q);
    };
  }

  async function showSong(ctx, pos) {
    pos = Math.max(0, Math.min(pos, ctx.songs.length - 1));
    const entry = ctx.songs[pos], meta = INDEX.songs[entry.id] || { title: entry.title };
    view = { ctx, pos };
    const prev = ctx.songs[pos - 1], next = ctx.songs[pos + 1];
    const navBtn = (s, dir) => s
      ? `<button class="${dir}" data-go="${dir === "next" ? pos + 1 : pos - 1}"><span>${dir === "prev" ? "‹ " : ""}${E(s.title)}${dir === "next" ? " ›" : ""}<small>${dir === "prev" ? "Previous" : "Next"}${playKeyOf(ctx, s) ? " · " + E(pretty(playKeyOf(ctx, s))) : ""}</small></span></button>`
      : `<button class="${dir}" disabled><span>${dir === "prev" ? "Start of set" : "End of set"}</span></button>`;
    app.innerHTML = `<div class="song">
      <div class="top"><div class="row1">
        <button id="back" aria-label="Back" class="backbtn">‹</button>
        <h1>${E(meta.title || entry.title)}</h1>
        ${ctx.songs.length > 1 ? `<span class="pos">${pos + 1}/${ctx.songs.length}</span>` : ""}
        <button id="tools-btn" aria-label="Display options" aria-pressed="${settings.tools}">Aa</button>
      </div>
      <div class="facts" id="facts"></div>
      <ol class="steps" id="steps" aria-label="Notes for each number in this key"></ol>
      <div class="tools" id="tools" ${settings.tools ? "" : "hidden"}>
        <button id="full" aria-pressed="${settings.full}">Full chords</button>
        <button id="letters" aria-pressed="${settings.letters}">Letters</button>
        <button id="simple" aria-pressed="${settings.simple}">Simple</button>
        <button id="smaller" aria-label="Smaller text">A−</button><button id="bigger" aria-label="Bigger text">A+</button>
        <button id="keybtn">Key</button>
        <button id="editbtn" aria-pressed="false">Edit chords</button>
        <button id="reset" hidden>Reset changes</button>
        <button id="theme">${settings.theme === "dark" ? "Light" : "Dark"}</button>
        ${meta.pdf ? `<button id="pdf">Original PDF</button>` : ""}
      </div></div>
      <p class="edithelp" id="edithelp" hidden>Tap a chord to change or delete it. Tap a letter to add a chord there.</p>
      <div id="chart"><p class="nochart">Loading…</p></div>
      ${ctx.songs.length > 1 ? `<nav class="nav">${navBtn(prev, "prev")}${navBtn(next, "next")}</nav>` : ""}
    </div>`;
    applySettings();
    scrollTo(0, 0);
    $("#back").onclick = () => (location.hash = ctx.back);
    $("#tools-btn").onclick = e => { settings.tools = !settings.tools; store.set("tools", settings.tools ? 1 : 0); $("#tools").hidden = !settings.tools; e.currentTarget.setAttribute("aria-pressed", settings.tools); };
    $("#full").onclick = () => { settings.full = !settings.full; store.set("full", settings.full ? 1 : 0); applySettings(); };
    $("#letters").onclick = () => { settings.letters = !settings.letters; store.set("letters", settings.letters ? 1 : 0); applySettings(); };
    $("#simple").onclick = e => { settings.simple = !settings.simple; store.set("simple", settings.simple ? 1 : 0); e.currentTarget.setAttribute("aria-pressed", settings.simple); view?.paint?.(); };
    $("#smaller").onclick = () => { settings.fs = Math.max(14, settings.fs - 2); store.set("fs", settings.fs); applySettings(); };
    $("#bigger").onclick = () => { settings.fs = Math.min(34, settings.fs + 2); store.set("fs", settings.fs); applySettings(); };
    $("#theme").onclick = e => { settings.theme = settings.theme === "dark" ? "light" : "dark"; store.set("theme", settings.theme); root.dataset.theme = settings.theme; e.currentTarget.textContent = settings.theme === "dark" ? "Light" : "Dark"; };
    if ($("#pdf")) $("#pdf").onclick = () => openPdf(entry.id).catch(e => toast(e.message));
    for (const b of app.querySelectorAll(".nav [data-go]")) b.onclick = () => go(+b.dataset.go);
    requestWake();

    let data;
    try { data = await songData(entry.id); } catch (e) { data = { error: e.message }; }
    if (view?.ctx !== ctx || view.pos !== pos) return; // navigated away meanwhile
    const box = $("#chart");
    if (data?.locked) { box.innerHTML = `<p class="nochart">Charts are locked. <button id="unl" class="primary">Unlock</button></p>`; $("#unl").onclick = () => showSong(ctx, pos); }
    else if (data?.error) box.innerHTML = `<p class="nochart">Couldn't load this chart (${E(data.error)}).</p>`;
    else if (!data?.cho) box.innerHTML = `<p class="nochart">No number chart for this song yet.${meta.pdf ? ` <button id="pdf2" class="primary">Open the PDF</button>` : ""}</p>`;
    if ($("#pdf2")) $("#pdf2").onclick = () => openPdf(entry.id).catch(e => toast(e.message));
    const original = data?.cho || null;
    const chartKey = original ? parseCho(original).meta.key : null;
    const elvantoKey = entry.key || meta.key || chartKey || "";
    let editing = false;

    // Numbers come from the chart's own key; letters and the key strip use the key being played.
    function paint() {
      const ov = getOv(ctx, entry.id);
      const playKey = ov.key || elvantoKey;
      const one = C.tonic(chartKey || playKey || "C"), out = C.tonic(playKey || chartKey || "C");
      const pk = C.parseKey(playKey);
      const facts = [];
      if (pk) facts.push(`Key of ${pretty(pk.root)}${pk.minor ? " minor" : ""}${ov.key ? ` <span class="warn">(was ${E(pretty(elvantoKey))})</span>` : ""}`);
      if (meta.bpm) facts.push(`${E(meta.bpm)} bpm`);
      if (meta.meter) facts.push(E(meta.meter));
      if (ov.cho) facts.push(`<span class="warn">chords changed</span>`);
      else if (chartKey && playKey && C.tonic(chartKey) !== C.tonic(playKey) && !ov.key) facts.push(`<span class="warn">chart written in ${E(pretty(chartKey))}</span>`);
      $("#facts").innerHTML = facts.map(f => `<span>${f}</span>`).join("");
      $("#steps").innerHTML = pk ? [1, 2, 3, 4, 5, 6, 7].map(i => `<li><b>${i}</b>${E(pretty(C.spell(String(i), out)))}</li>`).join("") : "";
      $("#steps").hidden = !pk;
      $("#reset").hidden = !(ov.key || ov.cho);
      $("#keybtn").textContent = pk ? `Key: ${pretty(playKey)}` : "Key";
      $("#editbtn").hidden = !original;
      if (!original) return;
      const cho = ov.cho || original;
      const { body, credits } = renderChart(cho, one, out, settings.simple);
      const stale = ov.cho && ov.base !== hash(original)
        ? `<p class="note">The chart was updated since you changed chords here. <button id="usenew">Use the updated chart</button></p>` : "";
      const notes = (meta.warnings || []).length
        ? `<details class="note"><summary>Converted automatically from ${E({ pdf: "the PDF chart", "numbers-pdf": "the Nashville numbers PDF", chordpro: "Elvanto's ChordPro" }[meta.source] || "Elvanto")} - check it against the original</summary><ul>${meta.warnings.map(w => `<li>${E(w)}</li>`).join("")}</ul></details>` : "";
      box.innerHTML = `${stale}${notes}<main class="chart${editing ? " editing" : ""}${settings.simple ? " simple" : ""}">${body}</main><footer class="credits">${credits}</footer>`;
      if ($("#usenew")) $("#usenew").onclick = () => { setOv(ctx, entry.id, { key: ov.key }); paint(); };
      view.edit = { one, out, cho };
    }
    view.paint = paint;
    paint();

    function saveCho(cho) {
      const ov = getOv(ctx, entry.id);
      setOv(ctx, entry.id, { key: ov.key, cho: cho === original ? null : cho, base: hash(original) });
      paint();
    }
    $("#keybtn").onclick = () => {
      const ov = getOv(ctx, entry.id), cur = ov.key || elvantoKey, minor = C.parseKey(cur || "")?.minor;
      const keys = minor ? MINORS : MAJORS;
      const d = modal(`<form method="dialog"><h2>Key for this set</h2>
        <p class="sub">Numbers stay the same. Letters and the key strip follow the new key.</p>
        <div class="keys">${keys.map(k => `<button value="${k}" class="${C.tonic(k) === C.tonic(cur || "C") ? "primary" : ""}">${E(pretty(k))}</button>`).join("")}</div>
        <div class="row">${ov.key ? `<button value="__reset">Back to ${E(pretty(elvantoKey))}</button>` : ""}<button value="">Cancel</button></div></form>`);
      d.addEventListener("close", () => {
        const v = d.returnValue;
        if (!v) return;
        setOv(ctx, entry.id, { ...getOv(ctx, entry.id), key: v === "__reset" || C.tonic(v) === C.tonic(elvantoKey) ? null : v });
        paint();
      });
    };
    $("#editbtn").onclick = e => {
      editing = !editing;
      e.currentTarget.setAttribute("aria-pressed", editing);
      $("#edithelp").hidden = !editing;
      $("main.chart")?.classList.toggle("editing", editing);
    };
    $("#reset").onclick = () => {
      if (!confirm("Reset the key and chords for this song in this set?")) return;
      setOv(ctx, entry.id, {}); paint();
    };
    box.addEventListener("click", e => {
      if (!editing || !view.edit) return;
      const { one, out, cho } = view.edit;
      const tag = e.target.closest("[data-a]");
      if (tag) {
        const a = +tag.dataset.a, z = +tag.dataset.z, raw = cho.slice(a + 1, z - 1).replace(/^!/, "");
        if (raw.startsWith("*")) return;
        const cur = C.isChord(raw) && C.parts(raw) ? C.chord(raw, one, out) : null;
        const shown = cur ? cur.num.deg + cur.num.m + cur.num.ext + (cur.num.slash ? "/" + cur.num.slash : "") : raw;
        return chordDialog(`Change ${pretty(shown)}${cur ? ` (${pretty(cur.fullLetter)})` : ""}`, shown, true, v => {
          if (v === null) return saveCho(cho.slice(0, a) + cho.slice(z).replace(/^ (?= )/, ""));
          saveCho(cho.slice(0, a) + `[!${v}]` + cho.slice(z));
        });
      }
      const l = e.target.closest(".l[data-p]");
      if (l) {
        const at = +l.dataset.p + caretOffset(l, e.clientX, e.clientY);
        chordDialog("Add a chord here", "", false, v => v && saveCho(cho.slice(0, at) + `[!${v}]` + cho.slice(at)));
      }
    });

    function chordDialog(title, value, canDelete, done) {
      const quick = ["1", "2m", "3m", "4", "5", "6m", "b7", "1/3", "4/6", "5/7", "4/1", "2"];
      const d = modal(`<form method="dialog" class="chordform"><h2>${E(title)}</h2>
        <input name="c" value="${E(value)}" aria-label="Chord" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="e.g. 4/6, 6m, b7 or Ab/C">
        <p class="sub">A number, or a chord in ${E(pretty(getOv(ctx, entry.id).key || elvantoKey || "the current key"))}.</p>
        <div class="keys">${quick.map(q => `<button type="button" data-q="${q}">${E(ACC(q))}</button>`).join("")}</div>
        <p class="err" hidden>That isn't a number or chord the chart can use.</p>
        <div class="row">${canDelete ? `<button value="__del">Delete</button>` : ""}<button value="">Cancel</button><button value="ok" class="primary">Save</button></div></form>`);
      const input = d.querySelector("input");
      for (const b of d.querySelectorAll("[data-q]")) b.onclick = () => { input.value = b.dataset.q; input.focus(); };
      d.querySelector("form").addEventListener("submit", ev => {
        const v = ev.submitter?.value;
        if (v === "ok" && !toChartChord(input.value, view.edit.one, view.edit.out)) { ev.preventDefault(); d.querySelector(".err").hidden = false; }
      });
      d.addEventListener("close", () => {
        if (d.returnValue === "__del") done(null);
        else if (d.returnValue === "ok") done(toChartChord(input.value, view.edit.one, view.edit.out));
      });
      setTimeout(() => input.select(), 50);
    }
    prefetch(ctx.songs.slice(pos + 1, pos + 3));
  }

  /* Character offset of a tap inside a lyric segment, so a new chord lands on that letter. */
  function caretOffset(el, x, y) {
    let node, off;
    if (document.caretPositionFromPoint) { const p = document.caretPositionFromPoint(x, y); node = p?.offsetNode; off = p?.offset; }
    else if (document.caretRangeFromPoint) { const r = document.caretRangeFromPoint(x, y); node = r?.startContainer; off = r?.startOffset; }
    return node && el.contains(node) ? Math.min(off || 0, el.textContent.length) : 0;
  }

  function applySettings() {
    root.classList.toggle("full", settings.full);
    root.classList.toggle("bass", !settings.full);
    root.classList.toggle("letters", settings.letters);
    root.style.setProperty("--fs", settings.fs + "px");
    const f = $("#full"), l = $("#letters");
    if (f) f.setAttribute("aria-pressed", settings.full);
    if (l) l.setAttribute("aria-pressed", settings.letters);
    if ($("#smaller")) { $("#smaller").disabled = settings.fs <= 14; $("#bigger").disabled = settings.fs >= 34; }
  }

  function go(pos) {
    if (!view || !view.ctx.base) return;
    if (pos < 0 || pos >= view.ctx.songs.length) return;
    location.hash = `${view.ctx.base}/${pos}`;
  }

  /* ---------------- stage controls ---------------- */
  // Bluetooth page turners send arrows or Page Up/Down. Down pages through the chart, then on to the next song.
  addEventListener("keydown", e => {
    if (!view || e.target.closest("input,dialog") || e.metaKey || e.ctrlKey || e.altKey) return;
    const head = ($(".top")?.offsetHeight || 0), step = innerHeight - head - (($(".nav")?.offsetHeight) || 0) - 40;
    const atEnd = scrollY + innerHeight >= document.documentElement.scrollHeight - 4, atTop = scrollY <= 2;
    const k = e.key;
    if (k === "ArrowRight" || k === "n") { e.preventDefault(); go(view.pos + 1); }
    else if (k === "ArrowLeft" || k === "p") { e.preventDefault(); go(view.pos - 1); }
    else if (k === "PageDown" || k === "ArrowDown" || k === " ") { e.preventDefault(); atEnd ? go(view.pos + 1) : scrollBy({ top: step, behavior: "smooth" }); }
    else if (k === "PageUp" || k === "ArrowUp") { e.preventDefault(); atTop ? go(view.pos - 1) : scrollBy({ top: -step, behavior: "smooth" }); }
    else if (k === "Escape") location.hash = view.ctx.back;
  });
  // Horizontal swipe changes song.
  let touch = null;
  addEventListener("touchstart", e => { if (view && e.touches.length === 1) touch = { x: e.touches[0].clientX, y: e.touches[0].clientY, t: Date.now() }; }, { passive: true });
  addEventListener("touchend", e => {
    if (!touch || !view) return;
    const dx = e.changedTouches[0].clientX - touch.x, dy = e.changedTouches[0].clientY - touch.y;
    if (Math.abs(dx) > 70 && Math.abs(dy) < 50 && Date.now() - touch.t < 600) go(view.pos + (dx < 0 ? 1 : -1));
    touch = null;
  }, { passive: true });

  // Keep the screen on while a chart is open.
  async function requestWake() {
    try { if ("wakeLock" in navigator && !wakeLock) { wakeLock = await navigator.wakeLock.request("screen"); wakeLock.addEventListener("release", () => (wakeLock = null)); } } catch {}
  }
  function releaseWake() { try { wakeLock?.release(); } catch {} wakeLock = null; }
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && view) requestWake(); });

  /* Warm the cache (and the service worker's offline copy) for songs about to be played. */
  function prefetch(songs) {
    for (const s of songs) {
      const m = INDEX.songs[s.id];
      if (m?.chart) fetch(`data/songs/${encodeURIComponent(s.id)}.json`).catch(() => {});
    }
  }

  function toast(msg) {
    const t = document.createElement("div");
    t.className = "toast"; t.textContent = msg; document.body.append(t);
    setTimeout(() => t.remove(), 2600);
  }

  addEventListener("hashchange", route);
  route();
  if ("serviceWorker" in navigator && location.protocol === "https:") navigator.serviceWorker.register("sw.js").catch(() => {});
})();
