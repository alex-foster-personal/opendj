import { invoke } from "@tauri-apps/api/core";
import { useEffect, useState } from "react";

import { tauriInvokeErrorMessage } from "../lib/tauriInvokeError";
import type { SmartlistSummary } from "../types";

export type SmartlistsState =
  | { status: "loading"; rows: [] }
  | { status: "ready"; rows: SmartlistSummary[] }
  | { status: "failed"; rows: []; error: string };

/** Read the engine list once per mount; query changes filter only that payload. */
export function useSmartlists(query: string): SmartlistsState {
  const [state, setState] = useState<SmartlistsState>({ status: "loading", rows: [] });

  useEffect(() => {
    let active = true;
    invoke<SmartlistSummary[]>("list_engine_smartlists").then(
      (rows) => {
        if (active) setState({ status: "ready", rows });
      },
      (error: unknown) => {
        if (active) setState({ status: "failed", rows: [], error: tauriInvokeErrorMessage(error) });
      },
    );
    return () => { active = false; };
  }, []);

  if (state.status !== "ready") return state;
  const q = query.trim().toLowerCase();
  return {
    status: "ready",
    rows: state.rows.filter((row) =>
      row.name.toLowerCase().includes(q) || row.rule_summary.toLowerCase().includes(q),
    ),
  };
}
