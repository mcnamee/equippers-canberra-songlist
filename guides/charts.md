# Charts and songs

[← Back to the README](../README.md)

## How charts are made

In the same scheduled run that fetches the set list, `songcharts.py` looks at every song in upcoming services:

1. **ChordPro.** Elvanto's ChordPro export is used if it has chords (in practice it is usually lyrics only).
2. **PDF chart.** Otherwise the arrangement's PDF chart is read with the chord-chart-to-numbers skill's extractor (`charts/chart.py`, copied unchanged), preferring the PDF named after the song's key.
3. **Nashville numbers PDF.** If the only chart is already in numbers, it is read as numbers and written out as chords in the song's key, so the app treats it like any other chart.

The PDF is kept too, so the app can open the original. Songs that haven't changed are skipped. `charts/manifest.json` records each song's source and any conversion warnings, which the app shows as a "check it against the original" note.

Charts contain licensed lyrics, so they are stored AES-GCM encrypted (`docs/data/songs/`, `docs/data/pdf/`) with the `CHARTS_PASSPHRASE` secret. Titles, keys and sets (`docs/data/index.json`) are plain.

## Fixing a chart

Set `CHARTS_PASSPHRASE` in `.env`, then:

```bash
python songcharts.py list                          # every song, its source and warnings
python songcharts.py show "Song title"             # print the ChordPro
python songcharts.py edit "Song title"             # edit it; saved encrypted and locked
python songcharts.py import "Song title" fix.cho   # or drop in a .cho made with the skill
python songcharts.py unlock "Song title"           # let the next run convert it again
```

A locked chart is never overwritten by the scheduled run. Commit and push after editing.

For a one-off change for a single set, use **Edit chords** in the app instead (see [Using the app](using-the-app.md)).

## Library songs (not in a set)

List titles in `data/library.json`:

```json
{"songs": ["Praise", {"title": "Goodness of God", "key": "Ab"}]}
```

Each run finds them in Elvanto's Songs area and converts their PDF charts.

Songs from past sets get charts automatically too: each run looks up any past-set song that hasn't been looked up yet, using the key it was played in. Run with **force_charts** to look them all up again.

## Playlists

Add `data/playlists/<name>.json`:

```json
{"name": "Christmas", "songs": ["Joy to the World", {"title": "Hark the Herald Angels Sing", "key": "G"}]}
```

Song titles must match songs in the library. Keys are optional.
