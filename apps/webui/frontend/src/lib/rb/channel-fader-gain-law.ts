/**
 * Issue #9773: the channel fader curve, the three shapes of the DJM-900NXS2 / rekordbox channel
 * fader curve selector (mimicked). Maps fader position (0..1) to the channel fader node's gain.
 * Linear is the default and is today's law (gain = position).
 */

/** The curves a channel fader can run; the `channel_fader_curve` pref picks one. */
export type ChannelFaderCurve = 'slow' | 'linear' | 'fast';

export const CHANNEL_FADER_CURVES: readonly ChannelFaderCurve[] = ['slow', 'linear', 'fast'];

let _curve: ChannelFaderCurve = 'linear';
const _curveListeners = new Set<() => void>();

/** Slow rise: the level stays low and comes in near the top (x squared). */
export function slowChannelFaderGainFor(x: number): number {
	return x * x;
}

/** Linear: gain follows the fader straight (the pre-#9773 law). */
export function linearChannelFaderGainFor(x: number): number {
	return x;
}

/** Fast rise: the level comes in early and levels off near the top (1 - (1 - x) squared). */
export function fastChannelFaderGainFor(x: number): number {
	return x * (2 - x);
}

/** The pure table entry point: the gain for fader position x under one curve. */
export function channelFaderGainFor(curve: ChannelFaderCurve, x: number): number {
	switch (curve) {
		case 'slow':
			return slowChannelFaderGainFor(x);
		case 'linear':
			return linearChannelFaderGainFor(x);
		case 'fast':
			return fastChannelFaderGainFor(x);
		default: {
			const _exhaustive: never = curve;
			throw new Error(`Unhandled channel fader curve: ${String(_exhaustive)}`);
		}
	}
}

export function isChannelFaderCurve(value: unknown): value is ChannelFaderCurve {
	return value === 'slow' || value === 'linear' || value === 'fast';
}

/** The gain the engine writes: the selected curve applied to fader position x. */
export function liveChannelFaderGainFor(x: number): number {
	return channelFaderGainFor(_curve, x);
}

/** Select the curve; listeners (the engine re-applying every channel) run on a change. */
export function setChannelFaderCurveLaw(curve: ChannelFaderCurve): void {
	if (curve === _curve) return;
	_curve = curve;
	for (const listener of _curveListeners) listener();
}

export function onChannelFaderCurveLawChange(listener: () => void): () => void {
	_curveListeners.add(listener);
	return () => {
		_curveListeners.delete(listener);
	};
}
