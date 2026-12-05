/**
 * Sticky section title and next-drop countdown (#15369, parent #11437) for
 * the prefs `sections_sticky_title` and `sections_next_countdown`.
 *
 * The section under the playhead is pinned as a chip (top-left in M1/M2, above
 * the base strip in M4, none in M3) and the next drop within 16 grid bars
 * reads "DROP in N bars" beside the playhead. Positions, fonts and colors
 * follow private-path-redacted (`sticky`,
 * `countdown`). Bars are counted on the beat grid (section-countdown.ts).
 * Re-exported by sections.ts, so it loads with the lazy section painter.
 */
import type { AnlzBeat } from '$lib/rb/anlz-types';
import type { SectionsMainStyle } from '$lib/rb/section-overlay-prefs';
import type { SectionFamily, SectionPalette } from './section-palette';
import type { SectionSpan } from './section-span';
import { sectionSpanAtTime } from './section-span';
import { beatsBetween } from './section-countdown';

/** A drop further away than this many bars shows no countdown (contract). */
export const COUNTDOWN_MAX_BARS = 16;

const _STICKY_FONT = '600 11px IBM Plex Sans, sans-serif';
const _STICKY_BACKING = 'rgba(11,13,17,.75)';
const _STICKY_INK = '#0b0d11';
const _STICKY_TOP_Y = 4;
const _STICKY_BASE_INSET_PX = 25;
const _COUNTDOWN_BOX = 'rgba(11,13,17,.85)';
const _COUNTDOWN_LABEL_FONT = '700 13px Archivo, sans-serif';
const _COUNTDOWN_BARS_FONT = '500 12px IBM Plex Mono, monospace';
const _COUNTDOWN_INSET_PX = 30;

export interface DropCountdown {
	/** Uppercased first word of the drop span's label, e.g. "DROP". */
	label: string;
	bars: number;
	/** e.g. "DROP in 8 bars" or "DROP in 1 bar". */
	text: string;
	family: SectionFamily;
}

/** Label of the span under the playhead; null in a gap, before the first span or with no spans. */
export function stickySectionLabel(
	spans: readonly SectionSpan[],
	playheadMs: number
): string | null {
	return sectionSpanAtTime(spans, playheadMs / 1000)?.label ?? null;
}

function _firstWord(label: string): string {
	return label.trim().split(/[\s_]+/)[0] ?? '';
}

function _barsText(bars: number): string {
	return bars === 1 ? 'in 1 bar' : `in ${bars} bars`;
}

/** The next span starting after the playhead whose first label word is "drop",
 * counted in grid bars (rounded up). null with no drop ahead, an empty grid,
 * beatsPerBar <= 0 or a drop more than COUNTDOWN_MAX_BARS away. */
export function nextDropCountdown(
	spans: readonly SectionSpan[],
	playheadMs: number,
	beatsMs: readonly number[],
	beatsPerBar = 4
): DropCountdown | null {
	if (beatsMs.length === 0 || !(beatsPerBar > 0) || !Number.isFinite(playheadMs)) return null;
	const playheadS = playheadMs / 1000;
	for (const span of spans) {
		if (span.start_s <= playheadS) continue;
		const word = _firstWord(span.label);
		if (word.toLowerCase() !== 'drop') continue;
		const bars = Math.ceil(beatsBetween(beatsMs, playheadMs, span.start_s * 1000) / beatsPerBar);
		if (bars > COUNTDOWN_MAX_BARS) return null;
		const label = word.toUpperCase();
		return { label, bars, text: `${label} ${_barsText(bars)}`, family: span.family };
	}
	return null;
}

const _beatTimesMemo = new WeakMap<
	readonly AnlzBeat[],
	{ length: number; ms: readonly number[] }
>();

/** Grid beat times in ms, memoized per beats array (identity plus length, as
 * render.ts beatPeriodS) so the per-frame paint allocates nothing. */
export function beatTimesMs(beats: readonly AnlzBeat[]): readonly number[] {
	const memo = _beatTimesMemo.get(beats);
	if (memo !== undefined && memo.length === beats.length) return memo.ms;
	const ms = beats.map((b) => b.t * 1000);
	_beatTimesMemo.set(beats, { length: beats.length, ms });
	return ms;
}

/** Pin the playhead's section as a chip: y 4 in M1/M2, h-25 in M4, nothing in M3. */
export function drawStickySectionTitle(
	ctx: CanvasRenderingContext2D,
	spans: readonly SectionSpan[],
	playheadMs: number,
	palette: SectionPalette,
	mainStyle: SectionsMainStyle,
	h: number
): void {
	if (mainStyle === 'm3_lines') return;
	const span = sectionSpanAtTime(spans, playheadMs / 1000);
	if (span === null) return;
	const y = mainStyle === 'm4_base' ? h - _STICKY_BASE_INSET_PX : _STICKY_TOP_Y;
	const text = span.label.toUpperCase();
	ctx.globalAlpha = 1;
	ctx.textBaseline = 'alphabetic';
	ctx.font = _STICKY_FONT;
	const w = ctx.measureText(text).width + 12;
	ctx.fillStyle = _STICKY_BACKING;
	ctx.fillRect(0, y - 1, w + 4, 19);
	ctx.fillStyle = palette[span.family];
	ctx.fillRect(2, y, w, 17);
	ctx.fillStyle = _STICKY_INK;
	ctx.fillText(text, 2 + 6, y + 12.5);
}

/** "DROP in N bars" in a dark box just right of the playhead, near the bottom. */
export function drawNextDropCountdown(
	ctx: CanvasRenderingContext2D,
	countdown: DropCountdown | null,
	playheadX: number,
	h: number,
	palette: SectionPalette
): void {
	if (countdown === null) return;
	const y = h - _COUNTDOWN_INSET_PX;
	ctx.globalAlpha = 1;
	ctx.textBaseline = 'alphabetic';
	ctx.fillStyle = _COUNTDOWN_BOX;
	ctx.fillRect(playheadX + 8, y, 150, 24);
	ctx.font = _COUNTDOWN_LABEL_FONT;
	ctx.fillStyle = palette[countdown.family];
	ctx.fillText(countdown.label, playheadX + 14, y + 17);
	ctx.font = _COUNTDOWN_BARS_FONT;
	ctx.fillStyle = palette.text;
	ctx.fillText(_barsText(countdown.bars), playheadX + 72, y + 17);
}
