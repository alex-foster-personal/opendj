import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

const invokeMock = vi.fn();
vi.mock("@tauri-apps/api/core", () => ({ invoke: (...args: unknown[]) => invokeMock(...args) }));

import { useSmartlists } from "../useSmartlists";
import type { SmartlistSummary } from "../../types";

// Synthetic command payloads exercise the real hook at its IPC boundary.
const ROWS: SmartlistSummary[] = [
  { id: "warm", name: "Warm Up", rule_summary: "bpm < 120", order_by: "name" },
  { id: "peak", name: "Peak Time", rule_summary: "genre contains Techno", order_by: "bpm" },
];

describe("useSmartlists", () => {
  beforeEach(() => {
    invokeMock.mockReset();
  });

  it("loads once, keeps zero rows pending, and filters with the latest query", async () => {
    let resolve!: (rows: SmartlistSummary[]) => void;
    invokeMock.mockReturnValue(new Promise<SmartlistSummary[]>((done) => { resolve = done; }));
    const { result, rerender } = renderHook(({ query }) => useSmartlists(query), {
      initialProps: { query: "" },
    });
    expect(result.current).toEqual({ status: "loading", rows: [] });
    rerender({ query: "techno" });
    expect(result.current).toEqual({ status: "loading", rows: [] });
    await act(async () => resolve(ROWS));
    expect(result.current).toEqual({ status: "ready", rows: [ROWS[1]] });
    expect(invokeMock).toHaveBeenCalledExactlyOnceWith("list_engine_smartlists");
  });

  it("preserves the exact payload and engine order for blank queries", async () => {
    invokeMock.mockResolvedValue(ROWS);
    const { result } = renderHook(() => useSmartlists("   "));
    await waitFor(() => expect(result.current).toEqual({ status: "ready", rows: ROWS }));
  });

  it("reports a successful empty engine list", async () => {
    invokeMock.mockResolvedValue([]);
    const { result } = renderHook(() => useSmartlists(""));
    await waitFor(() => expect(result.current).toEqual({ status: "ready", rows: [] }));
  });

  it.each([new Error("engine disconnected"), "SMARTLISTS_DB_UNAVAILABLE"])(
    "preserves failure text with zero rows: %s", async (error) => {
      invokeMock.mockRejectedValue(error);
      const { result } = renderHook(() => useSmartlists(""));
      await waitFor(() => expect(result.current).toEqual({
        status: "failed", rows: [], error: error instanceof Error ? error.message : error,
      }));
    },
  );

  it("matches names or summaries, trims case-insensitively, and restores on clear", async () => {
    invokeMock.mockResolvedValue(ROWS);
    const { result, rerender } = renderHook(({ query }) => useSmartlists(query), {
      initialProps: { query: "" },
    });
    await waitFor(() => expect(result.current.status).toBe("ready"));
    for (const [query, rows] of [
      [" wArM ", [ROWS[0]]], [" TECHNO ", [ROWS[1]]], ["p", ROWS],
      ["missing", []], ["", ROWS],
    ] as const) {
      rerender({ query });
      expect(result.current).toEqual({ status: "ready", rows });
    }
    expect(invokeMock).toHaveBeenCalledTimes(1);
  });

  it.each(["resolve", "reject"] as const)("ignores late %s after unmount", async (outcome) => {
    let resolve!: (rows: SmartlistSummary[]) => void;
    let reject!: (error: Error) => void;
    invokeMock.mockReturnValue(new Promise<SmartlistSummary[]>((done, fail) => {
      resolve = done;
      reject = fail;
    }));
    const { result, unmount } = renderHook(() => useSmartlists(""));
    unmount();
    await act(async () => {
      if (outcome === "resolve") resolve(ROWS);
      else if (outcome === "reject") reject(new Error("engine gone"));
    });
    expect(result.current).toEqual({ status: "loading", rows: [] });
  });
});
