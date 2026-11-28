/**
 * Where a pointer is on the jog wheel, and how far its angle moved.
 *
 * Pure, and kept out of JogDial.svelte, because #10097 scratches only while the
 * hand is on the jog face (never on the edge ring) and needs the hand's angle
 * unwrapped across the 0/2pi seam: a drag through 12 o'clock must read as a
 * small move, not a full reverse spin. Issue #15783 proves both headlessly.
 *
 * Screen coordinates: y grows downwards, so a clockwise drag on screen is an
 * increasing angle.
 */

export type JogZone = 'face' | 'edge';

export const TAU = 2 * Math.PI;

//-----------------------------------------------------------------------------
// helpers

function _assertFinite(name: string, value: number): void {
	if (!Number.isFinite(value)) throw new RangeError(`${name} must be finite, got ${value}`);
}

//-----------------------------------------------------------------------------
// public

/**
 * 'face' when the point is within `faceRadius` of the centre, 'edge' when it is
 * past the face but within `outerRadius`, else null. Both boundaries are
 * inclusive, and the centre itself is on the face.
 */
export function jogZone(
	x: number,
	y: number,
	cx: number,
	cy: number,
	faceRadius: number,
	outerRadius: number
): JogZone | null {
	for (const [name, value] of Object.entries({ x, y, cx, cy, faceRadius, outerRadius })) {
		_assertFinite(name, value);
	}
	if (faceRadius < 0) throw new RangeError(`faceRadius must be >= 0, got ${faceRadius}`);
	if (outerRadius < faceRadius) {
		throw new RangeError(`outerRadius (${outerRadius}) must be >= faceRadius (${faceRadius})`);
	}
	const distance = Math.hypot(x - cx, y - cy);
	if (distance <= faceRadius) return 'face';
	if (distance <= outerRadius) return 'edge';
	return null;
}

/**
 * Angle of (x, y) around (cx, cy) in [0, 2pi). Exactly 0 at the centre, where
 * atan2 has no meaningful answer (atan2(0, -0) is pi).
 */
export function pointerAngle(x: number, y: number, cx: number, cy: number): number {
	for (const [name, value] of Object.entries({ x, y, cx, cy })) _assertFinite(name, value);
	const dx = x - cx;
	const dy = y - cy;
	if (dx === 0 && dy === 0) return 0;
	const angle = Math.atan2(dy, dx);
	return angle < 0 ? angle + TAU : angle;
}

/** Shortest signed angle from `prev` to `next`, in (-pi, pi]. */
export function unwrapAngleDelta(prev: number, next: number): number {
	_assertFinite('prev', prev);
	_assertFinite('next', next);
	const raw = next - prev;
	const delta = raw - TAU * Math.ceil((raw - Math.PI) / TAU);
	return delta === 0 ? 0 : delta;
}
