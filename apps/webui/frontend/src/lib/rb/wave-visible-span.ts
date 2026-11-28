/**
 * Viewport band on the overview strip: a lighter band travelling along each
 * deck's full-length strip that shows which part of the track the zoomed
 * wavestack row has on screen (zoom and scroll, not only the playhead).
 *
 * WaveRow publishes the span it painted on every paint; the strip moves one
 * absolutely positioned element on its own animation frame. The store is a
 * plain Map on purpose, not Svelte state: a playing row paints every frame, and
 * a reactive write there would repaint the whole strip canvas every frame. The
 * band is a separate layer above the canvas, blended with `screen`, so it stays
 * visible over section blocks and band colours while the waveform reads through.
 */
import type { DeckId } from './deck-id';

export interface WaveVisibleSpan {
	readonly startMs: number;
	readonly endMs: number;
}

const _spans = new Map<DeckId, WaveVisibleSpan>();

/** Record the track span (ms) a deck's zoomed row shows. Throws on a non-finite or empty span. */
export function publishWaveVisibleSpan(deck: DeckId, startMs: number, endMs: number): void {
	if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs <= startMs) {
		throw new RangeError(
			`wave visible span must be finite with end > start, got ${startMs}..${endMs}`
		);
	}
	const prev = _spans.get(deck);
	if (prev !== undefined && prev.startMs === startMs && prev.endMs === endMs) return;
	_spans.set(deck, { startMs, endMs });
}

export function clearWaveVisibleSpan(deck: DeckId): void {
	_spans.delete(deck);
}

export function readWaveVisibleSpan(deck: DeckId): WaveVisibleSpan | null {
	return _spans.get(deck) ?? null;
}

/** The band's left and width as percentages of the strip, clamped to the
 * track; null when there is nothing to show (no span, no track length, the
 * span is off the track, or it covers the whole track). */
export function viewportBandPct(
	span: WaveVisibleSpan | null,
	durationMs: number | null
): { leftPct: number; widthPct: number } | null {
	if (span === null || durationMs === null || !(durationMs > 0)) return null;
	const start = Math.max(0, span.startMs);
	const end = Math.min(durationMs, span.endMs);
	if (end <= start) return null;
	if (start === 0 && end === durationMs) return null;
	return { leftPct: (start / durationMs) * 100, widthPct: ((end - start) / durationMs) * 100 };
}

/** The band's look: a lighten layer with hairline edges, never catching the pointer. */
export const VIEWPORT_BAND_STYLE: Readonly<Record<string, string>> = Object.freeze({
	position: 'absolute',
	top: '0',
	bottom: '0',
	background: 'rgba(255, 255, 255, 0.16)',
	'mix-blend-mode': 'screen',
	'box-shadow': 'inset 1px 0 rgba(255, 255, 255, 0.45), inset -1px 0 rgba(255, 255, 255, 0.45)',
	'pointer-events': 'none'
});

/** Apply the look once to a band element. */
export function styleViewportBand(el: HTMLElement): void {
	for (const [k, v] of Object.entries(VIEWPORT_BAND_STYLE)) el.style.setProperty(k, v);
}

/** Move the band to `span` on a track of `durationMs`; hidden when there is nothing to show. */
export function placeViewportBand(
	el: HTMLElement,
	span: WaveVisibleSpan | null,
	durationMs: number | null
): void {
	const pct = viewportBandPct(span, durationMs);
	if (pct === null) {
		if (el.style.display !== 'none') el.style.display = 'none';
		return;
	}
	const left = `${pct.leftPct}%`;
	const width = `${pct.widthPct}%`;
	if (el.style.display !== '') el.style.display = '';
	if (el.style.left !== left) el.style.left = left;
	if (el.style.width !== width) el.style.width = width;
}
