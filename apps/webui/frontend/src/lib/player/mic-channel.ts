/**
 * MIC channel in the web engine (issue #10111): the selected AUDIO IN (CUEOUT-10) with ON/OFF and
 * a LEVEL knob, summed into the master bus ahead of the master volume and never into the cue bus
 * or the practice blend (mimicked, DJM-900NXS2 MIC section). Capture runs with echo cancellation,
 * noise suppression and auto gain control off, so LEVEL is the only gain (hygiene).
 *
 *   input stream -> MediaStreamSource -> mic gain (micLevelGain(level)) -> master gain input
 *
 * Off until switched on; switching off ramps the gain to 0 over 10 ms, then stops the tracks and
 * disconnects, so the input is released. A refused or absent input is a named state, never faked.
 */
import type { MicChannelState, MicState } from '$lib/rb/mixer-types';
import { EQ_FREQ_HIGH_HZ, EQ_FREQ_LOW_HZ } from '$lib/player/constants';
import {
	requireHeadphoneDeviceApi,
	unlockAudioInputConstraints,
	withHeadphoneOperationTimeout
} from '$lib/player/headphones';
import { assertMicOpenAllowedNow } from '$lib/player/io-device-test-audio';

/** LEVEL at its top: +12 dB (0.5 is unity, 0 is silent). */
export const MIC_LEVEL_MAX_DB = 12;
/** The switch-off ramp before the input is released. */
export const MIC_RELEASE_RAMP_SEC = 0.01;

/** Issue #10116: MIC EQ range, each shelf -12..+12 dB. */
export const MIC_EQ_RANGE_DB = 12;

/** Issue #10116: an EQ knob 0..1 (0.5 flat) to shelf gain in dB, linear: -12 at 0, 0 at 0.5, +12 at 1. */
export function micEqDbFromKnob(knob: number): number {
	if (typeof knob !== 'number' || !Number.isFinite(knob) || knob < 0 || knob > 1)
		throw new RangeError(`mic EQ must be a number in 0..1; got ${String(knob)}`);
	return (knob - 0.5) * 2 * MIC_EQ_RANGE_DB;
}

/** LEVEL 0..1 to gain: linear in gain below centre (0 at 0, 1 at 0.5), linear in dB above (+12 dB at 1). */
export function micLevelGain(level: number): number {
	if (typeof level !== 'number' || !Number.isFinite(level) || level < 0 || level > 1)
		throw new RangeError(`mic level must be a number in 0..1; got ${String(level)}`);
	if (level <= 0.5) return level * 2;
	return 10 ** ((((level - 0.5) / 0.5) * MIC_LEVEL_MAX_DB) / 20);
}

/** What the channel needs from the page: the engine's context and master input, and the input device. */
export interface MicPort {
	context(): BaseAudioContext | null;
	/** The master bus input (`_masterGain`), upstream of the master volume. */
	masterInput(): AudioNode | null;
	/** Open the selected input with every processing stage off; rejects on refusal or absence. */
	openInput(): Promise<MediaStream>;
	/** Wait `ms` before releasing the input (the switch-off ramp). */
	wait(ms: number): Promise<void>;
}

interface Live {
	stream: MediaStream;
	source: MediaStreamAudioSourceNode;
	gain: GainNode;
	/** Issue #10116: input -> low -> high -> gain. */
	low: BiquadFilterNode;
	high: BiquadFilterNode;
}

let _live: Live | null = null;
/** Issue #16037: the token of the open in flight, or null; OFF, release and teardown clear it. */
let _pendingOpen: number | null = null;
let _openToken = 0;

/** The named state for a failed open: permission refused, no input device, or a plain error. */
export function micOpenFailureState(error: unknown): MicState {
	const name = error instanceof Error ? error.name : '';
	if (name === 'NotAllowedError' || name === 'SecurityError') return 'permission_denied';
	if (name === 'NotFoundError' || name === 'OverconstrainedError') return 'no_input';
	throw error;
}

/** Live mic nodes, for the graph tests. */
export function liveMicNodes(): {
	source: AudioNode;
	gain: GainNode;
	low: BiquadFilterNode;
	high: BiquadFilterNode;
} | null {
	return _live === null
		? null
		: { source: _live.source, gain: _live.gain, low: _live.low, high: _live.high };
}

function _shelf(
	ctx: BaseAudioContext,
	type: 'lowshelf' | 'highshelf',
	hz: number,
	knob: number
): BiquadFilterNode {
	const node = ctx.createBiquadFilter();
	node.type = type;
	node.frequency.value = hz;
	node.gain.value = micEqDbFromKnob(knob);
	return node;
}

/**
 * Apply ON/OFF and LEVEL to the channel state `mic`. ON opens the input and connects it through
 * the level gain into the master input; OFF ramps to 0, then releases. LEVEL ramps on a live channel.
 * Issue #16037: a second ON while an open is pending is a no-op, and an OFF or a teardown during a
 * pending open stops that stream when it arrives and never connects it.
 */
export async function applyMic(
	mic: MicChannelState,
	update: { enabled?: boolean; level?: number; eq_high?: number; eq_low?: number },
	port: MicPort
): Promise<void> {
	for (const band of ['eq_high', 'eq_low'] as const) {
		const knob = update[band];
		if (knob === undefined) continue;
		micEqDbFromKnob(knob);
		mic[band] = knob;
		const node = _live === null ? null : band === 'eq_high' ? _live.high : _live.low;
		if (node !== null) {
			const now = node.context.currentTime;
			node.gain.cancelScheduledValues(now);
			node.gain.setTargetAtTime(micEqDbFromKnob(knob), now, MIC_RELEASE_RAMP_SEC);
		}
	}
	if (update.level !== undefined) {
		micLevelGain(update.level);
		mic.level = update.level;
		if (_live !== null) {
			const ctx = _live.gain.context;
			_live.gain.gain.cancelScheduledValues(ctx.currentTime);
			_live.gain.gain.setTargetAtTime(
				micLevelGain(mic.level),
				ctx.currentTime,
				MIC_RELEASE_RAMP_SEC
			);
		}
	}
	if (update.enabled === undefined) return;
	if (update.enabled) {
		if (mic.enabled || _pendingOpen !== null) return;
		const ctx = port.context();
		const master = port.masterInput();
		if (ctx === null || master === null)
			throw new Error('mic: the audio graph is not built yet; press play once, then retry');
		const token = ++_openToken;
		_pendingOpen = token;
		let stream: MediaStream;
		try {
			stream = await port.openInput();
		} catch (error) {
			if (_pendingOpen !== token) return;
			_pendingOpen = null;
			mic.state = micOpenFailureState(error);
			mic.enabled = false;
			return;
		}
		if (_pendingOpen !== token) {
			for (const track of stream.getTracks()) track.stop();
			return;
		}
		_pendingOpen = null;
		const source = (ctx as AudioContext).createMediaStreamSource(stream);
		const gain = ctx.createGain();
		gain.gain.value = micLevelGain(mic.level);
		const low = _shelf(ctx, 'lowshelf', EQ_FREQ_LOW_HZ, mic.eq_low);
		const high = _shelf(ctx, 'highshelf', EQ_FREQ_HIGH_HZ, mic.eq_high);
		source.connect(low);
		low.connect(high);
		high.connect(gain);
		gain.connect(master);
		_live = { stream, source, gain, low, high };
		mic.enabled = true;
		mic.state = 'live';
		syncTalkover(mic);
		return;
	}
	if (_pendingOpen !== null) {
		_pendingOpen = null;
		mic.enabled = false;
		mic.state = 'off';
		syncTalkover(mic);
		return;
	}
	if (!mic.enabled) return;
	mic.enabled = false;
	mic.state = 'off';
	syncTalkover(mic);
	await releaseMic(port);
}

/** Ramp the live mic to 0 over 10 ms, then stop its tracks and disconnect it. */
export async function releaseMic(port: Pick<MicPort, 'wait'>): Promise<void> {
	_pendingOpen = null;
	const live = _live;
	if (live === null) return;
	_live = null;
	const ctx = live.gain.context;
	live.gain.gain.cancelScheduledValues(ctx.currentTime);
	live.gain.gain.setValueAtTime(live.gain.gain.value, ctx.currentTime);
	live.gain.gain.linearRampToValueAtTime(0, ctx.currentTime + MIC_RELEASE_RAMP_SEC);
	await port.wait(MIC_RELEASE_RAMP_SEC * 1000 + 5);
	for (const track of live.stream.getTracks()) track.stop();
	live.source.disconnect();
	live.low.disconnect();
	live.high.disconnect();
	live.gain.disconnect();
}

/** Graph teardown: release at once (the context is going away, so no ramp is heard). */
export function dropMicForTeardown(): void {
	if (_talkoverTimer !== null) clearInterval(_talkoverTimer);
	_talkoverTimer = null;
	_analyser = null;
	_detector = { ...TALKOVER_IDLE };
	_talkoverStage = null;
	_pendingOpen = null;
	const live = _live;
	_live = null;
	if (live === null) return;
	for (const track of live.stream.getTracks()) track.stop();
	live.source.disconnect();
	live.low.disconnect();
	live.high.disconnect();
	live.gain.disconnect();
}

/** The browser's input open: the selected AUDIO IN with echo cancellation, noise suppression and
 * auto gain control off (unlockAudioInputConstraints), the same path the I/O panel's Test uses. */
export async function openSelectedMicInput(
	selectedInputDeviceId: string | null
): Promise<MediaStream> {
	// AUDFID-04: the MIC channel opens a mic too, so it passes the same gate as the AUDIO IN Test
	// (CUEOUT-8393): refused while MAIN plays in the Mac app.
	assertMicOpenAllowedNow();
	const mediaDevices = requireHeadphoneDeviceApi();
	const listed = await withHeadphoneOperationTimeout(
		'enumerateDevices',
		mediaDevices.enumerateDevices()
	);
	const audio = unlockAudioInputConstraints(listed, selectedInputDeviceId);
	return await withHeadphoneOperationTimeout(
		'getUserMedia',
		mediaDevices.getUserMedia({ audio, video: false })
	);
}

// ----- TALK OVER (issue #10113) ------------------------------------------------------------
//
// While the mic carries signal, the non-mic master sum is ducked by the talkover level (normal),
// or only its mid range is (advanced: a 1 kHz peaking filter, Q 0.7, whose gain goes to the level).
// Mimicked: DJM-900NXS2 MIC section, XDJ-XZ utility list. Detector (hygiene, broadcast ducker
// figures): mic RMS over 20 ms above -40 dBFS engages; attack 10 ms, hold 300 ms, release 500 ms.

export const TALKOVER_LEVELS_DB = [-6, -12, -18, -24] as const;
export type TalkoverLevelDb = (typeof TALKOVER_LEVELS_DB)[number];
export const TALKOVER_MODES = ['normal', 'advanced'] as const;
export type TalkoverMode = (typeof TALKOVER_MODES)[number];
export const TALKOVER_DEFAULT_LEVEL_DB: TalkoverLevelDb = -18;
export const TALKOVER_THRESHOLD_DBFS = -40;
export const TALKOVER_ATTACK_MS = 10;
export const TALKOVER_HOLD_MS = 300;
export const TALKOVER_RELEASE_MS = 500;
export const TALKOVER_RMS_WINDOW_MS = 20;
export const TALKOVER_PEAK_HZ = 1000;
export const TALKOVER_PEAK_Q = 0.7;

export function assertTalkoverLevelDb(value: unknown): asserts value is TalkoverLevelDb {
	if (!(TALKOVER_LEVELS_DB as readonly unknown[]).includes(value))
		throw new RangeError(
			`talkover level_db must be one of ${TALKOVER_LEVELS_DB.join('|')}; got ${String(value)}`
		);
}

export function assertTalkoverMode(value: unknown): asserts value is TalkoverMode {
	if (!(TALKOVER_MODES as readonly unknown[]).includes(value))
		throw new RangeError(
			`talkover mode must be one of ${TALKOVER_MODES.join('|')}; got ${String(value)}`
		);
}

/** The detector's memory between steps. */
export interface TalkoverDetector {
	/** The duck now, in dB (0 = unity, negative = ducked). */
	duckDb: number;
	/** The last time the mic was above the threshold, or null. */
	lastLoudMs: number | null;
	/** The time of the previous step, or null before the first. */
	lastStepMs: number | null;
}

export const TALKOVER_IDLE: Readonly<TalkoverDetector> = Object.freeze({
	duckDb: 0,
	lastLoudMs: null,
	lastStepMs: null
});

/**
 * One detector step at `nowMs` with the mic's RMS `rmsDbfs` (over the last 20 ms). Returns the next
 * state; its `duckDb` is the target duck. Above the threshold the duck moves to `levelDb` within the
 * 10 ms attack; after the signal drops it holds 300 ms, then returns to 0 dB within the 500 ms release.
 */
export function talkoverStep(
	state: TalkoverDetector,
	rmsDbfs: number,
	nowMs: number,
	levelDb: TalkoverLevelDb
): TalkoverDetector {
	const loud = rmsDbfs > TALKOVER_THRESHOLD_DBFS;
	const lastLoudMs = loud ? nowMs : state.lastLoudMs;
	const dt = state.lastStepMs === null ? 0 : Math.max(0, nowMs - state.lastStepMs);
	const holding = lastLoudMs !== null && nowMs - lastLoudMs <= TALKOVER_HOLD_MS;
	const target = holding ? levelDb : 0;
	// Rate-limited toward the target: the full level in the 10 ms attack, back to 0 dB in the 500 ms release.
	let duckDb = state.duckDb;
	if (target < duckDb) duckDb = Math.max(target, duckDb + (levelDb * dt) / TALKOVER_ATTACK_MS);
	else if (target > duckDb)
		duckDb = Math.min(target, duckDb - (levelDb * dt) / TALKOVER_RELEASE_MS);
	if (Math.abs(duckDb - target) < 1e-9) duckDb = target;
	return { duckDb, lastLoudMs, lastStepMs: nowMs };
}

/** The talkover nodes on the non-mic master sum: deck bus -> peaking (advanced) -> duck (normal) -> master. */
export interface TalkoverStage {
	input: GainNode;
	peaking: BiquadFilterNode;
	duck: GainNode;
}

type TalkoverContext = Pick<BaseAudioContext, 'createGain' | 'createBiquadFilter'>;

/** Build the stage feeding `master`, at unity (peaking 0 dB, duck 1). */
export function buildTalkoverStage(ctx: TalkoverContext, master: AudioNode): TalkoverStage {
	const input = ctx.createGain();
	const peaking = ctx.createBiquadFilter();
	peaking.type = 'peaking';
	peaking.frequency.value = TALKOVER_PEAK_HZ;
	peaking.Q.value = TALKOVER_PEAK_Q;
	peaking.gain.value = 0;
	const duck = ctx.createGain();
	duck.gain.value = 1;
	input.connect(peaking);
	peaking.connect(duck);
	duck.connect(master);
	return { input, peaking, duck };
}

/** Drive the stage to `duckDb` in `mode`: normal moves the duck gain, advanced the peaking gain. */
export function applyTalkoverDuck(
	stage: TalkoverStage,
	mode: TalkoverMode,
	duckDb: number,
	now: number
): void {
	const duck = mode === 'normal' ? 10 ** (duckDb / 20) : 1;
	const peak = mode === 'advanced' ? duckDb : 0;
	stage.duck.gain.setTargetAtTime(duck, now, 0.002);
	stage.peaking.gain.setTargetAtTime(peak, now, 0.002);
}

/** RMS of `samples` in dBFS (-Infinity for silence). */
export function rmsDbfs(samples: Float32Array): number {
	let sum = 0;
	for (const s of samples) sum += s * s;
	const rms = Math.sqrt(sum / Math.max(1, samples.length));
	return rms === 0 ? -Infinity : 20 * Math.log10(rms);
}

let _talkoverStage: TalkoverStage | null = null;
let _talkoverTimer: ReturnType<typeof setInterval> | null = null;
let _detector: TalkoverDetector = { ...TALKOVER_IDLE };
let _analyser: AnalyserNode | null = null;

/** The engine's talkover stage for the current graph; null on teardown. */
export function attachTalkoverStage(stage: TalkoverStage | null): void {
	_talkoverStage = stage;
}

function _stopTalkover(mic: MicChannelState): void {
	if (_talkoverTimer !== null) clearInterval(_talkoverTimer);
	_talkoverTimer = null;
	_analyser?.disconnect();
	_analyser = null;
	_detector = { ...TALKOVER_IDLE };
	mic.talkover.engaged = false;
	const stage = _talkoverStage;
	if (stage !== null)
		applyTalkoverDuck(stage, mic.talkover.mode, 0, stage.duck.context.currentTime);
}

/** One 20 ms tick: read the mic's RMS, step the detector, drive the stage. Exposed for the tests. */
export function talkoverTick(mic: MicChannelState, rms: number, nowMs: number): void {
	_detector = talkoverStep(_detector, rms, nowMs, mic.talkover.level_db);
	mic.talkover.engaged = _detector.duckDb < 0;
	const stage = _talkoverStage;
	if (stage !== null)
		applyTalkoverDuck(stage, mic.talkover.mode, _detector.duckDb, stage.duck.context.currentTime);
}

/**
 * Run TALK OVER only while the mic is live and the switch is on; otherwise its nodes sit at unity
 * and nothing is read. Call after any mic or talkover change.
 */
export function syncTalkover(
	mic: MicChannelState,
	nowMs: () => number = () => performance.now()
): void {
	const live = _live;
	if (!mic.enabled || !mic.talkover.enabled || live === null || _talkoverStage === null) {
		_stopTalkover(mic);
		return;
	}
	if (_talkoverTimer !== null) return;
	const analyser = (live.gain.context as AudioContext).createAnalyser();
	analyser.fftSize = 1024;
	live.gain.connect(analyser);
	_analyser = analyser;
	const samples = new Float32Array(analyser.fftSize);
	_talkoverTimer = setInterval(() => {
		analyser.getFloatTimeDomainData(samples);
		talkoverTick(mic, rmsDbfs(samples), nowMs());
	}, TALKOVER_RMS_WINDOW_MS);
}

/** Apply a mic_talkover command's fields to `mic` and resync. */
export function applyTalkover(
	mic: MicChannelState,
	update: { enabled?: boolean; mode?: TalkoverMode; level_db?: TalkoverLevelDb }
): void {
	if (update.mode !== undefined) assertTalkoverMode(update.mode);
	if (update.level_db !== undefined) assertTalkoverLevelDb(update.level_db);
	if (update.enabled !== undefined) mic.talkover.enabled = update.enabled;
	if (update.mode !== undefined) mic.talkover.mode = update.mode;
	if (update.level_db !== undefined) mic.talkover.level_db = update.level_db;
	if (update.mode !== undefined) _stopTalkover(mic);
	syncTalkover(mic);
}
