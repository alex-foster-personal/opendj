/**
 * OJ-16183: the juice sloshes like a liquid when OJ's glass moves (the sidebar or popover slides
 * out, the floating icon is dragged or dropped). One damped spring, sampled on a stepped clock so
 * Glass R (Pulp Pixel) keeps its pixel-art motion. No timers. The CSS keyframes in
 * OjGlassGraphic.svelte are this table written out; oj-glass-r.test.mjs fails if they drift.
 *
 * Who moved travels as a document event, not a store, so every glass stays presentational: the
 * sidebar mount kicks, and each glass drawn for that target (the panel or popover header, or the
 * floating icon) decides from its own state and motion policy whether its juice may move.
 */
import { ojMotionAnimates } from './oj-glass-motion';
import type { OjMotion } from './oj-motion-policy';
import type { OjGlassState } from './oj-glass-gestures';

/** Length of one slosh; equals the gesture beat so a mood slosh and a physical slosh match. */
export const OJ_SLOSH_MS = 1_200;
/** Stepped clock: 24 frames of 50 ms (20 fps), the pixel glass's frame rate. */
export const OJ_SLOSH_FRAMES = 24;
/** Damped spring: a tip, an overshoot and three smaller swings, then rest. */
export const OJ_SLOSH_PERIOD_S = 0.4;
export const OJ_SLOSH_DAMPING = 0.14;
/** Peak tilt of the surface: pixel columns rise by `--k` times this many art pixels... */
export const OJ_SLOSH_COL_PEAK = 4;
/** ...and the smooth glasses rotate their juice by up to this many degrees. */
export const OJ_SLOSH_TILT_PEAK_DEG = 12;

/** Which way the glass travels: -1 left, 1 right. The surface tips the other way. */
export type OjSloshDir = -1 | 1;

/** The panel or popover sliding or dragged, or the floating icon dragged or dropped. */
export type OjSloshTarget = 'panel' | 'icon';

export const OJ_SLOSH_EVENT = 'oj:slosh';

/** `amp` (OJ_SLOSH_MIN_AMP..1) is how hard the glass moved: a fast slide sloshes fully. */
export type OjSloshDetail = { target: OjSloshTarget; dir: OjSloshDir; amp: number };

//----- OJ-16466: the surface is a few control points, sloshed as hard as the glass moved

/** Control points across the pixel glass's surface, edge to edge. */
export const OJ_SURFACE_POINTS = 4;
/** Peak rise of the outer points in the tilt mode (art px) at full slide speed. */
export const OJ_SLOSH_TILT_PEAK_PX = 16;
/** The second mode: the edges rise while the middle dips, faster and damped harder. */
export const OJ_SLOSH_WAVE_PEAK_PX = 6;
export const OJ_SLOSH_WAVE_PERIOD_S = 0.27;
export const OJ_SLOSH_WAVE_DAMPING = 0.2;
/** Slide speed (px per ms) that earns a full slosh; slower moves slosh less, never below MIN. */
export const OJ_SLOSH_FULL_SPEED = 2;
export const OJ_SLOSH_MIN_AMP = 0.35;
/** The panel slides its own width (about 400 px) in 180 ms: a full slosh. */
export const OJ_SLIDE_SPEED = OJ_SLOSH_FULL_SPEED;
/** A mood or idle-gesture slosh has no travel behind it, so it is a gentler one. */
export const OJ_GESTURE_SLOSH_AMP = 0.6;
/** Pixel juice snaps to this many art px so the surface keeps the pixel-art look. */
const SURFACE_SNAP_PX = 4;

/** How hard a move at `speed` px/ms sloshes, in [OJ_SLOSH_MIN_AMP, 1]. */
export function ojSloshAmp(speed: number): number {
	if (Number.isNaN(speed) || speed < 0) throw new RangeError(`ojSloshAmp: bad speed ${speed}`);
	return Math.min(1, Math.max(OJ_SLOSH_MIN_AMP, speed / OJ_SLOSH_FULL_SPEED));
}

/** The glass for `target` moved in direction `dx` (sign only; 0 is ignored) at `speed` px/ms. */
export function kickOjSlosh(
	target: OjSloshTarget,
	dx: number,
	speed: number,
	doc: Document = document
): void {
	if (dx === 0 || Number.isNaN(dx)) return;
	const detail: OjSloshDetail = { target, dir: dx < 0 ? -1 : 1, amp: ojSloshAmp(speed) };
	doc.dispatchEvent(new CustomEvent(OJ_SLOSH_EVENT, { detail }));
}

function dampedSpring(t: number, period: number, damping: number): number {
	const wd = (2 * Math.PI) / period;
	const w0 = wd / Math.sqrt(1 - damping ** 2);
	return Math.exp(-damping * w0 * t) * Math.sin(wd * t);
}

/** Spring displacement at time t (seconds) after a kick, in [-1, 1]; starts level, ends at rest. */
export function ojSloshSpring(t: number): number {
	return dampedSpring(t, OJ_SLOSH_PERIOD_S, OJ_SLOSH_DAMPING);
}

/** One spring sampled on the stepped clock, normalized so its first swing peaks at 1. */
function steppedSpring(period: number, damping: number): number[] {
	const dt = OJ_SLOSH_MS / 1_000 / OJ_SLOSH_FRAMES;
	const raw = Array.from({ length: OJ_SLOSH_FRAMES + 1 }, (_, i) =>
		dampedSpring(i * dt, period, damping)
	);
	const peak = Math.max(...raw.map(Math.abs));
	return raw.map((v, i) => (i === OJ_SLOSH_FRAMES ? 0 : v / peak));
}

/**
 * The surface for every stepped frame: OJ_SURFACE_POINTS offsets (art px, down positive) per
 * frame, the tilt mode against the travel plus the wave mode, scaled by `amp`. Precomputed per
 * kick (25 frames of 4 numbers), so a slosh costs no physics while it plays. Starts and ends level.
 */
export function ojSurfaceFrames(dir: OjSloshDir, amp: number): number[][] {
	const tilt = steppedSpring(OJ_SLOSH_PERIOD_S, OJ_SLOSH_DAMPING);
	const wave = steppedSpring(OJ_SLOSH_WAVE_PERIOD_S, OJ_SLOSH_WAVE_DAMPING);
	const n = OJ_SURFACE_POINTS;
	// Tilt: -1 at the left edge to 1 at the right; wave: edges up, middle down.
	const tiltShape = Array.from({ length: n }, (_, i) => (2 * i) / (n - 1) - 1);
	const waveShape = tiltShape.map((s) => (Math.abs(s) > 0.5 ? -1 : 1));
	return tilt.map((t, f) =>
		tiltShape.map((s, i) => {
			const y =
				amp *
				(s * dir * t * OJ_SLOSH_TILT_PEAK_PX + waveShape[i] * wave[f] * OJ_SLOSH_WAVE_PEAK_PX);
			return Math.round(y * 10) / 10 + 0;
		})
	);
}

/**
 * The pixel juice as one stepped path: each 8 px column stands at the surface interpolated
 * between the control points, snapped to the art grid. `offsets` null is the level surface.
 */
export function ojPixelSurfacePath(
	offsets: readonly number[] | null,
	surfaceY: number,
	x0: number,
	x1: number,
	bottom: number
): string {
	const pts = offsets ?? new Array<number>(OJ_SURFACE_POINTS).fill(0);
	const span = (x1 - x0) / (pts.length - 1);
	const at = (x: number): number => {
		const u = Math.min(pts.length - 1 - 1e-9, Math.max(0, (x - x0) / span));
		const i = Math.floor(u);
		return pts[i] + (pts[i + 1] - pts[i]) * (u - i);
	};
	let d = `M${x0} ${bottom}`;
	for (let x = x0; x < x1; x += 8) {
		const y = surfaceY + Math.round(at(x + 4) / SURFACE_SNAP_PX) * SURFACE_SNAP_PX;
		d += ` V${y} H${x + 8}`;
	}
	return `${d} V${bottom} Z`;
}

export type OjSloshFrame = { pct: number; col: number; deg: number };

/**
 * The stepped frames, normalized so the first swing peaks at full tilt. `col` is whole art
 * pixels per column step, `deg` whole degrees (the smooth glasses' CSS tilt keyframes; the
 * pixel glass draws ojSurfaceFrames instead since OJ-16466). The last frame is always level.
 */
export function ojSloshFrames(): OjSloshFrame[] {
	const dt = OJ_SLOSH_MS / 1_000 / OJ_SLOSH_FRAMES;
	const raw = Array.from({ length: OJ_SLOSH_FRAMES + 1 }, (_, i) => ojSloshSpring(i * dt));
	const peak = Math.max(...raw.map(Math.abs));
	return raw.map((v, i) => {
		const last = i === OJ_SLOSH_FRAMES;
		const n = last ? 0 : v / peak;
		return {
			pct: Math.round((i / OJ_SLOSH_FRAMES) * 10_000) / 100,
			col: Math.round(n * OJ_SLOSH_COL_PEAK) + 0,
			deg: Math.round(n * OJ_SLOSH_TILT_PEAK_DEG) + 0
		};
	});
}

/**
 * A physical slosh may start only when motion is on and OJ is not mid reply: never while he
 * thinks or bubbles (a reply is pouring), and never under Reduce Motion or a playing deck on
 * /performance (the policy is still then), where the juice stays level.
 */
export function ojSloshAllowed(state: OjGlassState, bubbles: boolean, policy: OjMotion): boolean {
	if (!ojMotionAnimates(policy) || !policy.idleGestures) return false;
	if (state === 'think' || bubbles) return false;
	return true;
}
