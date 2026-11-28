import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

const invokeMock = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({ invoke: (...args: unknown[]) => invokeMock(...args) }));

import { trackHitFromRow, useSmartlistTracks } from "../useSmartlistTracks";
import type { SmartlistTracksOut, TrackRowOut } from "../../types";

// Synthetic command payloads exercise the real hook at its IPC boundary; the
// live engine proof is the Rust disposable-engine test.
const ROWS: TrackRowOut[] = [
  { stable_id: "a", file_path: "/tmp/a.mp3", title: "A", artist: "X", album: "Al", genre: "techno", key: "8A", bpm: 124 },
  { stable_id: "b", file_path: null, title: "B", artist: null, album: null, genre: null, key: null, bpm: null },
];

function payload(name: string, tracks: TrackRowOut[]): SmartlistTracksOut {
  return {
    smartlist_id: name, name, rule_summary: "", order_by: "name",
    items: tracks.map((t) => t.stable_id), tracks, total: tracks.length,
  };
}

describe("trackHitFromRow", () => {
  it("maps file_path to path, and a missing file to an empty path", () => {
    expect(trackHitFromRow(ROWS[0])).toEqual({
      stable_id: "a", path: "/tmp/a.mp3", title: "A", artist: "X", album: "Al", genre: "techno", key: "8A", bpm: 124,
    });
    expect(trackHitFromRow(ROWS[1]).path).toBe("");
  });
});

describe("useSmartlistTracks", () => {
  beforeEach(() => {
    invokeMock.mockReset();
  });

  it("stays idle and calls nothing with no selection", () => {
    const { result } = renderHook(() => useSmartlistTracks(null));
    expect(result.current).toEqual({ status: "idle", tracks: [] });
    expect(invokeMock).not.toHaveBeenCalled();
  });

  it("loads with zero tracks, then yields the payload rows in order", async () => {
    let resolve!: (out: SmartlistTracksOut) => void;
    invokeMock.mockReturnValue(new Promise<SmartlistTracksOut>((done) => { resolve = done; }));
    const { result } = renderHook(() => useSmartlistTracks("warm"));
    expect(result.current).toEqual({ status: "loading", smartlistId: "warm", tracks: [] });
    await act(async () => resolve(payload("Warm Up", ROWS)));
    expect(result.current).toEqual({
      status: "ready", smartlistId: "warm", name: "Warm Up", tracks: ROWS.map(trackHitFromRow),
    });
    expect(invokeMock).toHaveBeenCalledExactlyOnceWith("fetch_smartlist_tracks", { smartlistId: "warm" });
  });

  it.each([
    "SMARTLIST_NOT_FOUND: smartlist not found: warm",
    "SMARTLIST_EVAL_UNAVAILABLE: evaluator could not query tracks",
  ])("fails with the engine code: %s", async (error) => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    invokeMock.mockRejectedValue(error);
    const { result } = renderHook(() => useSmartlistTracks("warm"));
    await waitFor(() =>
      expect(result.current).toEqual({ status: "failed", smartlistId: "warm", error, tracks: [] }),
    );
  });

  it("drops a late answer for a smartlist that is no longer selected", async () => {
    const pending: Record<string, (out: SmartlistTracksOut) => void> = {};
    invokeMock.mockImplementation((_cmd: string, args: { smartlistId: string }) =>
      new Promise<SmartlistTracksOut>((done) => { pending[args.smartlistId] = done; }));
    const { result, rerender } = renderHook(({ id }) => useSmartlistTracks(id), {
      initialProps: { id: "old" as string | null },
    });
    rerender({ id: "new" });
    expect(result.current).toEqual({ status: "loading", smartlistId: "new", tracks: [] });
    await act(async () => pending.old(payload("Old", ROWS)));
    expect(result.current.status).toBe("loading");
    await act(async () => pending.new(payload("New", ROWS.slice(0, 1))));
    expect(result.current).toMatchObject({ status: "ready", name: "New", tracks: [trackHitFromRow(ROWS[0])] });
  });
});
