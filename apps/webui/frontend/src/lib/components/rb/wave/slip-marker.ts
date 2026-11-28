/**
 * DECKUX-16910: the hidden SLIP playhead (rekordbox / CDJ SLIP display, mimicked).
 * While slip is active the track keeps running underneath the audible head; this
 * module turns that hidden position into a marker x for the strip (whole track)
 * and the main wavestack row (scrolling window), plus the jog offset text.
 * Pure, and free of render.ts imports (colour passed in), like wave-playhead-render.ts.
 */
import { paintPlayheadColumn, playheadCenterX } from './wave-playhead-render';

/** The slip marker is the playhead at this fraction of its usual alphas. */
export const SLIP_MARKER_ALPHA = 0.45;

export interface SlipState {
	slip_active: boolean;
	slip_position_ms: number | null;
	duration_ms: number | null;
}

/** Hidden head clamped to [0, duration]; null when slip is not active or has no position. */
export function slipHiddenMs(s: SlipState): number | null {
	if (!s.slip_active || s.slip_position_ms === null || !Number.isFinite(s.slip_position_ms)) {
		return null;
	}
	const end = s.duration_ms !== null && s.duration_ms > 0 ? s.duration_ms : Infinity;
	return Math.min(end, Math.max(0, s.slip_position_ms));
}

/** Strip x (px) on a whole-track strip `widthPx` wide; a hidden head at the track end
 * lands on the last column, never off-canvas. Null when inactive or the track has no duration. */
export function slipStripX(s: SlipState, widthPx: number): number | null {
	const hidden = slipHiddenMs(s);
	if (hidden === null || s.duration_ms === null || !(s.duration_ms > 0)) return null;
	return playheadCenterX(widthPx, hidden / s.duration_ms);
}

/** Main-row x (px) in a window starting at `tLeft` s with `pxPerS`; null when inactive
 * or the hidden head is outside the window (2px slack). Clamped to [0, w - 1]. */
export function slipWindowX(s: SlipState, tLeft: number, pxPerS: number, w: number): number | null {
	const hidden = slipHiddenMs(s);
	if (hidden === null) return null;
	const x = (hidden / 1000 - tLeft) * pxPerS;
	if (!Number.isFinite(x) || x < -2 || x > w + 2) return null;
	return Math.min(Math.max(w - 1, 0), Math.max(0, Math.round(x)));
}

/** Signed distance hidden minus audible, ms; null when inactive. */
export function slipOffsetMs(s: SlipState, audibleMs: number): number | null {
	const hidden = slipHiddenMs(s);
	return hidden === null ? null : hidden - audibleMs;
}

/** Jog readout text, e.g. `SLIP -1.2 s` (one decimal, always signed); null when inactive. */
export function slipOffsetText(offsetMs: number | null): string | null {
	if (offsetMs === null || !Number.isFinite(offsetMs)) return null;
	const tenths = Math.round(Math.abs(offsetMs) / 100);
	const sign = offsetMs < 0 && tenths > 0 ? '-' : '+';
	return `SLIP ${sign}${(tenths / 10).toFixed(1)} s`;
}

/** The playhead's glow + core column at SLIP_MARKER_ALPHA of the usual alphas. */
export function drawSlipMarker(
	ctx: CanvasRenderingContext2D,
	x: number,
	h: number,
	color: string
): void {
	paintPlayheadColumn(ctx, color, x, h, 0.45 * SLIP_MARKER_ALPHA, SLIP_MARKER_ALPHA);
}
