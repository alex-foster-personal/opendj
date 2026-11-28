/**
 * Painter-free section span data shared by the lazy overlay and waveform
 * renderers. Keeping this outside sections.ts preserves that painter's
 * on-demand chunk boundary on the library first paint.
 */
import type { SectionFamily, SectionPalette } from './section-palette';

/** One analyzed section ready to paint. Built once per phrases array. */
export interface SectionSpan {
	start_s: number;
	end_s: number;
	/** Display text, e.g. "Drop", "Verse 2", "Phrase 4". */
	label: string;
	family: SectionFamily;
	/** Own-section ambient intro/outro: painted lighter and hatched. */
	ambient: boolean;
	/** Label width in px at SECTION_LABEL_FONT; -1 until first measured. */
	labelWidthPx: number;
}

/** M2 body recolor context baked into band tiles and EQ layers. */
export interface SectionRecolorCtx {
	spans: readonly SectionSpan[];
	sectionsPalette: SectionPalette;
	pxPerS: number;
}

/** The span covering track second `t_s`, or null in a gap between spans. */
export function sectionSpanAtTime(spans: readonly SectionSpan[], t_s: number): SectionSpan | null {
	const n = spans.length;
	if (n === 0) return null;
	let lo = 0;
	let hi = n;
	while (lo < hi) {
		const mid = (lo + hi) >> 1;
		if (spans[mid].start_s <= t_s) lo = mid + 1;
		else hi = mid;
	}
	const i = lo - 1;
	if (i < 0) return null;
	const span = spans[i];
	return t_s >= span.start_s && t_s < span.end_s ? span : null;
}
