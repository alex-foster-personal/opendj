/**
 * Pure lane packing for the main-waveform word overlay (build unit:
 * wavestack word lanes; private-path-redacted).
 *
 * No DOM, no canvas, no runes: every function is a plain transform of REAL
 * aligner words (a structural subset of the LyricWord shape served at
 * /api/v1/tracks/{id}/lyrics, declared locally below as LaneInputWord so
 * this module imports nothing), unit-testable in isolation
 * (tests/unit/word-lanes.test.mjs) and cheap enough to run inside the
 * WaveRow repaint.
 *
 * TEXT WIDTH ESTIMATE: pure code cannot call canvas measureText, so label
 * width is estimated as chars * LANE_CHAR_W_PX. 5.6px/char is a deliberate
 * OVER-estimate of the average glyph advance of a 9px sans-serif (~4.5-5px),
 * so the packer errs toward dropping a word rather than visually colliding
 * two. The painter (WordLane.svelte) draws at LANE_FONT_PX with the same
 * constant for underlines/backing, keeping estimate and paint coherent; the
 * painter is DOM now, not canvas.
 *
 * MEMO CONTRACT (documented here, implemented by the caller): lane
 * assignment depends ONLY on word times, text widths and the px-per-second
 * scale - not on the window position. So assignLanes runs once per
 * (track, bucketPxPerS(pxPerS)) and sliceLanes does the per-frame work: one
 * binary search plus a walk over the visible words. Never re-assign per
 * frame in a rAF loop (private-path-redacted, word-lanes table).
 */

/** One aligner word as consumed by the packer - a structural subset of the
 * LyricWord shape served at /api/v1/tracks/{id}/lyrics. Declared locally
 * (not imported from $lib/api) so this module stays dependency-free. */
export interface LaneInputWord {
	idx: number;
	word: string;
	start_s: number | null;
	end_s: number | null;
}

/** Canvas font size the painter uses for lane words, CSS px. 11px (was 9):
 * the maintainer's Tue 1 Sep 2026 review called the 9px lanes too hard to read. The
 * canonical wave row (~36px CSS) still fits two 11px lanes under the 10px
 * marker band (the DOM layout in WordLane.svelte guards the arithmetic). */
export const LANE_FONT_PX = 11;
/** Estimated average glyph advance at LANE_FONT_PX (see header). Scaled with
 * the font (5.6 * 11/9), kept a deliberate over-estimate. */
export const LANE_CHAR_W_PX = 6.9;
/** Clear pixels required between two labels sharing a lane. */
export const LANE_WORD_GAP_PX = 5;
/** Rows the packer may use. The first two are the normal spread. Index 2
 * opens only when a word's onset still overlaps both of those, so a dense
 * passage keeps the word at its sung time instead of dropping it. */
export const LANE_COUNT = 3;
/** Rows used before the overflow row. Alternation stays inside this pair. */
export const PRIMARY_LANE_COUNT = 2;
/** px-per-second quantisation step for the memo key. Pitch moves pxPerS
 * continuously; a 1px/s bucket caps repacks at a handful per fader sweep
 * while keeping lane decisions visually indistinguishable. */
export const PX_PER_S_BUCKET = 1;

/** Marker band at the top of each wave row (cue markers). */
export const MARKER_BAND_PX = 10;
/** Vertical clearance between the two lyric lanes' text boxes. */
export const LANE_V_GAP_PX = 2;

/** Vertical centers, percent of the row, for the word overlay. Two rows keep
 * the historical 32/68 spread. Three rows squeeze into the same row height
 * (the 43px deck row cannot hold three 11px lines under the marker band, so
 * the third row is a percent, not another lyricLaneYs baseline). */
export const WORD_ROW_CENTER_PCT: { readonly 2: readonly number[]; readonly 3: readonly number[] } = {
	2: [32, 68],
	3: [18, 50, 82]
};

export function wordRowCenters(laneCount: 2 | 3): readonly number[] {
	return WORD_ROW_CENTER_PCT[laneCount];
}

/** Text baselines for the two lyric lanes, tucked under the marker band. */
export function lyricLaneYs(heightCss: number): [number, number] {
	if (heightCss < MARKER_BAND_PX + 2 * LANE_FONT_PX + LANE_V_GAP_PX) {
		throw new RangeError(
			`lyricLaneYs: row height ${heightCss}px cannot hold two ${LANE_FONT_PX}px lanes ` +
				`under the ${MARKER_BAND_PX}px marker band`
		);
	}
	const lane0 = MARKER_BAND_PX + LANE_FONT_PX;
	return [lane0, lane0 + LANE_FONT_PX + LANE_V_GAP_PX];
}

/** One word with a lane decision (window-independent). */
export interface LaneWord {
	/** Source word - `word.idx` is the track-level index used for the
	 * active-word highlight match. */
	word: LaneInputWord;
	lane: number;
	/** Estimated label width in px at LANE_FONT_PX (see header). */
	widthPx: number;
}

/** Whole-track lane assignment - the memoisable unit. */
export interface AssignedLanes {
	/** Placed words only, time-ordered. A word that fits none of the three
	 * rows at this scale is dropped whole (never clipped mid-glyph). */
	laneWords: LaneWord[];
	/** Widest label, used by sliceLanes for the left-edge lookback. */
	maxWidthPx: number;
	usedLane1: boolean;
	/** True when at least one word needed the overflow row. */
	usedLane2: boolean;
}

/** One placed word for one frame, x in CSS px from the window's left. */
export interface PackedLaneWord extends LaneWord {
	x: number;
}

export interface PackOpts {
	/** Scale used for the LANE DECISION when it differs from the draw scale
	 * (the memo passes the bucketed value; x stays exact). */
	assignPxPerS?: number;
	/** Test hook: override the glyph-advance estimate. */
	charWidthPx?: number;
}

export function estimateLabelWidthPx(text: string, charWidthPx: number = LANE_CHAR_W_PX): number {
	return Math.max(1, text.length) * charWidthPx;
}

/** Quantise pxPerS for the memo key (round to PX_PER_S_BUCKET, floor 1). */
export function bucketPxPerS(pxPerS: number): number {
	if (!Number.isFinite(pxPerS) || pxPerS <= 0) {
		throw new RangeError(`bucketPxPerS: pxPerS must be finite and > 0, got ${pxPerS}`);
	}
	return Math.max(PX_PER_S_BUCKET, Math.round(pxPerS / PX_PER_S_BUCKET) * PX_PER_S_BUCKET);
}

/**
 * Assign every timed word a lane, greedily, for the whole track.
 *
 * Rules (all in absolute px at `pxPerS`, so the result is window-free):
 *   1. words with a null start_s cannot be placed and are skipped - an
 *      unaligned word has no honest position;
 *   2. each placed word stays at its onset x. The preferred row alternates
 *      0, 1, 0, ... If that row's cursor is still ahead of the onset, the
 *      other primary row is tried. The third row is used only when both
 *      primary rows would overlap the word. If all three are busy the word
 *      is DROPPED whole (never shifted off its onset, never clipped);
 *   3. cursors only advance, so within a row no two labels can overlap by
 *      construction (the property the unit test sweeps).
 */
export function assignLanes(
	words: LaneInputWord[],
	pxPerS: number,
	opts: PackOpts = {}
): AssignedLanes {
	if (!Number.isFinite(pxPerS) || pxPerS <= 0) {
		throw new RangeError(`assignLanes: pxPerS must be finite and > 0, got ${pxPerS}`);
	}
	const charW = opts.charWidthPx ?? LANE_CHAR_W_PX;
	const laneWords: LaneWord[] = [];
	const cursors = new Array<number>(LANE_COUNT).fill(-Infinity);
	let maxWidthPx = 0;
	let usedLane1 = false;
	let usedLane2 = false;
	let prevStart = -Infinity;
	let lastPrimary = -1;
	for (const word of words) {
		if (word.start_s === null) continue;
		if (word.start_s < prevStart) {
			throw new Error(
				`assignLanes: words not time-ordered at idx ${word.idx} ` +
					`(start_s ${word.start_s} after ${prevStart}) - upstream contract breach`
			);
		}
		prevStart = word.start_s;
		const x = word.start_s * pxPerS;
		const widthPx = estimateLabelWidthPx(word.word, charW);
		const preferred = (lastPrimary + 1) % PRIMARY_LANE_COUNT;
		const other = preferred === 0 ? 1 : 0;
		let lane: number | null = null;
		if (x >= cursors[preferred]) lane = preferred;
		else if (x >= cursors[other]) lane = other;
		else if (x >= cursors[2]) lane = 2;
		if (lane === null) continue; // dropped whole - every row still occupied
		cursors[lane] = x + widthPx + LANE_WORD_GAP_PX;
		// Overflow does not steal the two-row rhythm: the next word still
		// prefers the row this one could not take.
		lastPrimary = lane === 2 ? preferred : lane;
		if (widthPx > maxWidthPx) maxWidthPx = widthPx;
		if (lane === 1) usedLane1 = true;
		if (lane === 2) usedLane2 = true;
		laneWords.push({ word, lane, widthPx });
	}
	return { laneWords, maxWidthPx, usedLane1, usedLane2 };
}

/** First index in laneWords with start_s >= tSec (binary search; laneWords
 * inherit time order from assignLanes). */
function _firstAtOrAfter(laneWords: LaneWord[], tSec: number): number {
	let lo = 0;
	let hi = laneWords.length;
	while (lo < hi) {
		const mid = (lo + hi) >> 1;
		if ((laneWords[mid].word.start_s as number) < tSec) lo = mid + 1;
		else hi = mid;
	}
	return lo;
}

/**
 * Per-frame window slice: one binary search + a walk over visible words.
 * x is computed at the DRAW scale (exact pxPerSec), which may differ from
 * the assignment scale by up to half a PX_PER_S_BUCKET - a sub-2px drift
 * across the window, accepted so word onsets track the waveform exactly.
 */
export function sliceLanes(
	assigned: AssignedLanes,
	tLeftSec: number,
	pxPerSec: number,
	widthCss: number
): PackedLaneWord[] {
	const { laneWords, maxWidthPx } = assigned;
	const tRight = tLeftSec + widthCss / pxPerSec;
	// A label starting up to maxWidthPx before the left edge can still poke in.
	const from = _firstAtOrAfter(laneWords, tLeftSec - maxWidthPx / pxPerSec);
	const packed: PackedLaneWord[] = [];
	for (let i = from; i < laneWords.length; i++) {
		const lw = laneWords[i];
		const start = lw.word.start_s as number;
		if (start >= tRight) break;
		const x = (start - tLeftSec) * pxPerSec;
		if (x + lw.widthPx <= 0) continue;
		packed.push({ word: lw.word, lane: lw.lane, widthPx: lw.widthPx, x });
	}
	return packed;
}

/**
 * Widest each packed word may be drawn, in CSS px: the distance to the next
 * word in ITS OWN lane (pin 6b1da5a8). The packer already spaces a lane by
 * ESTIMATED label widths; this caps the real, painted box, which can be wider
 * than the estimate (the active word is bold, and the backing adds padding).
 * Parallel to `packed`; null = last visible word in its lane, nothing to run
 * into. Same contract as the line lane's lyricLaneWidthPercent.
 */
export function laneWordMaxWidthsPx(packed: readonly PackedLaneWord[]): (number | null)[] {
	const caps: (number | null)[] = new Array(packed.length).fill(null);
	const nextXByLane = new Map<number, number>();
	for (let i = packed.length - 1; i >= 0; i--) {
		const { lane, x } = packed[i];
		const nextX = nextXByLane.get(lane);
		if (nextX !== undefined) {
			if (nextX <= x) {
				throw new Error(`the next word in lane ${lane} must start later: ${nextX} <= ${x}`);
			}
			caps[i] = nextX - x;
		}
		nextXByLane.set(lane, x);
	}
	return caps;
}

/**
 * Waveform window geometry for one frame: the window shown is
 * `windowSeconds * pitch` seconds of track time centred on the playhead
 * (the same semantic the main's lyrics-lane.ts lyricLanePositionPercent
 * encodes: `50 + (t - pos) / (windowSeconds * pitch * 1000) * 100`).
 * Returns the left edge of that window in track seconds and the resulting
 * px-per-second scale, ready to feed sliceLanes/packWordLanes.
 */
export function laneWindow(args: {
	positionMs: number;
	pitch: number;
	widthCss: number;
	windowSeconds: number;
	/** Where the playhead sits across the row, 0..1 (WAVEZOOM-6802c). Required. */
	playheadFrac: number;
}): { tLeftSec: number; pxPerS: number } {
	const { positionMs, pitch, widthCss, windowSeconds, playheadFrac } = args;
	if (!Number.isFinite(playheadFrac) || playheadFrac < 0 || playheadFrac > 1) {
		throw new Error(`laneWindow: playheadFrac must be within 0..1, got ${playheadFrac}`);
	}
	if (
		!Number.isFinite(positionMs) ||
		!Number.isFinite(pitch) ||
		!Number.isFinite(widthCss) ||
		!Number.isFinite(windowSeconds)
	) {
		throw new RangeError(`laneWindow: all inputs must be finite, got ${JSON.stringify(args)}`);
	}
	if (pitch <= 0 || widthCss <= 0 || windowSeconds <= 0) {
		throw new RangeError(
			`laneWindow: pitch, widthCss and windowSeconds must be > 0, got ${JSON.stringify(args)}`
		);
	}
	const windowSpanSec = windowSeconds * pitch;
	return {
		tLeftSec: positionMs / 1000 - windowSpanSec * playheadFrac,
		pxPerS: widthCss / windowSpanSec
	};
}

/**
 * Track-level idx of the PLACED word active at tSec under the half-open
 * [start_s, end_s) rule, else null. Operates on placed words on purpose:
 * the highlight can only apply to a word that is drawn. A word with a null
 * end_s has no honest active span and is never active.
 */
export function activeLaneWordIdx(laneWords: LaneWord[], tSec: number): number | null {
	const at = _firstAtOrAfter(laneWords, tSec);
	for (const i of [at, at - 1]) {
		if (i < 0 || i >= laneWords.length) continue;
		const { start_s, end_s, idx } = laneWords[i].word;
		if (start_s === null || end_s === null) continue;
		if (tSec >= start_s && tSec < end_s) return idx;
	}
	return null;
}
