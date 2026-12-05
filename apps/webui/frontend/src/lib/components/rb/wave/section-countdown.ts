/**
 * Section countdown (#15556, parent #9658): which section the playhead is in,
 * the next section's label, and how many bars until it starts, for the sticky
 * section title and the "DROP in 8 bars" countdown (prefs
 * `sections_sticky_title` and `sections_next_countdown`).
 *
 * Bars are counted on the beat grid itself, not on a fixed BPM, so a tempo
 * change between the playhead and the next section counts the beats the deck
 * will actually play. Pure: no runes, no DOM.
 */
import type { SectionSpan } from './sections';

export interface SectionCountdown {
	/** Index of the span holding the playhead; -1 before the first span. */
	currentIndex: number;
	currentLabel: string | null;
	/** The following span's label; null in the last span. */
	nextLabel: string | null;
	/** Whole bars (rounded up) until the next span starts; null when there is
	 * no next span or no grid beat to count. */
	barsRemaining: number | null;
}

/** Grid beats from the playhead up to (not including) `untilMs`, by binary search. */
export function beatsBetween(beatsMs: readonly number[], fromMs: number, untilMs: number): number {
	const firstAtOrAfter = (t: number): number => {
		let lo = 0;
		let hi = beatsMs.length;
		while (lo < hi) {
			const mid = (lo + hi) >> 1;
			if (beatsMs[mid] < t) lo = mid + 1;
			else hi = mid;
		}
		return lo;
	};
	return Math.max(0, firstAtOrAfter(untilMs) - firstAtOrAfter(fromMs));
}

export function sectionCountdown(
	playheadMs: number,
	spans: readonly Pick<SectionSpan, 'start_s' | 'end_s' | 'label'>[],
	beatsMs: readonly number[],
	beatsPerBar = 4
): SectionCountdown | null {
	if (spans.length === 0 || !Number.isFinite(playheadMs)) return null;
	const playheadS = playheadMs / 1000;
	let currentIndex = -1;
	for (let i = 0; i < spans.length; i++) {
		if (spans[i].start_s <= playheadS) currentIndex = i;
		else break;
	}
	const next = spans[currentIndex + 1] ?? null;
	let barsRemaining: number | null = null;
	if (next !== null && beatsMs.length > 0 && beatsPerBar > 0) {
		const beats = beatsBetween(beatsMs, playheadMs, next.start_s * 1000);
		barsRemaining = Math.ceil(beats / beatsPerBar);
	}
	return {
		currentIndex,
		currentLabel: currentIndex >= 0 ? spans[currentIndex].label : null,
		nextLabel: next?.label ?? null,
		barsRemaining
	};
}
