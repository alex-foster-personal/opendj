/**
 * The engine's equal-power crossfader law (issue #12486): the gain `_applyCrossfader` writes to
 * each deck's crossfader node. THRU is unity; A and B are cosine halves, -3.01 dB each at centre.
 */
import type { CrossfaderAssign } from '$lib/rb/mixer-types';

/** Equal-power crossfade gain for one bus assignment at position x (0..1). */
export function crossfaderGainFor(assign: CrossfaderAssign, x: number): number {
	if (assign === 'THRU') return 1;
	if (assign === 'A') return Math.cos((x * Math.PI) / 2);
	return Math.cos(((1 - x) * Math.PI) / 2);
}

/** Issue #9771: the curves the crossfader can run; the `crossfade_curve` pref picks one. */
export type CrossfaderCurveLaw = 'magic' | 'linear' | 'sharp_cut';
let _curve: CrossfaderCurveLaw = 'magic';
const _curveListeners = new Set<() => void>();

/** Linear (constant-voltage) fade: each side falls straight from 1 to 0, 0.5 (-6 dB) at centre. */
export function linearCrossfaderGainFor(assign: CrossfaderAssign, x: number): number {
	if (assign === 'THRU') return 1;
	return assign === 'A' ? 1 - x : x;
}

/** Issue #9772: where the sharp cut (scratch) curve starts to cut, as a share of a side's travel. */
export const SHARP_CUT_START = 0.97;

/** Sharp cut: a side stays at 1 to 97 percent of its travel, then ramps straight to 0 by 100 percent. */
export function sharpCutCrossfaderGainFor(assign: CrossfaderAssign, x: number): number {
	if (assign === 'THRU') return 1;
	const travel = assign === 'A' ? x : 1 - x;
	return travel <= SHARP_CUT_START ? 1 : Math.max(0, (1 - travel) / (1 - SHARP_CUT_START));
}

/** The gain the engine writes: the selected curve's law (magic is `crossfaderGainFor`). */
export function liveCrossfaderGainFor(assign: CrossfaderAssign, x: number): number {
	if (_curve === 'linear') return linearCrossfaderGainFor(assign, x);
	if (_curve === 'sharp_cut') return sharpCutCrossfaderGainFor(assign, x);
	return crossfaderGainFor(assign, x);
}

/** Select the curve; listeners (the engine re-applying the crossfader) run on a change. */
export function setCrossfaderCurveLaw(curve: CrossfaderCurveLaw): void {
	if (curve === _curve) return;
	_curve = curve;
	for (const listener of _curveListeners) listener();
}

export function onCrossfaderCurveLawChange(listener: () => void): () => void {
	_curveListeners.add(listener);
	return () => {
		_curveListeners.delete(listener);
	};
}
