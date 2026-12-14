---
name: sunday-setlist-playlist
description: Use this skill whenever the user wants a Spotify playlist made from their church's worship setlist for Sunday - either from an uploaded image/screenshot of the setlist, or (when no image is shared) from the published Equippers Canberra setlist JSON. Trigger even if they just say "make this into a playlist" or "add these to Spotify" after sharing a setlist photo, or "make Sunday's playlist", "playlist for this week", "get the set list" with no image. Also trigger for phrases like "Sunday setlist", "worship set", "songs for church this week". Handles reading the setlist (image or JSON), resolving the correct upcoming Sunday's date, disambiguating cover versions of worship songs, and creating a named Spotify playlist.
---

# Sunday Setlist to Spotify Playlist

Turns the Sunday song setlist into a Spotify playlist named for the upcoming Sunday service. The setlist comes from one of two sources:

- **Image** - a photo or screenshot the user shares.
- **JSON** - published automatically from Elvanto at:
  `https://raw.githubusercontent.com/mcnamee/equippers-canberra-songlist/main/data/setlist.json`

## Workflow

### 1. Work out the upcoming Sunday
Call `user_time_v0` to get the current date. Find the "upcoming Sunday":
- If today is Sunday, use today's date (the setlist is almost always for the service happening that day).
- Otherwise, use the next Sunday.

### 2. Get the setlist

**Choose the source:**
- If the user shared an image in this conversation, use the image (step 2a). It is the user's explicit input and wins over the JSON.
- Otherwise, fetch the JSON (step 2b). Don't ask the user for a screenshot first.

#### 2a. From an image
Look at the uploaded image directly (no OCR tooling needed for a normal photo/screenshot). Extract:
- Song titles, in the order they appear on the setlist
- Any artist/version already specified on the setlist (sometimes setlists note this, e.g. "Way Maker - Leeland")

If the image isn't clearly a setlist, or text is illegible, say so and ask the user to clarify rather than guessing at song names.

#### 2b. From the JSON
Fetch the URL above with `web_fetch`. The file looks like:

```json
{
  "service_date": "2026-12-20",
  "status": "published",
  "generated_at": "2026-12-17T06:00:12Z",
  "services": [
    {
      "name": "Sunday 10AM",
      "start_time": "10:00",
      "songs": [
        { "order": 1, "title": "Way Maker", "artist": "Leeland", "key": "E", "arrangement": "Default" }
      ]
    }
  ]
}
```

Any field other than `order` and `title` can be `null`. Then check it before using it:
- **Wrong week:** if `service_date` isn't the upcoming Sunday from step 1, the file hasn't been refreshed for this week. Tell the user (quote `generated_at`) and ask them for a screenshot instead. Don't build a playlist from last week's songs.
- **No songs yet:** if `status` is `"no_songs_yet"`, the songs aren't in Elvanto yet. Tell the user and offer to use a screenshot instead. Don't create an empty playlist.
- **Several services:** if `services` has more than one entry with songs:
  - If their song lists are the same, use one of them.
  - If they differ, ask the user which service to use with `ask_user_input_v0`, labelling each option with the service's `name` and `start_time`.
- **Order:** use the songs in `order`. Take the artist from `artist` when it isn't null. Ignore `key` and `arrangement`, which are for musicians, not Spotify.
- **Fetch fails:** if `web_fetch` fails or returns something that isn't this JSON, say so briefly and ask for a screenshot.

### 3. Name the playlist
Use the upcoming Sunday from step 1 (for the JSON this is the same as `service_date`), formatted in Australian style, e.g. `26 July 2026`.

Playlist name format (exact):
```
Sunday @ EQPPRS CBR - <date>
```
e.g. `Sunday @ EQPPRS CBR - 26 July 2026`

### 4. Resolve ambiguous songs
Many worship songs have multiple well-known recorded versions (Hillsong, Elevation Worship, Bethel, Passion, Maverick City, Planetshakers, etc.), and the setlist often only gives a title.

- If the setlist (image or JSON `artist`) specifies an artist/version, use that - no need to ask.
- If a title is genuinely ambiguous between multiple commonly-covered versions, use `ask_user_input_v0` to ask the user which version to use. Batch these into as few calls as possible (max 3 questions per call, so split across multiple calls if there are more than 3 ambiguous songs).
- Don't ask about songs that only have one realistic version - only flag genuine ambiguity.

### 5. Create the playlist
Use `Spotify:create_playlist` (this is the only tool that can create playlists - `Spotify:search` is read-only and cannot save anything).

Since Spotify is explicitly named by the user, call it directly - no need to go through the connector suggestion flow.

Important tool limitations to work around:
- `create_playlist` takes a natural-language prompt, not an exact track list API - there's no guaranteed track-for-track control. Write the prompt as explicitly as possible: name the playlist exactly as computed in step 3, then list every song with its resolved artist, in the exact setlist order, and instruct it to include only those tracks, in that order, nothing else added.
- The tool's own description states playlists it creates are **private to the authenticated user** - there is no visibility parameter and no separate tool to change it. Do not tell the user the playlist has been made public; it hasn't, and Claude has no way to do that.

Example prompt structure to send as the `prompt` parameter:
```
Create a playlist named exactly "Sunday @ EQPPRS CBR - 26 July 2026" containing only these tracks in this exact order, one each, no other songs added: 1) "Way Maker" by Leeland, 2) "Goodness of God" by Bethel Music, 3) ...
```

### 6. Confirm with the user
After the tool call, tell the user plainly:
- Where the setlist came from (screenshot, or Elvanto JSON with the service name)
- The playlist name and song order that was requested
- That the playlist was created as **private** (Spotify's tool doesn't support making it public - they'll need to change that manually in the Spotify app if they want it public)
- A quick prompt to double-check the tracklist in the Spotify app, since the creation tool can't guarantee an exact match to what was requested

Keep this confirmation short and direct - no filler.
