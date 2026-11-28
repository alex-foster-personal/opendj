/**
 * The unit's slot kernels for HELIX, SPIRAL, MULTI TAP and REVERSE DELAY (issue #10015). Each
 * hosts the kernel already on main (#10002, #10003, #10009, #10006) behind the `BeatFxKernel`
 * contract, with the level law its catalog row names. The slot is a send and return (the
 * channel dry stays 1), so every slot returns WET ONLY and its return starts at exactly 0:
 * level 0 or OFF is bit-exact dry.
 *
 * - HELIX (hold law): the echo kernel in `echo` mode; LEVEL/DEPTH is `setHold`, the return opens
 *   to full while the hold is above 0.
 * - SPIRAL (depth law): LEVEL/DEPTH moves feedback and wet together; the slot returns
 *   `spiral.wet` only, never the kernel's dry-plus-wet `output`.
 * - MULTI TAP and REVERSE DELAY (balance law): LEVEL/DEPTH is the wet level.
 */
import { buildEchoKernel, type EchoKernel } from '../echo-kernel';
import { MULTITAP_LAW_DEFAULT, MULTITAP_MAX_TAPS, buildMultiTapKernel } from '../multitap-kernel';
import {
	buildReverseDelayKernel,
	loadReverseDelayWorklet,
	REVERSE_DELAY_PARAMS,
	type ReverseDelayKernel
} from '../reverse-delay-kernel';
import { buildSpiralKernel } from '../spiral-kernel';
import {
	BEAT_FX_ECHO_FEEDBACK,
	BEAT_FX_ECHO_LOOP_HP_HZ,
	BEAT_FX_ECHO_LOOP_LP_HZ,
	BEAT_FX_ECHO_MAX_DELAY_SEC
} from './echo-slot-kernel';
import type { BeatFxKernel } from './kernel-host';

/** Depth moves ramp this long (spec 01 section 4.3 Ramps row), as the echo slot. */
const DEPTH_RAMP_SEC = 0.012;
/** MULTI TAP build time; the first sync retunes it before anything is heard. */
const MULTITAP_BUILD_TIME_SEC = 0.5;

/** The HELIX slot: the BeatFxKernel contract plus the echo kernel it holds. */
export interface HelixSlotKernel extends BeatFxKernel {
	readonly echo: EchoKernel;
}

//----- helpers

/** A gain that starts at exactly 0 and ramps to each new depth over DEPTH_RAMP_SEC. */
function _wetReturn(ctx: BaseAudioContext): {
	gain: GainNode;
	rampTo(depth: number, at: number): void;
} {
	const gain = ctx.createGain();
	gain.gain.value = 0;
	let now = 0;
	return {
		gain,
		rampTo: (depth, at) => {
			gain.gain.cancelScheduledValues(at);
			gain.gain.setValueAtTime(now, at);
			gain.gain.linearRampToValueAtTime(depth, at + DEPTH_RAMP_SEC);
			now = depth;
		}
	};
}

//----- slots

/** HELIX: echo mode with LEVEL/DEPTH on `setHold` (loop gain to unity, input shut at 1). */
export function createHelixSlotKernel(ctx: BaseAudioContext): HelixSlotKernel {
	const echo = buildEchoKernel(ctx, {
		mode: 'echo',
		maxDelaySec: BEAT_FX_ECHO_MAX_DELAY_SEC,
		feedback: BEAT_FX_ECHO_FEEDBACK,
		loopHpHz: BEAT_FX_ECHO_LOOP_HP_HZ,
		loopLpHz: BEAT_FX_ECHO_LOOP_LP_HZ
	});
	const wet = _wetReturn(ctx);
	echo.output.connect(wet.gain);
	return {
		echo,
		input: echo.input,
		output: wet.gain,
		setTiming: (seconds, at) => echo.setTime(seconds, at),
		setDepth: (level, at) => {
			echo.setHold(level, at);
			wet.rampTo(level > 0 ? 1 : 0, at);
		},
		dispose: () => {
			echo.dispose();
			wet.gain.disconnect();
		}
	};
}

/** SPIRAL: LEVEL/DEPTH moves feedback and wet together; the return is the kernel's wet alone. */
export function createSpiralSlotKernel(ctx: BaseAudioContext): BeatFxKernel {
	const spiral = buildSpiralKernel(ctx, {
		depth: 0,
		loopHpHz: BEAT_FX_ECHO_LOOP_HP_HZ,
		loopLpHz: BEAT_FX_ECHO_LOOP_LP_HZ
	});
	return {
		input: spiral.input,
		output: spiral.wet,
		setTiming: (seconds, at) => spiral.setTime(seconds, at),
		setDepth: (level, at) => spiral.setDepth(level, at),
		dispose: () => spiral.dispose()
	};
}

/** MULTI TAP: every tap on, LEVEL/DEPTH is the wet level. */
export function createMultiTapSlotKernel(ctx: BaseAudioContext): BeatFxKernel {
	const multitap = buildMultiTapKernel(ctx, {
		timeSec: MULTITAP_BUILD_TIME_SEC,
		taps: MULTITAP_MAX_TAPS,
		wet: 0,
		multitapLaw: MULTITAP_LAW_DEFAULT
	});
	return {
		input: multitap.input,
		output: multitap.output,
		setTiming: (seconds, at) => multitap.setTime(seconds, at),
		setDepth: (level, at) => multitap.setWet(level, at),
		dispose: () => multitap.dispose()
	};
}

/**
 * REVERSE DELAY: one reversed repeat (feedback 0), LEVEL/DEPTH is the return gain. The worklet
 * loads once per context; until it splices in, the input feeds nothing, so the channel plays dry.
 * A failed load or a processor refusal is logged loud as REVERSE_DELAY_UNAVAILABLE, no fallback.
 */
export function createReverseDelaySlotKernel(ctx: BaseAudioContext): BeatFxKernel {
	const input = ctx.createGain();
	const wet = _wetReturn(ctx);
	let kernel: ReverseDelayKernel | null = null;
	let timingSec: number | null = null;
	let depth = 0;
	let disposed = false;
	const fail = (reason: string): void => {
		kernel?.dispose();
		kernel = null;
		console.error(`[beat-fx] REVERSE_DELAY_UNAVAILABLE: ${reason}`);
	};
	const splice = (): void => {
		if (disposed) return;
		kernel = buildReverseDelayKernel(ctx, {
			createWorkletNode: (c, name, options) => new AudioWorkletNode(c, name, options),
			onRefusal: (refusal) =>
				fail(`reverse delay worklet refused ${refusal.param}: ${refusal.reason}`)
		});
		const now = ctx.currentTime;
		kernel.setFeedback(0, now);
		if (timingSec !== null) kernel.setTime(timingSec, now);
		input.connect(kernel.input);
		kernel.output.connect(wet.gain);
		// A splice after the load fades the return in from 0, so a late engage never steps.
		wet.rampTo(depth, now);
	};
	void loadReverseDelayWorklet(ctx)
		.then(splice)
		.catch((error: unknown) => fail(`reverse delay worklet failed to load: ${String(error)}`));
	return {
		input,
		output: wet.gain,
		setTiming: (seconds, at) => {
			const { min, max } = REVERSE_DELAY_PARAMS.timeSec;
			if (!Number.isFinite(seconds) || seconds < min || seconds > max)
				throw new RangeError(
					`beat_fx reverse_delay time ${seconds * 1000} ms outside ${min * 1000}..${max * 1000} ms`
				);
			timingSec = seconds;
			kernel?.setTime(seconds, at);
		},
		setDepth: (level, at) => {
			depth = level;
			if (kernel !== null) wet.rampTo(level, at);
		},
		dispose: () => {
			disposed = true;
			input.disconnect();
			kernel?.dispose();
			wet.gain.disconnect();
		}
	};
}
