/**
 * Rows-complete tracker for a playlist switch (#15557, parent #9418): the maintainer's
 * target is under 300 ms from the click until the visible rows show text,
 * preview strip and artwork, and `library-switch-first-rows` measures only the
 * text. The pane is told when each visible row's text, strip and artwork
 * settle; once every row has all three this reports one total with a
 * rows / strips / artwork split, exactly once.
 *
 * Pure: the clock is injected, nothing here touches the DOM or the perf log.
 * Wiring into the pane fill and library-perf.ts is a separate step.
 */

export interface RowsCompleteTimings {
	/** Click to the last of every settle below. */
	total_ms: number;
	/** Click to the last visible row's text paint. */
	rows_ms: number;
	/** Click to the last preview strip settling (a strip, or a pending verdict). */
	strips_ms: number;
	/** Click to the last artwork settling (load, error, or no artwork). */
	artwork_ms: number;
}

export interface RowsCompleteTrackerOptions {
	/** The visible window's row ids; settles for any other id are ignored. */
	rowIds: readonly string[];
	/** The click, on the same clock as `now`. */
	startMs: number;
	now: () => number;
	onComplete: (timings: RowsCompleteTimings) => void;
}

interface RowTimes {
	text: number | null;
	strip: number | null;
	artwork: number | null;
}

export function createRowsCompleteTracker(options: RowsCompleteTrackerOptions) {
	const rows = new Map<string, RowTimes>(
		options.rowIds.map((id) => [id, { text: null, strip: null, artwork: null }])
	);
	let done = false;

	const maxOf = (field: keyof RowTimes): number =>
		Math.max(0, ...[...rows.values()].map((row) => (row[field] ?? 0) - options.startMs));

	const finishIfComplete = (): void => {
		if (done) return;
		for (const row of rows.values()) {
			if (row.text === null || row.strip === null || row.artwork === null) return;
		}
		done = true;
		const rows_ms = maxOf('text');
		const strips_ms = maxOf('strip');
		const artwork_ms = maxOf('artwork');
		options.onComplete({
			total_ms: Math.max(rows_ms, strips_ms, artwork_ms),
			rows_ms,
			strips_ms,
			artwork_ms
		});
	};

	/** First settle wins; an id outside the window or a repeat is ignored. */
	const settle = (id: string, field: keyof RowTimes, at: number): void => {
		const row = rows.get(id);
		if (row === undefined || row[field] !== null || done) return;
		row[field] = at;
		finishIfComplete();
	};

	return {
		/** The row's text painted. A row whose `artwork_available` is false has
		 * no artwork to wait for, so its artwork settles at the same moment. */
		textPainted(id: string, row: { artworkAvailable?: boolean } = {}): void {
			const at = options.now();
			if (row.artworkAvailable === false) {
				const times = rows.get(id);
				if (times !== undefined && times.artwork === null) times.artwork = at;
			}
			settle(id, 'text', at);
		},
		/** The row's preview strip drew, or the pane showed its pending verdict. */
		stripSettled(id: string): void {
			settle(id, 'strip', options.now());
		},
		/** The row's artwork loaded or errored. */
		artworkSettled(id: string): void {
			settle(id, 'artwork', options.now());
		},
		get complete(): boolean {
			return done;
		}
	};
}
