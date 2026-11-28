// Shared TS types for the palette. Mirrors the Rust `TrackHit` /
// `FrecentHit` / `SmartlistSummaryOut` / `SmartlistTracksOut` /
// `SmartlistTrackRowOut` shapes from
// src-tauri/src/commands/{search,frecency,smartlists}.rs.

export interface SmartlistSummary {
  id: string;
  name: string;
  rule_summary: string;
  order_by: string;
}

export interface TrackHit {
  stable_id: string;
  path: string;
  title: string | null;
  artist: string | null;
  album: string | null;
  genre: string | null;
  key: string | null;
  bpm: number | null;
}

export interface FrecentHit extends TrackHit {
  score: number;
  plays: number;
  drags: number;
}

/** The subset of the engine's hydrated `TrackRowOut` the launcher renders. */
export interface TrackRowOut {
  stable_id: string;
  file_path: string | null;
  title: string | null;
  artist: string | null;
  album: string | null;
  genre: string | null;
  key: string | null;
  bpm: number | null;
}

export interface SmartlistTracksOut {
  smartlist_id: string;
  name: string;
  rule_summary: string;
  order_by: string;
  items: string[];
  tracks: TrackRowOut[];
  total: number;
}
