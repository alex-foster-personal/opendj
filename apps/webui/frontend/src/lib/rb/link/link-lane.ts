/**
 * LINK lane, pure half (mock v5 V3-6, Q4): the lane collapses to 8 px with no
 * peers (M-47), counts the beats of each bar 1-4 like a click track with bar 1
 * of each phrase in red (M-48 as amended by LINK-108), shows the session BPM
 * in its gutter (LINK-110), and explains itself after a 1 s hover (M-49).
 * No Svelte, no DOM; per-frame helpers allocate nothing.
 *
 * LINK-108, as amended twice on Mon 12 Oct 2026. #6466 switched the numbers to
 * beats 1-4 within the Link bar, because bars numbered from each laptop's raw
 * Link count disagreed between laptops (Link shares only the beat PHASE within
 * the quantum). the maintainer at 22:53: "surely red line should be downbeat of each and
 * the numbers should match beatgrids?", then at 22:55, of bars in a 4-bar
 * phrase: "oh I see - phrase is 4 bars not beats - OK no that's smart". So the
 * lane numbers BARS 1-4 within the phrase again, now anchored on the MASTER
 * deck's beatgrid both laptops share (`link-master-grid.ts`, LINK-113): 1 is
 * the MASTER phrase start, each number sits on a MASTER downbeat (a red bar
 * line), beat ticks between bars stay unnumbered.
 */
import { LINK_PHRASE_BARS } from '$lib/rb/link/link-phrase-lines';

/** Lane height with a peer (matches --rb-link-lane-h in theme.css) and collapsed with none. */
export const SYNC_LANE_H_PX = 14;
export const SYNC_LANE_COLLAPSED_H_PX = 8;
/** Bars per phrase: the numbers count 1..BARS_PER_PHRASE and bar 1 is the phrase mark. One value
 * with the red phrase lines WaveRow draws through the rows (M-50), so lane and rows agree. */
export const BARS_PER_PHRASE = LINK_PHRASE_BARS;
/** Numbers are drawn only when a BAR is at least this wide, so they never collide
 * (one bold 10 px digit is ~6 px, drawn 3 px right of its line). */
export const BAR_NUMBER_MIN_PX = 12;
export const SYNC_LANE_TIP_DELAY_MS = 1000;
export const SYNC_LANE_TIP_TEXT =
	"LINK lane: the shared beat both laptops play to, on the MASTER deck's beatgrid. Red lines are its downbeats, numbered 1 to 4 through each 4-bar phrase, the same on both laptops; 1 is the phrase start.";
/** One string per bar number, built once (never per frame). */
export const BAR_NUMBER_TEXT: readonly string[] = Array.from({ length: LINK_PHRASE_BARS }, (_, i) =>
	String(i + 1)
);

/** 8 px with nobody to share a beat with, else the full lane. */
export function syncLaneHeightPx(hasPeer: boolean): number {
	return hasPeer ? SYNC_LANE_H_PX : SYNC_LANE_COLLAPSED_H_PX;
}

/** The first beat index `fillSyncLaneGrid` writes, so line i is beat `first + i`. */
export function syncLaneFirstBeat(beatNow: number, bpm: number, windowS: number): number {
	return Math.ceil(beatNow - (windowS / 2) * (bpm / 60));
}

function _mod(x: number, period: number): number {
	return x - period * Math.floor(x / period);
}

/** LINK-108: the lane's number for the whole session beat `beat`: its bar in the phrase, 1..4,
 * on a bar line (every quantum beats from `anchorBeat`, a MASTER phrase start), else 0 (a beat
 * tick, unnumbered). `anchorBeat` is the shared grid (`linkLaneGrid`), so both laptops agree. */
export function laneBarInPhrase(beat: number, anchorBeat: number, quantum: number): number {
	const intoPhrase = _mod(beat - anchorBeat, quantum * BARS_PER_PHRASE);
	return _mod(intoPhrase, quantum) === 0 ? intoPhrase / quantum + 1 : 0;
}

/** True on bar 1 of a phrase: every quantum * 4 beats from `anchorBeat`, the MASTER phrase
 * start both laptops share (`linkLaneGrid`, LINK-113), never this laptop's raw beat 0. */
export function isPhraseStart(beat: number, quantum: number, anchorBeat: number): boolean {
	const span = quantum * BARS_PER_PHRASE;
	return (((beat - anchorBeat) % span) + span) % span === 0;
}

/** Whether the lane numbers its bars: a peer, a tempo, and at least BAR_NUMBER_MIN_PX per bar. */
export function showBarNumbers(
	hasPeer: boolean,
	bpm: number,
	quantum: number,
	widthPx: number,
	windowS: number
): boolean {
	if (!hasPeer || !(bpm > 0) || !(quantum > 0) || !(widthPx > 0) || !(windowS > 0)) return false;
	const pxPerBar = quantum * (60 / bpm) * (widthPx / windowS);
	return pxPerBar >= BAR_NUMBER_MIN_PX;
}

/** LINK-110: the session tempo for the lane's gutter, or null when Link has not reported one. */
export function syncLaneBpmReadout(bpm: number | null): { text: string; title: string } | null {
	if (bpm === null || !Number.isFinite(bpm) || !(bpm > 0)) return null;
	return {
		text: bpm.toFixed(1),
		title: `Link session tempo: ${bpm.toFixed(2)} BPM, the shared MASTER tempo every linked laptop plays to (Compatible filters to it while Link is joined).`
	};
}
