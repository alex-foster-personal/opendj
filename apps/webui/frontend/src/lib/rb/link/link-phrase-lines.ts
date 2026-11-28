/**
 * Link phrase lines through the waveform rows (JOGWHEEL-06, mock v5 M-50):
 * a red line at bar 1 of every 4-bar phrase of the MASTER grid the LINK lane counts, drawn
 * BEHIND each row's waveform (after the background, before the bands), so
 * decks that sit on the session grid line up on the same red lines. They
 * scroll with the session beat, not with any deck, and exist only while LINK
 * is joined.
 *
 *   ✔︎ ✅ 🎯 JOGWHEEL-06 phrase lines sit on the session's phrase starts across the row.
 *     [if] the session beat is exactly on a phrase start [then] a line is at the row centre (the playhead)
 *     [if] the beat is half a phrase past it [then] the nearest lines are half a phrase either side
 *     [if] the window is 24 s at 124 BPM (12.4 bars) [then] at most 4 lines are written
 *   ✔︎ ✅ 🎯 P2-10 / LINK-108 the lines run through an ANCHOR, never through this laptop's raw beat 0:
 *     the MASTER deck's phrase start both laptops share (`link-master-grid.ts`, LINK-113), the
 *     same anchor the LINK lane numbers its bars from, so every row and the lane agree. (The
 *     #6471 rule anchored each row on its own deck's phrase rounded to a Link bar; a MASTER one
 *     beat off the Link bar then sat a beat off its own red lines.)
 *     [if] the anchor is 8 [then] beat 72 (64 + 8) has a line at the playhead; anchored on 0 it does not
 */

/** Bars per phrase (the mock's "bar 1 of each 4-bar phrase"). */
export const LINK_PHRASE_BARS = 4;
/** Upper bound on lines a row can hold (a 24 s window at 300 BPM is 7.5 phrases). */
export const LINK_PHRASE_MAX_LINES = 16;

/** x (css px) of each phrase start (`anchorBeat` + k phrases) in a row `widthPx` wide showing
 * `windowS` wall seconds centred on now; returns the count written into `xs`. */
export function fillLinkPhraseLines(
	xs: Float32Array,
	beatNow: number,
	anchorBeat: number,
	bpm: number,
	quantum: number,
	widthPx: number,
	windowS: number
): number {
	if (
		!Number.isFinite(beatNow) ||
		!Number.isFinite(anchorBeat) ||
		!(bpm > 0) ||
		!(quantum > 0) ||
		!(widthPx > 0) ||
		!(windowS > 0)
	)
		return 0;
	const phraseBeats = quantum * LINK_PHRASE_BARS;
	const pxPerBeat = (60 / bpm) * (widthPx / windowS);
	const halfBeats = (windowS / 2) * (bpm / 60);
	const first =
		anchorBeat + Math.ceil((beatNow - halfBeats - anchorBeat) / phraseBeats) * phraseBeats;
	let n = 0;
	for (let b = first; b <= beatNow + halfBeats && n < xs.length; b += phraseBeats) {
		xs[n] = widthPx / 2 + (b - beatNow) * pxPerBeat;
		n += 1;
	}
	return n;
}

/** WAVEOVL-03: `x` (css px) snapped to the nearest DEVICE pixel, so a line steps by
 * 1/dpr css px rather than a whole css px (half-pixel steps on a 2x display). */
export function snapToDevicePx(x: number, dpr: number): number {
	if (!(dpr > 0) || !Number.isFinite(dpr))
		throw new RangeError(`snapToDevicePx: dpr must be > 0, got ${dpr}`);
	return Math.round(x * dpr) / dpr;
}

/** Paint the lines (call right after the row background). Each 2 css px line is centred on
 * its device-pixel-snapped x. */
export function drawLinkPhraseLines(
	ctx: CanvasRenderingContext2D,
	lines: { xs: Float32Array; count: number; color: string; dpr: number },
	heightPx: number
): void {
	ctx.fillStyle = lines.color;
	ctx.globalAlpha = 0.7;
	for (let i = 0; i < lines.count; i += 1)
		ctx.fillRect(snapToDevicePx(lines.xs[i], lines.dpr) - 1, 0, 2, heightPx);
	ctx.globalAlpha = 1;
}
