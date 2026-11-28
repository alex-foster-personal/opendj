// Pure helpers for the playlist arc strip (issue #15732, parent #10413): per-position
// energy/BPM series, SVG polyline runs that break at gaps, and tempo drift over a window
// of consecutive edges. The strip component only draws what these return.

export interface ArcRow {
	bpm: number | null;
	energy: number | null;
	target_energy?: number | null;
}

export interface ArcSeries {
	energy: (number | null)[];
	bpm: (number | null)[];
	/** Null when no row carries a finite target energy. */
	target: (number | null)[] | null;
}

export interface TempoDrift {
	/** Signed, unrounded: (lastBpm - firstBpm) / firstBpm * 100. */
	percent: number;
	startIndex: number;
	endIndex: number;
}

function finiteOrNull(value: number | null | undefined): number | null {
	return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

export function playlistArcSeries(rows: readonly ArcRow[]): ArcSeries {
	const target = rows.map((row) => finiteOrNull(row.target_energy));
	return {
		energy: rows.map((row) => finiteOrNull(row.energy)),
		bpm: rows.map((row) => finiteOrNull(row.bpm)),
		target: target.some((value) => value !== null) ? target : null
	};
}

/** Largest percent BPM change between the first and last row of any `window` consecutive edges. */
export function tempoDrift(rows: readonly ArcRow[], window = 5): TempoDrift | null {
	if (!Number.isInteger(window) || window <= 0) {
		throw new RangeError(`window must be a positive integer, got ${window}`);
	}
	if (rows.length < 2) return null;
	const edges = Math.min(window, rows.length - 1);
	let best: TempoDrift | null = null;
	for (let start = 0; start + edges < rows.length; start++) {
		const first = finiteOrNull(rows[start].bpm);
		const last = finiteOrNull(rows[start + edges].bpm);
		if (first === null || last === null || first <= 0 || last <= 0) continue;
		const percent = ((last - first) / first) * 100;
		if (best === null || Math.abs(percent) > Math.abs(best.percent)) {
			best = { percent, startIndex: start, endIndex: start + edges };
		}
	}
	return best;
}

function formatCoord(n: number): string {
	return String(Math.round(n * 100) / 100);
}

/** One SVG `points` string per contiguous non-null run; x keeps each row's slot. */
export function arcPolyline(
	series: readonly (number | null)[],
	width: number,
	height: number,
	domain?: { min: number; max: number }
): string[] {
	if (!Number.isFinite(width) || width <= 0 || !Number.isFinite(height) || height <= 0) {
		throw new RangeError(`width and height must be finite and positive, got ${width}x${height}`);
	}
	if (domain && domain.max < domain.min) {
		throw new RangeError(`domain max ${domain.max} is below min ${domain.min}`);
	}
	const values = series.filter((v): v is number => v !== null);
	if (values.length === 0) return [];
	const min = domain ? domain.min : Math.min(...values);
	const max = domain ? domain.max : Math.max(...values);
	const n = series.length;
	const xAt = (i: number): number => (n === 1 ? width / 2 : (i / (n - 1)) * width);
	const yAt = (v: number): number =>
		max === min ? height / 2 : height - ((v - min) / (max - min)) * height;

	const runs: string[] = [];
	let run: string[] = [];
	for (let i = 0; i < n; i++) {
		const v = series[i];
		if (v === null) {
			if (run.length > 0) runs.push(run.join(' '));
			run = [];
		} else {
			run.push(`${formatCoord(xAt(i))},${formatCoord(yAt(v))}`);
		}
	}
	if (run.length > 0) runs.push(run.join(' '));
	return runs;
}
