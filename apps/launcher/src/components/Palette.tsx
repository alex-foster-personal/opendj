import { Command } from "cmdk";
import { useState } from "react";

import DragToasts from "./DragToasts";
import { emptyMessage, searchNoticeMessage, smartlistMessage } from "./emptyState";
import TrackRow from "./TrackRow";
import { useDragEvents } from "../hooks/useDragEvents";
import { useFrecency } from "../hooks/useFrecency";
import { useSearch } from "../hooks/useSearch";
import { useSmartlistTracks } from "../hooks/useSmartlistTracks";
import { useSmartlists } from "../hooks/useSmartlists";
import type { TrackHit } from "../types";

const NO_TRACKS: TrackHit[] = [];

export default function Palette() {
  const [query, setQuery] = useState("");
  const [selectedSmartlistId, setSelectedSmartlistId] = useState<string | null>(null);
  const members = useSmartlistTracks(selectedSmartlistId);
  const paletteVisible = true;
  const frecency = useFrecency(paletteVisible);
  const frecent = frecency.status === "ready" ? frecency.top : NO_TRACKS;
  const search = useSearch(query, frecent);
  const smartlists = useSmartlists(query);
  const smartlistNotice = smartlistMessage(smartlists, query);
  const results = search.hits;
  // Subscribe to drag-lifecycle events from commands/drag.rs so the React
  // layer can surface start / success / fallback / failure feedback instead
  // of leaving the user guessing (UI-REVIEW-2026-04-17 launcher gap).
  const [toasts, dismissToast] = useDragEvents();
  const failed = search.status === "failed" || frecency.status === "failed";
  // Null only when the search is settled, which is the one state with nothing
  // to report about it.
  const notice = searchNoticeMessage(search, query);
  const selectedName =
    members.status === "ready"
      ? members.name
      : smartlists.rows.find((row) => row.id === selectedSmartlistId)?.name ?? "";
  // Typing goes back to search, so search hits and smartlist members never share the list.
  const changeQuery = (next: string) => {
    setSelectedSmartlistId(null);
    setQuery(next);
  };

  return (
    <div className="palette-shell">
      <Command shouldFilter={false} label="Hyper-K Launcher" className="palette-command">
        <Command.Input
          value={query}
          onValueChange={changeQuery}
          placeholder="Search tracks and smartlists..."
          autoFocus
          className="palette-input"
        />
        <Command.List
          className={
            search.status === "searching" ? "palette-list palette-list-stale" : "palette-list"
          }
        >
          {selectedSmartlistId !== null && (
            <section aria-label="Smartlist tracks">
              <h2 className="palette-section-heading">{selectedName}</h2>
              <button
                type="button"
                className="palette-smartlist-back"
                onClick={() => setSelectedSmartlistId(null)}
              >
                Back
              </button>
              {members.status === "loading" && (
                <div className="palette-empty" role="status">
                  Loading smartlist tracks...
                </div>
              )}
              {members.status === "failed" && (
                <div className="palette-empty palette-empty-failed" role="status">
                  Could not load smartlist: {members.error}
                </div>
              )}
              {members.status === "ready" && members.tracks.length === 0 && (
                <div className="palette-empty" role="status">
                  No tracks match this smartlist.
                </div>
              )}
              {members.tracks.map((t) => (
                <TrackRow key={t.stable_id} track={t} />
              ))}
            </section>
          )}
          {selectedSmartlistId === null && (
          <section aria-label="Tracks">
            <h2 className="palette-section-heading">Tracks</h2>
            {notice !== null && (
              // Rendered independently of `results.length`. Both non-ready states
              // retain the previous rows, so an empty-list-only notice is silent
              // in exactly the case where stale rows look like current matches.
              <div
                className={failed ? "palette-empty palette-empty-failed" : "palette-empty"}
                role="status"
              >
                {notice}
              </div>
            )}
            {results.length === 0 && notice === null && (
              <div
                className={failed ? "palette-empty palette-empty-failed" : "palette-empty"}
                role="status"
              >
                {emptyMessage(frecency, query)}
              </div>
            )}
            {results.map((t) => (
              <TrackRow key={t.stable_id} track={t} />
            ))}
          </section>
          )}
          <section aria-label="Smartlists">
            <h2 className="palette-section-heading">Smartlists</h2>
            {smartlistNotice !== null && (
              <div
                className={
                  smartlists.status === "failed" ? "palette-empty palette-empty-failed" : "palette-empty"
                }
                role="status"
              >
                {smartlistNotice}
              </div>
            )}
            {smartlists.rows.length > 0 && (
              <ul className="palette-smartlists">
                {smartlists.rows.map((row) => (
                  <li key={row.id} data-smartlist-id={row.id} className="palette-smartlist">
                    <button
                      type="button"
                      className="palette-smartlist-open"
                      aria-pressed={row.id === selectedSmartlistId}
                      onClick={() => setSelectedSmartlistId(row.id)}
                    >
                      <div className="palette-title">{row.name}</div>
                      <div className="palette-smartlist-summary">{row.rule_summary}</div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </Command.List>
      </Command>
      <DragToasts toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}
