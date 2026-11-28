/**
 * Channel EQ voicing (issue #10127): which corner set the HI / MID / LOW dials work at
 * (`EQ_VOICINGS` in player/constants.ts). A switch ramps each band's `frequency` (and the
 * mid `Q`) with a 10 ms one-pole glide, mirrored by odj-audio's `Smoothed`.
 * Unlike a fixed-length Hz sweep, this eases into the 20 Hz LOW corner without
 * abruptly stopping its motion. It never touches a band's
 * `gain` or a knob: the gain law (-26 / +6 dB) is the same in every set.
 *
 * The Web Audio graph registers its applier here and the Rust engine link its forwarder, so
 * the setting row and the command reach both without the prefs module importing either.
 */
import { EQ_VOICINGS, PARAM_SMOOTH_S, isEqVoicing, type EqVoicing } from '$lib/player/constants';

/** Time constant for a corner switch, matching the existing parameter smoother. */
export const EQ_VOICING_RAMP_SEC = PARAM_SMOOTH_S;

export interface EqVoicingBands {
	low: BiquadFilterNode;
	mid: BiquadFilterNode;
	high: BiquadFilterNode;
}

function _ramp(param: AudioParam, value: number, now: number): void {
	param.cancelScheduledValues(now);
	param.setValueAtTime(param.value, now);
	param.setTargetAtTime(value, now, EQ_VOICING_RAMP_SEC);
}

/** Throws unless `set` names a corner set. */
export function assertEqVoicing(set: unknown, where: string): asserts set is EqVoicing {
	if (!isEqVoicing(set)) {
		throw new TypeError(`${where}: eq_voicing must be 'current' or 'djm', got ${String(set)}`);
	}
}

/** Ramp one channel's band corners to `set` from context time `now`; gains are not touched. */
export function applyEqVoicing(bands: EqVoicingBands, set: EqVoicing, now: number): void {
	assertEqVoicing(set, 'applyEqVoicing');
	const corners = EQ_VOICINGS[set];
	_ramp(bands.low.frequency, corners.lowHz, now);
	_ramp(bands.mid.frequency, corners.midHz, now);
	_ramp(bands.mid.Q, corners.midQ, now);
	_ramp(bands.high.frequency, corners.highHz, now);
}

type EqVoicingListener = (set: EqVoicing) => void;

let _applier: EqVoicingListener | null = null;
let _forwarder: EqVoicingListener | null = null;

/** The Web Audio graph's live applier; null unplugs it (graph teardown). */
export function registerEqVoicingApplier(applier: EqVoicingListener | null): void {
	_applier = applier;
}

/** The Rust engine link's forwarder; null unplugs it (connection released). */
export function registerEqVoicingForwarder(forwarder: EqVoicingListener | null): void {
	_forwarder = forwarder;
}

/** A setting or command changed the voicing: drive the live graph and the engine, if present. */
export function announceEqVoicing(set: EqVoicing): void {
	assertEqVoicing(set, 'announceEqVoicing');
	_applier?.(set);
	_forwarder?.(set);
}
