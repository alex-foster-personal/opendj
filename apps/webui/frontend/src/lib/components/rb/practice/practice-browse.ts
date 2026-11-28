/**
 * BROWSE and LOAD for the practice route (#15628, parent #10254).
 *
 * On `/practice/<device>` the replica's BROWSE knob and LOAD buttons go to the
 * registered `BrowseAdapter`, and only the library panel registers one. This is
 * the practice side as a pure module (selection, clamping, load dispatch and
 * the empty-list explanation), so the column that registers it stays a view.
 */
import type { DeckId } from '$lib/rb/deck-id';
import type { BrowseAdapter } from '$lib/rb/midi/browse-adapter';

/** Hover title for BROWSE and LOAD while the practice list has no tracks. */
export const PRACTICE_BROWSE_EMPTY_REASON =
	'No tracks to browse here yet: open a playlist in the practice library first.';

export interface PracticeBrowseRow {
	stable_id: string;
}

export interface PracticeBrowseOptions<R extends PracticeBrowseRow> {
	/** The rows in display order, read on every call so a refreshed list is seen. */
	rows: () => readonly R[];
	/** The row selected at start, or null for none. */
	selectedId: string | null;
	load: (row: R, deck: DeckId) => void;
}

export interface PracticeBrowse extends BrowseAdapter {
	selectedId(): string | null;
	/** Why BROWSE and LOAD do nothing, or null while there are rows. */
	emptyReason(): string | null;
}

export function createPracticeBrowse<R extends PracticeBrowseRow>(
	opts: PracticeBrowseOptions<R>
): PracticeBrowse {
	let selected = opts.selectedId;

	function selectedIndex(rows: readonly R[]): number {
		return selected === null ? -1 : rows.findIndex((row) => row.stable_id === selected);
	}

	return {
		/** One detent moves one row; the ends hold rather than wrap. */
		moveSelection(delta: number): void {
			const rows = opts.rows();
			if (rows.length === 0 || delta === 0) return;
			const from = selectedIndex(rows);
			const start = from < 0 ? (delta > 0 ? -1 : rows.length) : from;
			const to = Math.min(rows.length - 1, Math.max(0, start + Math.trunc(delta)));
			selected = rows[to].stable_id;
		},
		loadSelected(deck: DeckId): void {
			const rows = opts.rows();
			const at = selectedIndex(rows);
			if (at < 0) return;
			opts.load(rows[at], deck);
		},
		selectedId: () => selected,
		emptyReason: () => (opts.rows().length === 0 ? PRACTICE_BROWSE_EMPTY_REASON : null)
	};
}
