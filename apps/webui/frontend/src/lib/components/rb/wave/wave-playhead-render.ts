/**
 * Center playhead + BeatSyncMax deferred-seek overlays for wavestack rows.
 * Split from render.ts to keep file-size ratchet under the frontend ceiling.
 */
import type { AnlzBeat } from '$lib/rb/anlz-types';
import { MASTER_PHRASE_BEATS } from '$lib/rb/master-clock';

export interface MasterDownbeatOverlay {
	masterBeats: readonly AnlzBeat[];
	masterPositionSec: number;
	followerPositionSec: number;
	masterPitch: number;
	followerPitch: number;
	/** DECKUX-16564: master beat index of a phrase start (master-clock.ts); null or absent
	 * paints no phrase lines. */
	phraseAnchorIndex?: number | null;
}

/** DECKUX-16564: which line sets of the master click track paint (both on by default). */
export interface ClickTrackShow {
	beats: boolean;
	phrases: boolean;
}

export const CLICK_TRACK_SHOW_ALL: ClickTrackShow = Object.freeze({ beats: true, phrases: true });

/** The B2B LINK lane's phrase red (--rb-link-bar-line = --rb-red #d0342c), at the LINK rows' 0.7. */
export const CLICK_TRACK_PHRASE_STROKE = 'rgba(208, 52, 44, 0.7)';
const _CLICK_TRACK_DOWNBEAT_STROKE = 'rgba(255, 255, 255, 0.16)';
const _CLICK_TRACK_BEAT_STROKE = 'rgba(255, 255, 255, 0.07)';

/** Canvas column of the playhead core. A fraction of 1 (the reference's exact
 * end in whole-track mode) lands on the first column past the canvas, which
 * is clipped, so the core clamps to the last drawable column. */
export function playheadCenterX(w: number, playheadFrac: number): number {
	return Math.min(Math.max(w - 1, 0), Math.max(0, Math.round(w * playheadFrac)));
}

/** The playhead: centered, or wherever the elastic zoom puts it (playheadFrac). Always drawn (busy waveforms + empty decks).
 * Beat Sync followers pass bar1 / synced / drift; others keep `now` (red).
 * Colours are supplied by the caller (render.ts owns PLAYHEAD_COLORS) rather
 * than imported, so this module never imports back from render.ts. */
export function drawPlayheadWithColors(
	ctx: CanvasRenderingContext2D,
	w: number,
	h: number,
	colors: Record<string, string>,
	tone: string = 'now',
	timeMs: number = 0,
	playheadFrac: number = 0.5
): void {
	const centerX = playheadCenterX(w, playheadFrac);
	if (tone === 'masterSynced') {
		_drawPlayheadGlow(ctx, colors.master, centerX - 1, h);
		_drawPlayheadGlow(ctx, colors.synced, centerX, h);
		_drawPlayheadCore(ctx, colors.master, centerX - 1, h);
		_drawPlayheadCore(ctx, colors.synced, centerX, h);
		return;
	}
	const color = colors[tone];
	let glow = 0.45;
	let core = 1;
	if (tone === 'drift') {
		const pulse = 0.55 + 0.45 * (0.5 + 0.5 * Math.sin(timeMs / 160));
		glow = 0.45 * pulse;
		core = pulse;
	}
	paintPlayheadColumn(ctx, color, centerX, h, glow, core);
}

/** The playhead column: a 3px glow around a 1px core at `x`, then globalAlpha back to 1.
 * Shared with the dimmed SLIP marker (slip-marker.ts). */
export function paintPlayheadColumn(
	ctx: CanvasRenderingContext2D,
	color: string,
	x: number,
	h: number,
	glowAlpha: number,
	coreAlpha: number
): void {
	ctx.fillStyle = color;
	ctx.globalAlpha = glowAlpha;
	ctx.fillRect(x - 1, 0, 3, h);
	ctx.globalAlpha = coreAlpha;
	ctx.fillRect(x, 0, 1, h);
	ctx.globalAlpha = 1;
}

export function drawGhostSeekPlayhead(
	ctx: CanvasRenderingContext2D,
	targetMs: number,
	tLeft: number,
	pxPerS: number,
	w: number,
	h: number
): void {
	const x = (targetMs / 1000 - tLeft) * pxPerS;
	if (x < -2 || x > w + 2) return;
	ctx.save();
	ctx.strokeStyle = 'rgba(255, 255, 255, 0.85)';
	ctx.lineWidth = 2;
	ctx.setLineDash([3, 3]);
	ctx.beginPath();
	ctx.moveTo(x, 0);
	ctx.lineTo(x, h);
	ctx.stroke();
	ctx.restore();
}

function _masterBeatX(
	beatT: number,
	overlay: MasterDownbeatOverlay,
	tLeft: number,
	pxPerS: number,
	w: number
): number | null {
	const { masterPositionSec, followerPositionSec, masterPitch, followerPitch } = overlay;
	if (masterPitch <= 0 || followerPitch <= 0) return null;
	const ratio = followerPitch / masterPitch;
	const followerT = followerPositionSec + (beatT - masterPositionSec) * ratio;
	const x = (followerT - tLeft) * pxPerS;
	if (x < -2 || x > w + 2) return null;
	return x;
}

/** First index in `beats` (sorted by t) whose t is at or after `t`; `beats.length` when none is. */
function _firstBeatAtOrAfter(beats: readonly AnlzBeat[], t: number): number {
	let lo = 0;
	let hi = beats.length;
	while (lo < hi) {
		const mid = (lo + hi) >>> 1;
		if (beats[mid].t < t) lo = mid + 1;
		else hi = mid;
	}
	return lo;
}

/**
 * PERF-PAINT-10214: the slice [start, end) of `masterBeats` whose projection can land
 * inside the row (the [-2, w + 2] px band `_masterBeatX` keeps), plus one beat either
 * side, so per-frame work follows the visible beats instead of the track length.
 * `_masterBeatX` still decides each beat, so the strokes are unchanged. A mapping
 * that cannot be inverted (no positive pitch or scale) keeps the whole list.
 */
/** Reused by every frame (DECKUX-16564 render cost): the range is read straight after the call. */
const _RANGE: [number, number] = [0, 0];

function _beatRangeInView(
	overlay: MasterDownbeatOverlay,
	tLeft: number,
	pxPerS: number,
	w: number
): readonly [number, number] {
	const beats = overlay.masterBeats;
	const { masterPositionSec, followerPositionSec, masterPitch, followerPitch } = overlay;
	_RANGE[0] = 0;
	_RANGE[1] = beats.length;
	if (!(pxPerS > 0) || !(masterPitch > 0) || !(followerPitch > 0)) return _RANGE;
	const ratio = followerPitch / masterPitch;
	const lo = masterPositionSec + (tLeft - 2 / pxPerS - followerPositionSec) / ratio;
	const hi = masterPositionSec + (tLeft + (w + 2) / pxPerS - followerPositionSec) / ratio;
	if (!Number.isFinite(lo) || !Number.isFinite(hi)) return _RANGE;
	const start = Math.max(0, _firstBeatAtOrAfter(beats, lo) - 1);
	const end = Math.min(beats.length, _firstBeatAtOrAfter(beats, hi) + 1);
	_RANGE[0] = start;
	_RANGE[1] = Math.max(start, end);
	return _RANGE;
}

export function drawMasterDownbeatOverlay(
	ctx: CanvasRenderingContext2D,
	overlay: MasterDownbeatOverlay,
	tLeft: number,
	pxPerS: number,
	w: number,
	h: number
): void {
	ctx.save();
	ctx.strokeStyle = 'rgba(255, 255, 255, 0.1)';
	ctx.lineWidth = 1;
	const range = _beatRangeInView(overlay, tLeft, pxPerS, w);
	const start = range[0];
	const end = range[1];
	for (let index = start; index < end; index++) {
		const beat = overlay.masterBeats[index];
		if (beat.n !== 1) continue;
		const x = _masterBeatX(beat.t, overlay, tLeft, pxPerS, w);
		if (x === null) continue;
		ctx.beginPath();
		ctx.moveTo(x, 0);
		ctx.lineTo(x, h);
		ctx.stroke();
	}
	ctx.restore();
}

/** DECKUX-16564: the master click track, painted behind the waveform on EVERY row (the
 * master's own included): dim white lines on the master's beats (downbeats a little stronger)
 * and red lines on its phrase starts, all projected through this row's position and pitch so
 * every row shows the same grid. `includeDownbeats` is false when the Beat Sync Max overlay is
 * about to paint those lines itself. One pass over the beats in view; no allocation. */
export function drawMasterGridGhost(
	ctx: CanvasRenderingContext2D,
	overlay: MasterDownbeatOverlay,
	tLeft: number,
	pxPerS: number,
	w: number,
	h: number,
	includeDownbeats: boolean,
	show: ClickTrackShow = CLICK_TRACK_SHOW_ALL
): void {
	const anchor = show.phrases ? (overlay.phraseAnchorIndex ?? null) : null;
	if (!show.beats && anchor === null) return;
	const { masterPositionSec, followerPositionSec, masterPitch, followerPitch } = overlay;
	if (!(masterPitch > 0) || !(followerPitch > 0)) return;
	// The projection is inlined (not `_masterBeatX`): a `number | null` return boxes each x.
	const ratio = followerPitch / masterPitch;
	ctx.save();
	ctx.lineWidth = 1;
	const range = _beatRangeInView(overlay, tLeft, pxPerS, w);
	const start = range[0];
	const end = range[1];
	for (let index = start; index < end; index++) {
		const phrase =
			anchor !== null &&
			(((index - anchor) % MASTER_PHRASE_BEATS) + MASTER_PHRASE_BEATS) % MASTER_PHRASE_BEATS === 0;
		if (!phrase && !show.beats) continue;
		const beat = overlay.masterBeats[index];
		const downbeat = beat.n === 1;
		if (!phrase && downbeat && !includeDownbeats) continue;
		const x = (followerPositionSec + (beat.t - masterPositionSec) * ratio - tLeft) * pxPerS;
		if (x < -2 || x > w + 2) continue;
		ctx.lineWidth = phrase ? 2 : 1;
		ctx.strokeStyle = phrase
			? CLICK_TRACK_PHRASE_STROKE
			: downbeat
				? _CLICK_TRACK_DOWNBEAT_STROKE
				: _CLICK_TRACK_BEAT_STROKE;
		ctx.beginPath();
		ctx.moveTo(x, 0);
		ctx.lineTo(x, h);
		ctx.stroke();
	}
	ctx.restore();
}

function _drawPlayheadGlow(
	ctx: CanvasRenderingContext2D,
	color: string,
	coreX: number,
	h: number
): void {
	ctx.fillStyle = color;
	ctx.globalAlpha = 0.45;
	ctx.fillRect(coreX - 1, 0, 3, h);
	ctx.globalAlpha = 1;
}

function _drawPlayheadCore(
	ctx: CanvasRenderingContext2D,
	color: string,
	coreX: number,
	h: number
): void {
	ctx.fillStyle = color;
	ctx.globalAlpha = 1;
	ctx.fillRect(coreX, 0, 1, h);
	ctx.globalAlpha = 1;
}
