# Spotify playlist importer (Phase 9 / CAT-01)

Reads a Spotify playlist via the user's own account, matches each track
against the local library in the shared-state layer, and emits CSV +
Markdown artifacts plus (in live mode) inserts playlist + memberships
+ pending rows into the state DB.

No DRM bypass, no audio downloads, no yt-dlp. Purchase path stays
manual: unmatched tracks land in an "acquisition queue" review sheet
with deep-link search URLs for Beatport, Bandcamp, Qobuz, Apple Music,
and Discogs.

## Owned-copy invariant

One Spotify entry may correspond to multiple physical copies in the local
Music library. Matching chooses the lexicographically smallest stable ID so
the result is independent of database row order. The imported playlist gets at
most one hydrated membership, no pending purchase row, and an unchanged
Spotify snapshot is idempotent on re-import. `Um Um Um Um` is the canonical
real-library acceptance case for this invariant. Normal Rekordbox ingest
collapses copies with the same valid ISRC into one state identity; the matcher
regression also covers schema-permitted duplicate candidates defensively and
does not model those rows as observed production metadata.

## One-time setup

1. Create a Spotify developer app: <https://developer.spotify.com/dashboard>.
2. Add `http://127.0.0.1:8888/callback` as a redirect URI.
3. Stash the Client ID in Doppler (no client secret needed; PKCE):

   ```sh
   doppler secrets set -p <project> -c <config> SPOTIFY_CLIENT_ID=<id>
   ```

4. Sign in once (opens your browser, listens on `127.0.0.1:8888/callback`):

   ```sh
   doppler run -p <project> -c <config> -- python -m apps.spotify login
   ```

   The flow writes the token to `~/.music-dj-tools/spotify-token.json`. If the
   tab is still open after 10 s, `login` opens the authorize URL again so the
   sign-in window comes back to the front. Use `--no-browser` to print the URL
   only.

### OAuth scopes

`DEFAULT_SCOPES` (playlist import + listen history today):

`playlist-read-private playlist-read-collaborative user-read-recently-played`

Future Connect / Web Playback SDK single-stream CUE uses the separate constant
`CONNECT_WEB_PLAYBACK_SCOPES` in `apps/spotify/client.py`
(`streaming`, `user-read-playback-state`, `user-modify-playback-state`,
`user-read-currently-playing`). `login` does not request them yet; adding a scope
invalidates the cached token and forces a deliberate re-auth.

## Usage

Dry run first; review `data/spotify/import-<id>-<ts>/`.

```sh
make spotify-import   URL=https://open.spotify.com/playlist/<id>
make spotify-rematch  PLAYLIST_ID=<id>

# live write (after review):
doppler run -p <project> -c <config> -- \
    python -m apps.spotify import https://open.spotify.com/playlist/<id> \
        --live --i-understand-the-risks --max-tracks 3
# prompt: type the playlist id to confirm.
```

Every live write takes a SQLite backup + emits a standalone reversal
script next to it.

## Matching (CONTEXT D2)

* ISRC exact (0.35) -- one-signal auto-match.
* Title (0.20) -- casefold + strip version suffix (remaster / radio edit).
* Artist set overlap (0.15) -- on normalised names.
* Duration (0.20) -- +/- 1500 ms.

Auto-match needs conf >= 0.70 AND >= 3 signals, OR a bare ISRC.
Conf >= 0.50 AND >= 2 signals -> review. Else -> unmatched.
