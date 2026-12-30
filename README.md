<div align="center">

<img src=".github/readme/icon.png" width="96" height="96" alt="Sunday Setlist icon">

# Sunday Setlist

**This Sunday's songs as bass number charts, ready before you get to practice.**

Sunday Setlist reads the set from Elvanto, turns every chord chart into Nashville numbers, and puts it on your phone or iPad in a stage-ready view you can play from.

[**Open the app →**](https://mcnamee.github.io/sunday-setlist/)

<img src=".github/readme/home.png" width="250" alt="This Sunday's set">&nbsp;&nbsp;
<img src=".github/readme/chart.png" width="250" alt="A song shown as a number chart">&nbsp;&nbsp;
<img src=".github/readme/full-letters.png" width="250" alt="Full chords with letters underneath">

</div>

---

## Read the song, not the chord chart

Every chord on the chart becomes a number: `1` is the key, `4` is the fourth, `6` is the relative minor, `4/6` is the four over its sixth. You learn the shape of a song once and play it in any key.

- **Numbers sit above the lyric they change on**, so you see exactly where each change lands.
- **Bass-first by default.** Slash chords show the note you actually play (`4/6` shows as `6`). Tap **Full chords** for the whole chord, extensions and all.
- **A key strip** across the top shows which note each number is in today's key, so you're never doing maths mid-song.
- **Letters on demand.** Turn on **Letters** to see the chord name under every number, already in the key the band is playing.

## Simple view: just the reminder

<img src=".github/readme/simple.png" width="260" align="right" alt="Simple view">

Once you know a song, the lyrics get in the way. **Simple** shrinks each line to a short cue and lines the numbers up in one column:

```
Verse 1
Down by the…        1 6
Every stone is…     6 5
Chorus
Sing it out…        4 3 5 6
```

Scan straight down the column. Everything else (keys, letters, edits) still works.

<br clear="right">

## Built for the stage

<img src=".github/readme/tablet.png" width="100%" alt="Two-column chart on an iPad in landscape">

- **Big Previous and Next buttons** with the next song's name and key.
- **Swipe** between songs, or use a **Bluetooth page turner**: Down scrolls, then moves on to the next song.
- **Screen stays awake**, dark stage theme, text size A− / A+.
- **Two columns on a tablet in landscape**, so most songs fit on one screen.
- **Works offline** once it's loaded. Add it to your home screen.

## Practice changed the key? Change it here

<p>
<img src=".github/readme/key.png" width="250" alt="Choose a new key">&nbsp;&nbsp;
<img src=".github/readme/edit.png" width="250" alt="Change a chord">
</p>

- **Key:** pick any of the 12 keys. The numbers stay the same; the letters and the key strip follow the new key.
- **Edit chords:** tap a chord to change or delete it, or tap a lyric to add one. Type a number (`4/6`, `b7`) or a chord in the key you're playing.
- **Edit set:** add a song from the library, reorder with ↑ ↓, or remove one, when the set changes at practice.
- Changes are **saved on your device for that set only**, so next week starts clean. **Reset changes** puts it back.

## The whole set, automatically

<img src=".github/readme/home.png" width="260" align="right" alt="Home screen with this Sunday's set">

- **Every week, on its own.** A scheduled GitHub Action logs in to Elvanto, finds the next Sunday's songs and keys, and converts each chord chart.
- **Reads any chart.** Letter-chord PDFs are converted to numbers. Charts that are already in Nashville numbers are read too.
- **Past sets, playlists and a song library** sit alongside this week's set.
- **Lyrics stay private.** Charts are encrypted in this public repo and unlock with a passphrase on your device.

<br clear="right">

---

## Guides

| | |
|---|---|
| [Using the app](guides/using-the-app.md) | Controls, page turners, keys, editing chords, Simple view |
| [Charts and songs](guides/charts.md) | How charts are made, fixing a chart, library songs, playlists |
| [Setup](guides/setup.md) | Secrets, GitHub Pages, the schedule, running it locally |
| [Set list data](guides/setlist-data.md) | The `setlist.json` feed, how the Elvanto scraper works, troubleshooting |

<sub>Screenshots use made-up demo songs. Song data only: no volunteer names, notes or personal data are ever stored in this repo.</sub>
