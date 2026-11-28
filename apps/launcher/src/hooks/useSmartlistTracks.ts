import { invoke } from "@tauri-apps/api/core";
import { useEffect, useState } from "react";

import { tauriInvokeErrorMessage } from "../lib/tauriInvokeError";
import type { SmartlistTracksOut, TrackHit, TrackRowOut } from "../types";

export type SmartlistTracksState =
  | { status: "idle"; tracks: [] }
  | { status: "loading"; smartlistId: string; tracks: [] }
  | { status: "ready"; smartlistId: string; name: string; tracks: TrackHit[] }
  | { status: "failed"; smartlistId: string; error: string; tracks: [] };

/** An empty `path` means the member has no local file; TrackRow will not drag it. */
export function trackHitFromRow(row: TrackRowOut): TrackHit {
  return {
    stable_id: row.stable_id,
    path: row.file_path ?? "",
    title: row.title,
    artist: row.artist,
    album: row.album,
    genre: row.genre,
    key: row.key,
    bpm: row.bpm,
  };
}

/** Live evaluated members of one smartlist, read from the engine on every selection.
 *
 * `loading` always carries zero tracks, so neither the previous smartlist nor
 * earlier search hits can be presented as this smartlist's members. */
export function useSmartlistTracks(smartlistId: string | null): SmartlistTracksState {
  const [state, setState] = useState<SmartlistTracksState>({ status: "idle", tracks: [] });

  useEffect(() => {
    if (smartlistId === null) {
      setState({ status: "idle", tracks: [] });
      return;
    }
    let active = true;
    setState({ status: "loading", smartlistId, tracks: [] });
    invoke<SmartlistTracksOut>("fetch_smartlist_tracks", { smartlistId }).then(
      (payload) => {
        if (active) {
          setState({
            status: "ready",
            smartlistId,
            name: payload.name,
            tracks: payload.tracks.map(trackHitFromRow),
          });
        }
      },
      (err: unknown) => {
        // eslint-disable-next-line no-console
        console.error("[launcher] fetch_smartlist_tracks failed", err);
        if (active) {
          setState({ status: "failed", smartlistId, error: tauriInvokeErrorMessage(err), tracks: [] });
        }
      },
    );
    return () => { active = false; };
  }, [smartlistId]);

  return state;
}
