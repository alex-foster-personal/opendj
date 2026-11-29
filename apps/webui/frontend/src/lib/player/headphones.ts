/**
 * The headphone / cue monitor: its own sink, its own graph, its own state.
 *
 * Extracted from `audio-engine.svelte.ts` under convention D5 -- the feature
 * file keeps the call sites, a subsystem with a real boundary keeps its own
 * arithmetic AND its own state. This is the one part of the player that owns a
 * SECOND audio sink: a dedicated cue `AudioContext` pinned with
 * `AudioContext.setSinkId`, fed from the engine graph through an AudioWorklet
 * sender/receiver bridge (SharedArrayBuffer ring when cross-origin-isolated,
 * MessageChannel otherwise). CUEOUT-13 adds an optional third BOOTH context
 * fed from the room-mix tap. Everything that follows from that -- the
 * `navigator.mediaDevices` capability checks, the equal-power cue/master
 * blend, the generation counter that stops a stale async selection publishing
 * over a disposed monitor -- lives here and nowhere else.
 *
 * The interface back to the engine is four edges and nothing more:
 *   - `ensureHeadphoneGraph(context, masterGain)`, because the master bus and
 *     the four channel cue gains are the engine's nodes, not this module's;
 *   - `applyHeadphoneMix()`, from the two mixer setters;
 *   - `disposeHeadphoneMonitor()`, from route teardown;
 *   - the device operations, which take a `MonitorSource` thunk so the
 *     engine's graph is still built at exactly the point inside the operation
 *     it always was, where a failure is wrapped as a headphone error.
 *
 * Nothing here sits on a Class A control path. `setHeadphoneMix` /
 * `setHeadphoneLevel` reach `applyHeadphoneMix()` synchronously; only the
 * device-selection flows await, and those are user-gesture driven rather than
 * transport.
 */

import {
	HEAD_DELAY_MAX_MS,
	HEADPHONE_OPERATION_TIMEOUT_MS,
	HEADPHONE_OUTPUT_MODES,
	PARAM_SMOOTH_S,
	assertHeadDelayMs,
	assertHeadphoneAlignmentMode,
	assertHeadphoneOutputMode,
	assertMasterDelayMs,
	headDelaySeconds,
	masterDelaySeconds,
	type HeadphoneOutputMode
} from '$lib/player/constants';
import { CUE_BRIDGE_TARGET_FRAMES, CueBridgeRing } from '$lib/player/cue-bridge-ring';
import { deriveAlignment } from '$lib/player/cue-align-policy';
import type { CueAlignBus } from '$lib/player/cue-align.svelte';
import type { CueBridgeWireResult } from '$lib/player/cue-bridge-wiring';
import { capturedSignalLevel } from '$lib/player/cue-latency';
import {
	IO_OPERATION_TIMEOUT_ERROR_NAME,
	ioDeviceAccessForFailure,
	ioDeviceAccessForListing,
	listNativeShellDevices,
	ioDeviceAccessRequestWasNotGranted,
	ioOperationTimedOut,
	joinElectronCoreAudioOutputs,
	listIoDevices,
	savedIoDeviceNotices,
	SYSTEM_DEFAULT_OUTPUT_ID,
	SYSTEM_DEFAULT_OUTPUT_LABEL,
	EXTERNAL_HEADPHONES_JACK_LABEL,
	systemDefaultOutputOnly,
	type SavedIoDevice
} from '$lib/player/io-device-access';
import { listCoreAudioOutputs } from '$lib/shell/native-shell';
import type { NativeCueSinkClient } from '$lib/player/cue-native-sink-client';
import {
	mainFollowsSystemOutput,
	nativeCueSinkConfig,
	nativeDeviceId,
	nativeOutputsAsHeadphoneOutputs,
	type NativeCueSinkEvent
} from '$lib/player/cue-native-sink';
import {
	assertMasterCanSound,
	masterRepairedFromCue,
	outputCannotSound,
	physicalOutputId,
	sameOutputDevice
} from '$lib/player/main-cue-collision';
import { loadMixerConfig, persistMixerConfig } from '$lib/player/mixer-config';
import {
	attachExtraMasterMuteNode,
	isMasterMuted,
	masterMuteGainValue
} from '$lib/player/master-mute.svelte';
import { assertBoothSignalMode, effectiveBoothGain } from '$lib/player/booth-output';
import { deckStates, mixerState } from '$lib/player/state.svelte';
import type { BoothSignalMode } from '$lib/rb/mixer-types';
import type { LivenessVerdict } from '$lib/rb/audio-output-liveness';
// Types only: the monitor is imported when the cue output starts (see
// _startHeadphoneLiveness), so it is not in the initial load of "/".
import type {
	HeadphoneOutputSnapshot,
	installCueBridgeHeadphoneLiveness
} from '$lib/rb/headphone-output-liveness';
import { recordPerfEvent } from '$lib/rb/perf-event-log';
import { pushToast } from '$lib/stores.svelte';
import { assertCueNotWirelessDelayed, outputIsWirelessDelayed } from './wireless-output';
import {
	cueOutputChangePlan,
	pinnedSinkReapplyPlan,
	sinkSelectIsNoop,
	type PinnedSinkReapplyPlan
} from './headphones-sink-plan';
import { micOpenRefusal } from './io-device-test';
import {
	IoRoutingRefusalError,
	type IoRoutingRefusal,
	type IoRoutingRefusalBus,
	type IoRoutingRefusalCode
} from './io-routing-refusal';

/**
 * One enumerated headphone output -- structurally the `HeadphoneOutputDevice`
 * of `$lib/rb/mixer-types`, derived from the mixer read model rather than
 * imported from it. A module whose only use for the shape is to filter and
 * merge a list has no business widening that module's importer count.
 */
export type HeadphoneOutput = (typeof mixerState)['headphones']['outputs'][number];

/**
 * The engine's tap for the monitor: the live AudioContext plus the master bus
 * the monitor listens to. A thunk rather than two arguments because it must be
 * resolved lazily, inside the selecting operation's try block.
 */
export type MonitorSource = () => { context: AudioContext; masterGain: GainNode };

/**
 * Every bus keeps its own refusal (issue #16977): one bus's refusal never
 * overwrites another's. `routing_refusal` stays one nullable field (the server
 * model and snapshots carry exactly one) and shows the newest refusal still
 * standing; when it clears, the next one still standing shows again.
 * `revision` is the counter value the entry was written at, so an operation
 * clears only a refusal that already stood when it started. `kind` is set where
 * the refusal is raised: `stale` stands until its device is listed again,
 * `collision` only while another bus shares its output, `other` until the
 * bus's next landed pick.
 */
type _RefusalKind = 'stale' | 'collision' | 'other';
type _BusRefusal = { refusal: IoRoutingRefusal; revision: number; kind: _RefusalKind };
const _busRefusals = new Map<IoRoutingRefusalBus, _BusRefusal>();

function _publishRoutingRefusal(): void {
	const shown = [..._busRefusals.values()].at(-1);
	mixerState.headphones.routing_refusal = shown === undefined ? null : { ...shown.refusal };
}

function _setRoutingRefusal(
	refusal: IoRoutingRefusal,
	toast = false,
	kind: _RefusalKind = 'other'
): void {
	_routingRefusalRevision += 1;
	// Re-inserted so the newest refusal is the one shown.
	_busRefusals.delete(refusal.bus);
	_busRefusals.set(refusal.bus, {
		refusal: { ...refusal },
		revision: _routingRefusalRevision,
		kind
	});
	_publishRoutingRefusal();
	recordPerfEvent('audio-io-routing-refused', refusal.message, null, 'warn');
	if (toast) pushToast(refusal.message, 'warn', undefined, undefined, {}, 'performance:io:routing-refusal');
}

let _routingRefusalRevision = 0;

function _dropRoutingRefusal(bus: IoRoutingRefusalBus): void {
	if (!_busRefusals.delete(bus)) return;
	_routingRefusalRevision += 1;
	_publishRoutingRefusal();
}

function _clearRoutingRefusal(bus?: IoRoutingRefusalBus, expectedRevision?: number): void {
	for (const [key, entry] of [..._busRefusals]) {
		if (bus !== undefined && key !== bus) continue;
		// A refusal written after this operation started is not this operation's to clear.
		if (expectedRevision !== undefined && entry.revision > expectedRevision) continue;
		_dropRoutingRefusal(key);
	}
}

function _clearOutputRoutingRefusal(expectedRevision?: number): void {
	for (const bus of ['master', 'cue', 'booth'] as const) _clearRoutingRefusal(bus, expectedRevision);
}

function _resetRoutingRefusals(): void {
	_busRefusals.clear();
	_routingRefusalRevision += 1;
	mixerState.headphones.routing_refusal = null;
}

/** Whether `deviceId` on `bus` still shares an output with another bus's live pick. */
function _stillCollides(bus: IoRoutingRefusalBus, deviceId: string): boolean {
	const outputs = mixerState.headphones.outputs;
	const masterId = mixerState.headphones.selected_master_output_device_id;
	const cueId = mixerState.headphones.selected_output_device_id;
	const boothId = mixerState.booth.selected_output_device_id;
	const shares = (other: string | null): boolean =>
		other !== null && other !== undefined && sameOutputDevice(outputs, deviceId, other);
	if (bus === 'master') {
		return shares(boothId) || (mixerState.headphones.output_mode === 'two_outputs' && shares(cueId));
	}
	if (bus === 'cue') {
		if (shares(boothId)) return true;
		return (
			dualSinkAssignment({
				outputs,
				selectedCueId: deviceId,
				selectedMasterId: masterId,
				currentRoomId: _nativeCueSink === null ? undefined : _nativeRoomOutputId
			}).cueRefusal !== undefined
		);
	}
	if (bus === 'booth') {
		return (
			dualSinkAssignment({
				outputs,
				selectedCueId: cueId,
				selectedMasterId: masterId,
				selectedBoothId: deviceId
			}).boothRefusal !== undefined
		);
	}
	return false;
}

/**
 * Drop the refusals the current devices and picks no longer justify: a
 * stale-device refusal once its device is listed again, and a collision once
 * the other bus has moved off the shared output.
 */
function _clearResolvedRoutingRefusals(): void {
	for (const [bus, { refusal, kind }] of [..._busRefusals]) {
		const listed = (bus === 'input' ? mixerState.headphones.inputs : mixerState.headphones.outputs).some(
			(device) => device.id === refusal.device_id
		);
		const resolved =
			kind === 'stale' ? listed : kind === 'collision' && !_stillCollides(bus, refusal.device_id);
		if (resolved) _dropRoutingRefusal(bus);
	}
}

function _refuseRouting(
	bus: IoRoutingRefusalBus,
	deviceId: string,
	message: string,
	code: IoRoutingRefusalCode = 'invalid',
	kind: _RefusalKind = 'other'
): never {
	const refusal = { bus, device_id: deviceId, message, code } satisfies IoRoutingRefusal;
	_setRoutingRefusal(refusal, false, kind);
	throw new IoRoutingRefusalError(refusal);
}

/** Run a pre-try guard; its throw becomes this bus's panel refusal. */
function _refuseRoutingOnThrow(
	bus: IoRoutingRefusalBus,
	deviceId: string,
	guard: () => void
): void {
	try {
		guard();
	} catch (error) {
		_refuseRouting(bus, deviceId, _detail(error));
	}
}

function _staleDeviceMessage(bus: IoRoutingRefusalBus, deviceId: string): string {
	const role = bus === 'master' ? 'MAIN' : bus === 'cue' ? 'CUE' : bus === 'booth' ? 'BOOTH' : 'AUDIO IN';
	return `${role} device ${deviceId} is no longer available. Rescan the audio devices, then choose an available ${role} device.`;
}

/**
 * Refuse a pick of a device that is not listed, as this bus's panel refusal
 * with its guidance (issue #16977). Runs before `assertHeadphoneOutputSelection`,
 * whose RangeError for the same case would otherwise skip the refusal.
 */
function _assertListedDevice(
	bus: IoRoutingRefusalBus,
	deviceId: string,
	devices: readonly { id: string }[]
): void {
	if (typeof deviceId !== 'string' || deviceId.trim() === '') {
		throw new TypeError('headphone output device id must be a non-empty string');
	}
	if (!devices.some((device) => device.id === deviceId)) {
		_refuseRouting(bus, deviceId, _staleDeviceMessage(bus, deviceId), 'invalid', 'stale');
	}
}

/** Legal `HeadphoneState.output_mode` values. Defined in player/constants.ts
 * (a leaf) since CUEOUT-14 so the alignment policy can validate a mode
 * without importing this graph; re-exported here for every existing importer. */
export { HEADPHONE_OUTPUT_MODES, assertHeadphoneOutputMode };
export type { HeadphoneOutputMode };

/** Main-output cue/master gains. Practice with no monitor selected keeps master
 * at unity (the room must never be silenced by MIX) and blends the cue bus on
 * top using the `headphoneMixGains` cue leg; any selected monitor (or
 * `two_outputs`) is master-only. */
export function practiceMainGains(
	mode: unknown,
	selectedOutputDeviceId: string | null,
	mix: number
): { cue: number; master: number } {
	assertHeadphoneOutputMode(mode);
	if (selectedOutputDeviceId !== null && typeof selectedOutputDeviceId !== 'string') {
		throw new TypeError('selected headphone output device id must be a string or null');
	}
	if (mode === 'split_cable') {
		return { cue: 0, master: 0 };
	}
	if (mode !== 'practice' || selectedOutputDeviceId !== null) {
		return { cue: 0, master: 1 };
	}
	return { cue: headphoneMixGains(mix).cue, master: 1 };
}

/** Split-cable L/R gains. Left is master-only mono (room); right is the cue
 * ear, scaled by headphone GAIN. */
export function splitCableGains(
	mode: unknown,
	mix: number,
	level: number
): { left: number; rightCue: number; rightMaster: number } {
	assertHeadphoneOutputMode(mode);
	_assertUnit('headphone level', level);
	if (mode !== 'split_cable') {
		return { left: 0, rightCue: 0, rightMaster: 0 };
	}
	const { cue, master } = headphoneMixGains(mix);
	return { left: 1, rightCue: cue * level, rightMaster: master * level };
}

/** Practice-path cue gain is MIX cue * GAIN. Master on that path is unscaled
 * so GAIN cannot silence the room when MIX is full master. */
export function practiceCueWithGain(practiceCue: number, level: number): number {
	_assertUnit('practice cue', practiceCue);
	_assertUnit('headphone level', level);
	return practiceCue * level;
}

export { CUE_BRIDGE_TARGET_FRAMES };

/** Knowable cue-bridge latency parts for calibration (round 6 reads this). */
export interface CueBridgeLatencyReport {
	bridge_buffer_ms: number;
	main_base_latency_ms: number;
	main_output_latency_ms: number;
	cue_base_latency_ms: number;
	cue_output_latency_ms: number;
	total_ms: number;
}

export function cueBridgeLatencyReport(): CueBridgeLatencyReport | null {
	const main = _outputContext;
	const nodes = _headphoneNodes;
	if (main === null || nodes === null) return null;
	const native = nodes.nativeCue;
	if (native !== null) {
		// CUEOUT-22: the shell's ring holds the same target fill as the in-page
		// bridge, and the device's own latency is what CoreAudio reports for it.
		const bridge_buffer_ms = CueBridgeRing.bufferLatencyMs(main.sampleRate);
		const main_base_latency_ms = main.baseLatency * 1000;
		const main_output_latency_ms = main.outputLatency * 1000;
		const cue_output_latency_ms = native.opened?.device_latency_ms ?? 0;
		return {
			bridge_buffer_ms,
			main_base_latency_ms,
			main_output_latency_ms,
			cue_base_latency_ms: 0,
			cue_output_latency_ms,
			total_ms:
				bridge_buffer_ms + main_base_latency_ms + main_output_latency_ms + cue_output_latency_ms
		};
	}
	const cue = nodes.cueContext;
	if (cue === null) return null;
	const bridge_buffer_ms = CueBridgeRing.bufferLatencyMs(cue.sampleRate);
	const main_base_latency_ms = main.baseLatency * 1000;
	const main_output_latency_ms = main.outputLatency * 1000;
	const cue_base_latency_ms = cue.baseLatency * 1000;
	const cue_output_latency_ms = cue.outputLatency * 1000;
	return {
		bridge_buffer_ms,
		main_base_latency_ms,
		main_output_latency_ms,
		cue_base_latency_ms,
		cue_output_latency_ms,
		total_ms:
			bridge_buffer_ms +
			main_base_latency_ms +
			main_output_latency_ms +
			cue_base_latency_ms +
			cue_output_latency_ms
	};
}

/** The monitor graph: channel cue sum and a master tap, blended equal-power,
 * through one level gain and HEAD DELAY into the cue bridge input. Practice
 * mode also owns a second equal-power pair that sits in the main output path. */
export interface HeadphoneNodes {
	cueSum: GainNode;
	masterMonitor: GainNode;
	/** Issue #10088 MASTER CUE: master into the cue sum, 1 while on and 0 off, so every cue path hears it. */
	masterCue: GainNode;
	/** Issue #10092 MONO SPLIT: cue and master each summed to mono, cue on L and master on R into `level`. */
	monoCueGain: GainNode;
	monoMasterGain: GainNode;
	monoSplitMerger: ChannelMergerNode;
	cueMix: GainNode;
	masterMix: GainNode;
	level: GainNode;
	delay: DelayNode;
	/** Chirp target and live cue feed into the bridge sender. */
	bridgeInput: GainNode;
	bridgeSender: AudioWorkletNode | null;
	cueContext: (AudioContext & { setSinkId?: (sinkId: string) => Promise<void> }) | null;
	bridgeReceiver: AudioWorkletNode | null;
	cueDeviceId: string | null;
	bridgeControl: Int32Array | null;
	/** CUEOUT-13: an independent bridge carrying the room mix to BOOTH. */
	boothGain: GainNode;
	/** Parallel mute+delay so BOOTH never sees the practice/split cue blend. */
	boothMute: GainNode;
	boothDelay: DelayNode;
	boothSender: AudioWorkletNode | null;
	boothContext: (AudioContext & { setSinkId?: (sinkId: string) => Promise<void> }) | null;
	boothReceiver: AudioWorkletNode | null;
	boothDeviceId: string | null;
	boothControl: Int32Array | null;
	/** CUEOUT-22: the Mac app's native cue output, in place of `cueContext`. */
	nativeCue: NativeCueSinkClient | null;
	practiceCueMix: GainNode;
	practiceMasterMix: GainNode;
	masterSplitter: ChannelSplitterNode;
	cueSplitter: ChannelSplitterNode;
	masterLeftHalf: GainNode;
	masterRightHalf: GainNode;
	cueLeftHalf: GainNode;
	cueRightHalf: GainNode;
	masterMono: GainNode;
	cueMono: GainNode;
	splitLeftGain: GainNode;
	splitRightCueGain: GainNode;
	splitRightMasterGain: GainNode;
	splitMerger: ChannelMergerNode;
	/** Observers only: application-bus level does not prove physical output. */
	masterSignalAnalyser: AnalyserNode | null;
	cueSignalAnalyser: AnalyserNode | null;
	meterSilence: GainNode | null;
}

let _headphoneNodes: HeadphoneNodes | null = null;
/** True only while the engine has wired the monitor blend to channels 3/4 of
 * the same multichannel destination that carries master on 1/2. */
let _multichannelMonitorActive = false;
/** The engine AudioContext the master mix is pinned onto via setSinkId. */
let _outputContext: AudioContext | null = null;

/** The live monitor graph, for the calibration effects in cue-align-audio.ts.
 * Both are null until the headphone graph is built. */
export function liveCalibrationGraph(): { ctx: AudioContext | null; nodes: HeadphoneNodes | null } {
	return { ctx: _outputContext, nodes: _headphoneNodes };
}
let _cueBridgeReady: Promise<void> | null = null;
let _boothBridgeReady: Promise<void> | null = null;
let _bridgeUnderrunCount = 0;
let _boothBridgeUnderrunCount = 0;
/** Bumped by every teardown. An operation that started under an older
 * generation refuses to publish rather than resurrect a disposed monitor. */
let _headphoneGeneration = 0;
/** Signal meters: sampled on a 10 Hz timer, and only while a consumer (the
 * I/O panel or the calibration modal) holds them. The always-on 60 Hz
 * requestAnimationFrame loop this replaces kept Chromium producing a main
 * frame every vsync at idle and wrote two ISO strings per frame. */
export const SIGNAL_METER_INTERVAL_MS = 100;
let _signalMeterTimer: ReturnType<typeof setInterval> | null = null;
let _signalMeterConsumers = 0;
/** Samples the live graph's analysers once; null while no graph exists. */
let _signalSampler: ((reason: 'tick' | 'demand') => void) | null = null;
/** A meter tick closer than this to the previous sample is skipped: the last
 * reading is that fresh already, and the AudioContext clock may not have moved
 * a render quantum yet, which the stall check below would misread as stalled.
 * One 60 Hz frame, the cadence the stall check was written against. */
const SIGNAL_MIN_SAMPLE_GAP_MS = 16;
let _lastSignalSampleAt = -Infinity;
/** A meter tick that landed inside SIGNAL_MIN_SAMPLE_GAP_MS of the previous
 * sample (an on-demand read just before it) is not dropped: it is retried once
 * the gap has passed, so a signal that appears right after a demand read still
 * shows on that tick, not one interval later. */
let _deferredSignalTick: ReturnType<typeof setTimeout> | null = null;
/** Bumped by every master-device pick. An older pick must not publish or roll
 * the route back after a newer pick has started: that rollback is how a few
 * quick switches left MAIN failed and silent, and picking the menu's device
 * again did nothing. */
let _masterSelectSerial = 0;
/** Bumped by every automatic MAIN re-pin. Device changes advance no pick
 * serial, so two overlapping re-pins would otherwise both read as current, and
 * the older one landing last would leave the sink off the MAIN shown. */
let _masterRepinSerial = 0;
/** Bumped by every output refresh: only the newest listing is published. */
let _outputRefreshSerial = 0;
/** Bumped by every CUE pick that changes anything. An older CUE pick (a split
 * or an ordinary one) must not publish, save or roll back over a newer one. */
let _cueSelectSerial = 0;
/** CUE picks still settling (from any mount), and the mount generation a
 * superseded one belonged to, or null. Staleness is scoped to its mount: the
 * last work to settle may be a retired mount's, and must not strand the
 * current mount's correction. */
let _cuePicksInFlight = 0;
let _staleCuePickGeneration: number | null = null;
/** How long CUE work (or a MAIN sink move) waits on a browser or shell
 * operation that outlived its timeout before it is released anyway: one that
 * never settles must not hold every later correction and the Audio I/O Test's
 * "still switching" refusal. */
const CUE_LATE_SETTLE_GRACE_MS = 10_000;

/** Settle CUE work (begun at `serial` in `generation`) once `underlying`
 * settles, or after the grace at most. One that lands after the grace, once a
 * newer CUE pick has started, is still corrected: it may have silenced or
 * moved the CUE that pick published. */
function _settleCueWorkWhen(
	underlying: Promise<unknown>,
	serial: number,
	generation: number,
	landedOffMenu: () => boolean = () => false
): void {
	let done = false;
	const timer = setTimeout(() => {
		done = true;
		_cueWorkSettled(serial !== _cueSelectSerial, generation);
	}, CUE_LATE_SETTLE_GRACE_MS);
	const landed = (): void => {
		clearTimeout(timer);
		const stale = serial !== _cueSelectSerial || landedOffMenu();
		if (!done) {
			done = true;
			_cueWorkSettled(stale, generation);
		} else if (stale && generation === _headphoneGeneration) {
			// One more unit of stale CUE work: corrected now, or once the work
			// still in flight settles.
			_cuePicksInFlight += 1;
			_cueWorkSettled(true, generation);
		}
	};
	void underlying.then(landed, landed);
}
/** Where a failing CUE pick rolls back to: the CUE last published (a pick that
 * landed, a split that committed), or what the first of a run of overlapping
 * picks found. Never an older pick's optimistic menu write, which may never
 * open (a newer pick that fails while an older one is pending would otherwise
 * restore a device that never played). */
let _cueRollback: {
	id: string | null;
	active: boolean;
	mode: typeof mixerState.headphones.output_mode;
} | null = null;

/** Note the CUE now shown as the one a failing pick restores. */
function _noteLandedCue(): void {
	const hp = mixerState.headphones;
	_cueRollback = { id: hp.selected_output_device_id, active: hp.active, mode: hp.output_mode };
}

function _ioDeviceRowsUnchanged(
	previous: readonly HeadphoneOutput[],
	next: readonly HeadphoneOutput[]
): boolean {
	if (previous.length !== next.length) return false;
	return previous.every((row, index) => {
		const other = next[index];
		return other !== undefined && row.id === other.id && row.label === other.label;
	});
}

/** True when a fresh listing names the same outputs the menu already carries. */
function _headphoneListingUnchanged(
	previousOutputs: readonly HeadphoneOutput[],
	previousInputs: readonly HeadphoneOutput[],
	listing: ReturnType<typeof listIoDevices>,
	previousNativeRoom: string | null | undefined,
	nextNativeRoom: string | null | undefined
): boolean {
	return (
		_ioDeviceRowsUnchanged(previousOutputs, listing.outputs) &&
		_ioDeviceRowsUnchanged(previousInputs, listing.inputs) &&
		previousNativeRoom === nextNativeRoom
	);
}
/** MAIN sink moves still awaiting the device. While one is pending, the menu's
 * device is optimistic, not landed, so a repeat pick of it must move the sink
 * itself rather than take the no-op path and trust a move that may yet fail. */
let _masterSinkMovesInFlight = 0;
/** MAIN moves that outlived their timeout, counted for this route only: a
 * teardown resets it, so a retired mount's late move never reads as the
 * replacement's switch. */
let _lateMasterMovesInFlight = 0;
function _masterMovesPending(): number {
	return _masterSinkMovesInFlight + _lateMasterMovesInFlight;
}
/** Count one MAIN sink move for this route; the returned end uncounts it.
 * A teardown resets the count, so a retired route's move that settles later
 * never decrements, or reads as, the replacement's. */
function _beginMasterMove(): () => void {
	const generation = _headphoneGeneration;
	_masterSinkMovesInFlight += 1;
	let ended = false;
	return () => {
		if (ended) return;
		ended = true;
		if (generation === _headphoneGeneration) _masterSinkMovesInFlight -= 1;
	};
}
/** The device the last MAIN sink move that succeeded landed on: where the room
 * physically plays, whatever the menu shows. */
let _landedMasterSinkId: string | null = null;

/** Where the MAIN sink last landed in this mount, or null when no move has
 * landed since the routes were set up. Read by the Audio I/O Test, which
 * refuses to beep a live graph routed somewhere other than the shown MAIN. */
export function landedMasterSinkId(): string | null {
	return _landedMasterSinkId;
}

/** The retry error of a MAIN output change whose room reopen failed, while no
 * reopen has succeeded since: the room may report `running` on a dead stream,
 * so the Audio I/O Test refuses and a refresh keeps the error shown. */
let _mainReopenError: string | null = null;

export function mainReopenFailed(): boolean {
	return _mainReopenError !== null;
}

/** Whether a MAIN sink move or a CUE pick is still settling, so the live graph
 * may still play on the previous device while the menu shows the new one. Read
 * by the Audio I/O Test, which refuses to beep until the switch lands. */
export function outputSwitchesPending(): { master: boolean; cue: boolean } {
	return { master: _masterMovesPending() > 0, cue: _cuePicksInFlight > 0 };
}
const _outputMoveListeners = new Set<(only?: 'cue') => void>();
/** Called whenever a MAIN or CUE sink move starts, from a pick or on its own (a
 * device change's re-pin, a correction), and whenever a live route is lost
 * (the shell's CUE device or MAIN pin, its connection, a failed cue bridge).
 * A running Audio I/O Test listens, so it is cut rather than finishing on
 * another device than the one it tested, or on none. `only` is 'cue' when
 * just the two-output CUE is affected (its liveness recovery re-binding it). */
export function onOutputMoveStarted(listener: (only?: 'cue') => void): () => void {
	_outputMoveListeners.add(listener);
	return () => _outputMoveListeners.delete(listener);
}
function _outputMoveStarted(only?: 'cue'): void {
	for (const listener of [..._outputMoveListeners]) listener(only);
}
/** A correction that found other moves still pending; it runs once they settle. */
let _deferredReassertContext: AudioContext | null = null;
let _signalMeterFrame: number | null = null;

function _clearSignal(name: 'master' | 'cue' | 'input', state: 'inactive' | 'unavailable'): void {
	const signal = mixerState.headphones.signals[name];
	signal.state = state;
	signal.rms = null;
	signal.peak = null;
	signal.measured_at = null;
}

function _publishSignal(name: 'master' | 'cue' | 'input', samples: Float32Array): void {
	const signal = mixerState.headphones.signals[name];
	const level = capturedSignalLevel(samples);
	signal.state = 'measured';
	signal.rms = level.rms;
	signal.peak = level.peak;
	signal.measured_at = new Date().toISOString();
}

/** The calibration capture's live mic level, published to the IO panel's
 * INPUT meter while a cue-alignment capture is pulling frames. */
export function publishCalibrationInputSignal(samples: Float32Array): void {
	_publishSignal('input', samples);
}

export function clearCalibrationInputSignal(): void {
	_clearSignal('input', 'inactive');
}

function _stopSignalTimer(): void {
	if (_signalMeterTimer !== null) clearInterval(_signalMeterTimer);
	_signalMeterTimer = null;
	if (_deferredSignalTick !== null) clearTimeout(_deferredSignalTick);
	_deferredSignalTick = null;
}

function _deferSignalTick(waitMs: number): void {
	if (_deferredSignalTick !== null) return;
	_deferredSignalTick = setTimeout(
		() => {
			_deferredSignalTick = null;
			if (_signalMeterTimer !== null) _signalSampler?.('tick');
		},
		Math.max(0, Math.ceil(waitMs))
	);
}

function _syncSignalTimer(): void {
	const wanted =
		_signalSampler !== null && _signalMeterConsumers > 0 && typeof setInterval === 'function';
	if (!wanted) {
		_stopSignalTimer();
		return;
	}
	if (_signalMeterTimer !== null) return;
	_signalSampler?.('tick');
	_signalMeterTimer = setInterval(() => _signalSampler?.('tick'), SIGNAL_METER_INTERVAL_MS);
}

function _stopSignalMeters(): void {
	_signalSampler = null;
	_lastSignalSampleAt = -Infinity;
	_stopSignalTimer();
	_clearSignal('master', 'unavailable');
	_clearSignal('cue', 'unavailable');
	_clearSignal('input', 'inactive');
}

/** Hold the signal meters live while a consumer is mounted (I/O panel,
 * calibration modal). Returns the release. Reference counted. */
export function acquireHeadphoneSignalMeters(): () => void {
	_signalMeterConsumers += 1;
	_syncSignalTimer();
	let released = false;
	return () => {
		if (released) return;
		released = true;
		_signalMeterConsumers = Math.max(0, _signalMeterConsumers - 1);
		_syncSignalTimer();
	};
}

/** One on-demand sample for a non-reactive reader (the window IPC query, the
 * ui-mirror publish), so their snapshot is fresh with no consumer mounted.
 * Rate-limited to the meter interval. Never call this from a `$derived` or
 * render path: it writes `$state`. */
export function refreshHeadphoneSignals(): void {
	_signalSampler?.('demand');
}

/** Sample actual AnalyserNode buffers. There is deliberately no timer-made
 * level ESTIMATE: the timer only decides when to read the real analysers. */
function _startSignalMeters(nodes: HeadphoneNodes): void {
	_stopSignalMeters();
	if (nodes.masterSignalAnalyser === null || nodes.cueSignalAnalyser === null) {
		return;
	}
	const master = new Float32Array(nodes.masterSignalAnalyser.fftSize);
	const cue = new Float32Array(nodes.cueSignalAnalyser.fftSize);
	let lastContextTime = -Infinity;
	_signalSampler = (reason) => {
		if (_headphoneNodes !== nodes) return;
		const now = performance.now();
		// A burst of on-demand reads inside one interval reuses the last sample.
		// A meter tick always samples (so a signal that appears shows within one
		// tick even right after an on-demand read); when the last sample is under
		// one frame old, the tick is deferred to the end of that frame rather
		// than dropped. Either way the gap is at least one 60 Hz frame, as under
		// the old frame loop, so an unchanged currentTime below still means a
		// stalled clock.
		const minGap = reason === 'demand' ? SIGNAL_METER_INTERVAL_MS - 1 : SIGNAL_MIN_SAMPLE_GAP_MS;
		const sinceLast = now - _lastSignalSampleAt;
		if (sinceLast < minGap) {
			if (reason === 'tick') _deferSignalTick(minGap - sinceLast);
			return;
		}
		_lastSignalSampleAt = now;
		const contextTime = nodes.level.context.currentTime;
		if (
			nodes.level.context.state !== 'running' ||
			!Number.isFinite(contextTime) ||
			contextTime <= lastContextTime
		) {
			_clearSignal('master', 'inactive');
			_clearSignal('cue', 'inactive');
			return;
		}
		lastContextTime = contextTime;
		nodes.masterSignalAnalyser?.getFloatTimeDomainData(master);
		nodes.cueSignalAnalyser?.getFloatTimeDomainData(cue);
		_publishSignal('master', master);
		_publishSignal('cue', cue);
	};
	_syncSignalTimer();
}

/** Unit-interval guard for the mix knob. Deliberately a private leaf here
 * rather than an import: the engine's copy guards trim/EQ/fader/master, and
 * reaching back into the feature file for five lines would put an import cycle
 * where a boundary is supposed to be. */
function _assertUnit(name: string, value: number): void {
	if (!Number.isFinite(value) || value < 0 || value > 1) {
		throw new RangeError(`${name} must be within 0..1, got ${value}`);
	}
}

/** Smoothed param write on the monitor's own clock. Reads `currentTime` per
 * call, exactly as the engine's `_setParam` did. */
function _setMonitorParam(nodes: HeadphoneNodes, param: AudioParam, value: number): void {
	param.setTargetAtTime(value, nodes.level.context.currentTime, PARAM_SMOOTH_S);
}

/** Equal-power CUE/MASTER gains, where 0 is full cue and 1 is full master. */
export function headphoneMixGains(mix: number): { cue: number; master: number } {
	_assertUnit('headphone mix', mix);
	if (mix === 0) return { cue: 1, master: 0 };
	if (mix === 1) return { cue: 0, master: 1 };
	return {
		cue: Math.cos((mix * Math.PI) / 2),
		master: Math.sin((mix * Math.PI) / 2)
	};
}

/** Pure targets for `applyHeadphoneMix` (issue #3982 regression tests). */
export interface HeadphoneMixTargets {
	monitorLive: boolean;
	monitorCueMix: number;
	monitorMasterMix: number;
	monitorLevel: number;
	practiceCueMix: number;
	practiceMasterMix: number;
	splitLeft: number;
	splitRightCue: number;
	splitRightMaster: number;
	/** Issue #10088: the MASTER CUE gain, master into the cue sum. */
	masterCue: number;
	/** Issue #10092: MONO SPLIT legs into the monitor level: mono cue to L, mono master to R. */
	monitorMonoCue: number;
	monitorMonoMaster: number;
}

export function headphoneMixTargetGains(params: {
	output_mode: unknown;
	selected_output_device_id: string | null;
	mix: number;
	level: number;
	active: boolean;
	/** A multichannel interface is carrying the cue on its own channel pair. */
	multichannel_monitor_active: boolean;
	/** Issue #10088: MASTER CUE; absent reads as off. */
	master_cue?: boolean;
	/** Issue #10092: headphone MONO SPLIT, two_outputs only; absent reads as STEREO. */
	mono_split?: boolean;
}): HeadphoneMixTargets {
	const {
		mix,
		level,
		active,
		output_mode,
		selected_output_device_id,
		multichannel_monitor_active
	} = params;
	const gains = headphoneMixGains(mix);
	const monitorLive = multichannel_monitor_active || (output_mode === 'two_outputs' && active);
	// Issue #10092: MONO SPLIT moves the monitor blend onto the mono legs; practice and split_cable ignore it.
	const monoSplit = monitorLive && output_mode === 'two_outputs' && params.mono_split === true;
	// MAIN/practice always blends cue into the speaker path; a stale cue device id left
	// in state after leaving two_outputs must not silence channel CUE on speakers.
	const practiceDeviceId = output_mode === 'practice' ? null : selected_output_device_id;
	const practice = practiceMainGains(output_mode, practiceDeviceId, mix);
	const split = splitCableGains(output_mode, mix, level);
	return {
		monitorLive,
		monitorCueMix: monitorLive && !monoSplit ? gains.cue : 0,
		monitorMasterMix: monitorLive && !monoSplit ? gains.master : 0,
		monitorLevel: monitorLive ? level : 0,
		practiceCueMix: practiceCueWithGain(practice.cue, level),
		practiceMasterMix: practice.master,
		splitLeft: split.left,
		splitRightCue: split.rightCue,
		splitRightMaster: split.rightMaster,
		// Issue #10088: unity into the cue sum in every output mode; MIX, practice and split then blend it as cue.
		masterCue: params.master_cue === true ? 1 : 0,
		monitorMonoCue: monoSplit ? gains.cue : 0,
		monitorMonoMaster: monoSplit ? gains.master : 0
	};
}

/** Issue #10088 MASTER CUE: hear the master bus in the headphones beside any cued channels. */
export function setMasterCue(enabled: boolean): void {
	if (typeof enabled !== 'boolean') throw new TypeError('master_cue enabled must be boolean');
	mixerState.headphones.master_cue = enabled;
	applyHeadphoneMix();
}

/** Issue #10092 MONO SPLIT: in two_outputs the phones hear mono cue on L and mono master on R. */
export function setHeadphoneMonoSplit(enabled: boolean): void {
	if (typeof enabled !== 'boolean') throw new TypeError('headphone_mono_split enabled must be boolean');
	mixerState.headphones.mono_split = enabled;
	applyHeadphoneMix();
}

/** MIX knob fill: cue orange at 0 (max left), master accent at 1. Never EQ red. */
export function headphoneMixAccent(mix: number): string {
	_assertUnit('headphone mix', mix);
	const cuePercent = Math.round((1 - mix) * 100);
	return `color-mix(in srgb, var(--rb-orange) ${cuePercent}%, var(--rb-accent))`;
}

export function assertHeadphoneOutputSelection(
	deviceId: string,
	outputs: readonly HeadphoneOutput[]
): void {
	if (typeof deviceId !== 'string' || deviceId.trim() === '') {
		throw new TypeError('headphone output device id must be a non-empty string');
	}
	if (!outputs.some((output) => output.id === deviceId)) {
		throw new RangeError(`headphone output ${deviceId} is not an enumerated headphone output`);
	}
}

/** Merge a browser-authorized output into the serializable read model. */
export function mergeHeadphoneOutput(
	outputs: readonly HeadphoneOutput[],
	device: Pick<MediaDeviceInfo, 'deviceId' | 'label'>
): HeadphoneOutput[] {
	if (typeof device.deviceId !== 'string' || device.deviceId.trim() === '') {
		throw new TypeError('acquired headphone output device id must be a non-empty string');
	}
	if (typeof device.label !== 'string') {
		throw new TypeError('acquired headphone output label must be a string');
	}
	const next = { id: device.deviceId, label: device.label };
	return outputs.some((output) => output.id === next.id)
		? outputs.map((output) => (output.id === next.id ? next : { ...output }))
		: [...outputs.map((output) => ({ ...output })), next];
}

/** Browsers may rotate opaque output IDs when device permission changes. An
 * unenumerated sink is no longer trustworthy, so stop reporting it as live. */
export function reconcileHeadphoneOutputRefresh(
	active: boolean,
	selectedOutputDeviceId: string | null,
	outputs: readonly HeadphoneOutput[]
): { active: boolean; selected_output_device_id: string | null } {
	if (typeof active !== 'boolean') throw new TypeError('headphone active state must be boolean');
	if (selectedOutputDeviceId !== null && typeof selectedOutputDeviceId !== 'string') {
		throw new TypeError('selected headphone output device id must be a string or null');
	}
	if (
		selectedOutputDeviceId === null ||
		outputs.some((output) => output.id === selectedOutputDeviceId)
	) {
		return { active, selected_output_device_id: selectedOutputDeviceId };
	}
	return { active: false, selected_output_device_id: null };
}

export function headphoneSelectionStages(): readonly string[] {
	return ['setSinkId', 'resume', 'publish'];
}

export function headphoneReselectionStages(): readonly string[] {
	return ['setSinkId', 'resume', 'publish'];
}

export function headphoneReselectionResult(candidateAccepted: boolean): {
	replaceCurrentElement: boolean;
	publishSelection: boolean;
	detachPrevious: boolean;
} {
	if (typeof candidateAccepted !== 'boolean') {
		throw new TypeError('headphone candidate acceptance must be boolean');
	}
	return candidateAccepted
		? { replaceCurrentElement: true, publishSelection: true, detachPrevious: false }
		: { replaceCurrentElement: false, publishSelection: false, detachPrevious: false };
}

export function headphoneOwnershipIsCurrent(
	operationGeneration: number,
	currentGeneration: number,
	nodesOwned: boolean
): boolean {
	return (
		Number.isInteger(operationGeneration) &&
		Number.isInteger(currentGeneration) &&
		operationGeneration === currentGeneration &&
		nodesOwned
	);
}

export function assertHeadphoneOwnership(
	operationGeneration: number,
	currentGeneration: number,
	nodesOwned: boolean
): void {
	if (!headphoneOwnershipIsCurrent(operationGeneration, currentGeneration, nodesOwned)) {
		throw new Error('stale headphone operation cannot publish state after disposal');
	}
}

export async function withHeadphoneOperationTimeout<T>(
	operation: string,
	promise: Promise<T>,
	timeoutMs = HEADPHONE_OPERATION_TIMEOUT_MS
): Promise<T> {
	if (!Number.isInteger(timeoutMs) || timeoutMs <= 0) {
		throw new RangeError(
			`headphone ${operation} timeout must be a positive integer, got ${timeoutMs}`
		);
	}
	let timeoutId: ReturnType<typeof setTimeout> | null = null;
	const timeout = new Promise<never>((_, reject) => {
		timeoutId = setTimeout(() => {
			const error = new Error(`headphone ${operation} timed out after ${timeoutMs}ms`);
			error.name = IO_OPERATION_TIMEOUT_ERROR_NAME;
			reject(error);
		}, timeoutMs);
	});
	try {
		return await Promise.race([promise, timeout]);
	} finally {
		if (timeoutId !== null) clearTimeout(timeoutId);
	}
}

/** B2BROOM-01: whether this laptop feeds the room; owned by `rb/link/room-speakers.svelte.ts`,
 * which only runs in a B2B session. On outside one, so a laptop without B2B plays as before. */
let _roomSpeakersOn = true;

/** B2BROOM-01: turn the room path of the shared output on or off. Called by
 * `room-speakers.svelte.ts`, never by a control. */
export function setHeadphoneRoomSpeakersOn(on: boolean): void {
	if (typeof on !== 'boolean') throw new TypeError('setHeadphoneRoomSpeakersOn: on must be boolean');
	_roomSpeakersOn = on;
	applyHeadphoneMix();
}

/**
 * Write the current mix/level onto the monitor graph.
 *
 * The smoothing clock is the monitor graph's OWN context (`nodes.level.context`
 * is the AudioContext those nodes were created from, i.e. the engine's `_ctx`),
 * so this no longer has to reach back into the engine for it. The engine's
 * `_setParam` guarded `_ctx === null`; that guard was unreachable from here,
 * because a non-null `_headphoneNodes` already implies a live context.
 */
export function applyHeadphoneMix(): void {
	const nodes = _headphoneNodes;
	if (nodes === null) return;
	const targets = headphoneMixTargetGains({
		output_mode: mixerState.headphones.output_mode,
		selected_output_device_id: mixerState.headphones.selected_output_device_id,
		mix: mixerState.headphones.mix,
		level: mixerState.headphones.level,
		active: mixerState.headphones.active,
		multichannel_monitor_active: _multichannelMonitorActive,
		master_cue: mixerState.headphones.master_cue,
		mono_split: mixerState.headphones.mono_split
	});
	_setMonitorParam(nodes, nodes.masterCue.gain, targets.masterCue);
	_setMonitorParam(nodes, nodes.monoCueGain.gain, targets.monitorMonoCue);
	_setMonitorParam(nodes, nodes.monoMasterGain.gain, targets.monitorMonoMaster);
	_setMonitorParam(nodes, nodes.cueMix.gain, targets.monitorCueMix);
	_setMonitorParam(nodes, nodes.masterMix.gain, targets.monitorMasterMix);
	_setMonitorParam(nodes, nodes.level.gain, targets.monitorLevel);
	// B2BROOM-01: Speakers off zeroes ONLY the room path of the shared output (practice blend,
	// split-cable left); the monitor and the split-cable right ear keep their master.
	const room = _roomSpeakersOn ? 1 : 0;
	_setMonitorParam(nodes, nodes.practiceCueMix.gain, targets.practiceCueMix * room);
	_setMonitorParam(nodes, nodes.practiceMasterMix.gain, targets.practiceMasterMix * room);
	_setMonitorParam(nodes, nodes.splitLeftGain.gain, targets.splitLeft * room);
	_setMonitorParam(nodes, nodes.splitRightCueGain.gain, targets.splitRightCue);
	_setMonitorParam(nodes, nodes.splitRightMasterGain.gain, targets.splitRightMaster);
	nodes.delay.delayTime.setValueAtTime(
		headDelaySeconds(mixerState.headphones.head_delay_ms),
		nodes.level.context.currentTime
	);
}

/** CUEOUT-13 / #11257: booth level lives on mixer.booth; graph gain honors signal_mode. */
export function setBoothLevel(value: number): void {
	_assertUnit('booth level', value);
	mixerState.booth.level = value;
	_applyAudibleBoothGain();
}

export function setBoothSignalMode(mode: BoothSignalMode): void {
	assertBoothSignalMode(mode);
	mixerState.booth.signal_mode = mode;
	_applyAudibleBoothGain();
}

/** Re-run after MASTER fader moves when `signal_mode` is `follows_master`. */
export function reapplyBoothGainFromMaster(): void {
	_applyAudibleBoothGain();
}

function _applyAudibleBoothGain(): void {
	const nodes = _headphoneNodes;
	if (nodes !== null) _setMonitorParam(nodes, nodes.boothGain.gain, effectiveBoothGain());
}

export function setHeadDelayMs(value: unknown): void {
	assertHeadDelayMs(value);
	mixerState.headphones.head_delay_ms = value;
	persistMixerConfig({ head_delay_ms: value });
	applyHeadphoneMix();
}

/**
 * CUEOUT-14: move both delays in state and on the graph WITHOUT persisting.
 * Calibration applies its plan through this while it verifies, so a reload or
 * crash mid-verification boots with the last saved delays, never an unverified
 * one. Only a verified result goes through the persisting setters.
 */
export function applyUnsavedAlignmentDelays(delays: {
	head_delay_ms: unknown;
	master_delay_ms: unknown;
}): void {
	assertHeadDelayMs(delays.head_delay_ms);
	assertMasterDelayMs(delays.master_delay_ms);
	mixerState.headphones.head_delay_ms = delays.head_delay_ms;
	mixerState.headphones.master_delay_ms = delays.master_delay_ms;
	applyHeadphoneMix();
	_applyMasterDelay();
}

/** CUEOUT-14: the room delay line. ONE DelayNode, created here (so the
 * engine keeps no `createDelay` of its own) and inserted by `_ensureGraph`
 * as the LAST node before `ctx.destination`, after `_masterMuteGain`. The
 * monitor tap (`masterGain -> masterMonitor`) is upstream, so the phones
 * never pay it. Seeded from the persisted value so a reload plays the room
 * where it was left. */
const MASTER_DELAY_LINE_S = 2;
let _masterDelayNode: DelayNode | null = null;

function _applyMasterDelay(): void {
	const seconds = masterDelaySeconds(mixerState.headphones.master_delay_ms);
	const node = _masterDelayNode;
	if (node !== null) {
		node.delayTime.setValueAtTime(seconds, node.context.currentTime);
	}
	const boothDelay = _headphoneNodes?.boothDelay;
	if (boothDelay !== undefined) {
		boothDelay.delayTime.setValueAtTime(seconds, boothDelay.context.currentTime);
	}
}

export function createMasterDelayNode(context: AudioContext): DelayNode {
	const node = context.createDelay(MASTER_DELAY_LINE_S);
	node.delayTime.value = masterDelaySeconds(mixerState.headphones.master_delay_ms);
	_masterDelayNode = node;
	return node;
}

/** The room delay line's input: the verification chirp enters here, after master mute. */
export function masterDelayNode(): DelayNode | null {
	return _masterDelayNode;
}

export function setMasterDelayMs(value: unknown): void {
	assertMasterDelayMs(value);
	mixerState.headphones.master_delay_ms = value;
	persistMixerConfig({ master_delay_ms: value });
	_applyMasterDelay();
}

/** Switch how the last measured offset is split, and re-apply it from the
 * persisted `last_calibration` so no re-measurement is needed. */
export function setAlignmentMode(mode: unknown): void {
	assertHeadphoneAlignmentMode(mode);
	mixerState.headphones.alignment_mode = mode;
	persistMixerConfig({ alignment_mode: mode });
	const last = loadMixerConfig().last_calibration;
	if (last === null) return;
	const plan = deriveAlignment(mode, last.cue_latency_ms - last.master_latency_ms);
	setHeadDelayMs(plan.head_delay_ms);
	setMasterDelayMs(plan.master_delay_ms);
}

type HeadphonesStateWithLiveness = (typeof mixerState)['headphones'] & {
	liveness_verdict: LivenessVerdict;
	liveness_snapshot: HeadphoneOutputSnapshot | null;
};

function _headphonesWithLiveness(): HeadphonesStateWithLiveness {
	return mixerState.headphones as HeadphonesStateWithLiveness;
}

function _publishHeadphoneLiveness(snapshot: HeadphoneOutputSnapshot): void {
	const hp = _headphonesWithLiveness();
	hp.liveness_verdict = snapshot.verdict;
	hp.liveness_snapshot = snapshot;
}

/** UI copy for a live headphone liveness verdict (distinct from the static BT caveat). */
export function headphoneLivenessAlertText(verdict: LivenessVerdict | undefined): string | null {
	if (verdict === 'stalled' || verdict === 'dead') {
		return 'Headphone output not producing sound';
	}
	if (verdict === 'dead-escalated') {
		return 'Headphone output not producing sound - re-select the device or reload';
	}
	return null;
}

/** Headphone cluster alert line from the serialized headphone read model. */
export function headphoneLivenessAlertForState(
	state: import('$lib/rb/mixer-types').HeadphoneState
): string | null {
	return headphoneLivenessAlertText(state.liveness_verdict);
}

/** Case-insensitive label match for Bluetooth-class monitor devices. */
export function monitorLabelIsBluetooth(label: string): boolean {
	if (label === '') return false;
	const lower = label.toLowerCase();
	if (lower.includes('bluetooth')) return true;
	if (lower.includes('airpods')) return true;
	if (lower.includes('a2dp')) return true;
	if (/\bhfp\b/i.test(label)) return true;
	return false;
}

/** Standing two_outputs warning copy, or null outside that mode. */
export function twoOutputsWarning(args: {
	outputMode: unknown;
	selectedLabel: string | null;
}): string | null {
	assertHeadphoneOutputMode(args.outputMode);
	if (args.outputMode !== 'two_outputs') return null;
	const parts = [
		'Two independently clocked devices drift (about 6 ms/min at 100 ppm).',
		'Bluetooth as the monitor leg is for auditioning, not beatmatching.'
	];
	if (args.selectedLabel !== null && monitorLabelIsBluetooth(args.selectedLabel)) {
		parts.push('Selected monitor looks like Bluetooth.');
	}
	return parts.join(' ');
}

/** Sample-accurate lag for a static DelayNode delayTime (loopback acceptance
 * helper). `bus` picks the contract the delay is checked against: the cue
 * monitor line (0..500) or the CUEOUT-14 room line (0..1500). */
export function clickTrainLagMs(opts: {
	delayMs: number;
	sampleRate: number;
	bufferSize: number;
	clickPeriodMs: number;
	clickCount: number;
	bus?: CueAlignBus;
}): number {
	const { delayMs, sampleRate, clickPeriodMs, clickCount } = opts;
	const delaySeconds =
		(opts.bus ?? 'cue') === 'master' ? masterDelaySeconds(delayMs) : headDelaySeconds(delayMs);
	const delaySamples = Math.round(delaySeconds * sampleRate);
	const periodSamples = Math.round((clickPeriodMs / 1000) * sampleRate);
	const totalSamples = delaySamples + periodSamples * (clickCount - 1) + 1;
	const undelayed = new Float32Array(totalSamples);
	const delayed = new Float32Array(totalSamples + delaySamples);
	for (let i = 0; i < clickCount; i += 1) {
		undelayed[i * periodSamples] = 1;
		delayed[i * periodSamples + delaySamples] = 1;
	}
	let undelayedPeak = -1;
	let delayedPeak = -1;
	for (let i = 0; i < undelayed.length; i += 1) {
		if (undelayed[i] > 0 && undelayedPeak === -1) undelayedPeak = i;
	}
	for (let i = 0; i < delayed.length; i += 1) {
		if (delayed[i] > 0 && delayedPeak === -1) delayedPeak = i;
	}
	if (undelayedPeak === -1 || delayedPeak === -1) {
		throw new Error('click train did not produce detectable peaks');
	}
	return ((delayedPeak - undelayedPeak) / sampleRate) * 1000;
}

/** P0: the MAIN speaker line cannot be interrupted. Unplug, dead battery,
 * power-back-on, OS-default change, or devicechange of CUE never re-calls
 * AudioContext.setSinkId on a still-present pinned MASTER. The planner itself
 * lives in headphones-sink-plan.ts and is re-exported here. */
export {
	sinkSelectIsNoop,
	cueOutputChangePlan,
	pinnedSinkReapplyPlan
} from './headphones-sink-plan';
export type { PinnedSinkReapplyPlan } from './headphones-sink-plan';


export type HeadphoneAcquisitionKind = 'chooser' | 'unlock_and_enumerate' | 'unsupported';

/** Chrome often has setSinkId + enumerateDevices but no selectAudioOutput.
 * In that case I/O unlocks output labels via a short-lived getUserMedia
 * (built-in mic preferred so a Bluetooth headset is not flipped to HFP).
 * A present `selectAudioOutput` that then rejects NotSupportedError is
 * handled at the call site (CUEOUT-4988), not here: this probe only sees
 * whether the function exists. */
export function headphoneAcquisitionKind(caps: {
	enumerateDevices: boolean;
	setSinkId: boolean;
	selectAudioOutput: boolean;
}): HeadphoneAcquisitionKind {
	if (
		typeof caps.enumerateDevices !== 'boolean' ||
		typeof caps.setSinkId !== 'boolean' ||
		typeof caps.selectAudioOutput !== 'boolean'
	) {
		throw new TypeError('headphone acquisition caps must be booleans');
	}
	if (!caps.enumerateDevices || !caps.setSinkId) return 'unsupported';
	if (caps.selectAudioOutput) return 'chooser';
	return 'unlock_and_enumerate';
}

export type MicUnlockDecision = 'already_unlocked' | 'ask' | 'declined';

/** Whether pressing I/O should touch the microphone at all.
 *
 * The browser hides output device NAMES until a page has held some media
 * permission, so the labels are a consequence of the permission rather than
 * the point of it. That means the mic is only ever a means, and it is never
 * worth opening when it cannot help:
 *
 * - `granted`: the labels are already readable. Opening a stream would buy
 *   nothing and costs a recording indicator, plus the risk of collapsing a
 *   Bluetooth headset to its handsfree profile.
 * - `denied`: the operator has said no. Asking again is refused by the
 *   browser anyway, so the only honest move is to skip it and say what the
 *   consequence is.
 * - anything else (`prompt`, or no Permissions API to ask): the operator just
 *   pressed I/O, which is the consent, so ask.
 */
export function micUnlockDecision(permission: unknown): MicUnlockDecision {
	if (permission !== null && permission !== undefined && typeof permission !== 'string') {
		throw new TypeError('microphone permission state must be a string, null or undefined');
	}
	if (permission === 'granted') return 'already_unlocked';
	if (permission === 'denied') return 'declined';
	return 'ask';
}

/**
 * IOPIN-14: `micUnlockDecision`, corrected by what the listing actually shows.
 *
 * `granted` is the Permissions API's claim that names are readable. When the
 * listing just read is still withheld, the claim did not hold for this
 * document (observed Thu 1 Oct 2026 in Chromium 149: `granted`, and
 * enumerateDevices still returned its empty placeholders), and skipping the
 * stream would leave the operator pressing a grant button that does nothing.
 * The operator pressed that button, which is the consent, so ask.
 */
export function labelUnlockDecision(
	permission: unknown,
	namesWithheld: boolean
): MicUnlockDecision {
	if (typeof namesWithheld !== 'boolean') throw new TypeError('namesWithheld must be a boolean');
	const decision = micUnlockDecision(permission);
	if (decision === 'already_unlocked' && namesWithheld) return 'ask';
	return decision;
}

/** What the operator is told when they have declined the microphone. It is not
 * a failure: two-output cue still works for any device they have already
 * picked, and practice and split-cable never needed a device at all. Names the
 * PERMISSION rather than the microphone, because the microphone is not off:
 * the page's access to it is, which is the thing the operator can change. */
export const MIC_DECLINED_NOTICE =
	'Microphone permission is off, so the browser hides audio device names. Device picking needs ' +
	'it once; practice and SPLIT do not need it at all.';

/** What the operator is told when the machine has NO microphone at all. Not a
 * refusal and not a failure: there is nothing to grant, so opening a stream
 * could never have unlocked the names, and there is no action that would
 * change that. Same supported state as a declined microphone, with the thing
 * that is absent named, because a pane that says only "acquisition failed"
 * sends the operator looking for a fault on a machine that has none. */
export const MIC_ABSENT_NOTICE =
	'Microphone unavailable, so the browser hides audio device names. Device picking needs one ' +
	'once; practice and SPLIT do not need it at all.';

/** True when a getUserMedia rejection means the machine HAS no such device,
 * as opposed to refusing to open one it has. The two DOMException names are
 * the current one and the legacy alias browsers still emit; any other
 * rejection is a real failure and must keep travelling. */
export function microphoneIsMissing(error: unknown): boolean {
	if (typeof error !== 'object' || error === null) return false;
	const name = (error as { name?: unknown }).name;
	return name === 'NotFoundError' || name === 'DevicesNotFoundError';
}

/** True when the browser refused or cancelled an I/O prompt, as opposed to
 * a missing device or a failed sink bind. Walks `cause` so a wrapped
 * `_headphoneError` still classifies as the original DOMException. */
export function headphonePromptDenied(error: unknown): boolean {
	for (const name of _domExceptionNames(error)) {
		if (name === 'NotAllowedError' || name === 'AbortError' || name === 'SecurityError') {
			return true;
		}
	}
	return false;
}

function _domExceptionNames(error: unknown, seen: Set<unknown> = new Set()): Set<string> {
	const names = new Set<string>();
	if (typeof error !== 'object' || error === null || seen.has(error)) return names;
	seen.add(error);
	const name = (error as { name?: unknown }).name;
	if (typeof name === 'string' && name !== '') names.add(name);
	const cause = (error as { cause?: unknown }).cause;
	if (cause !== undefined) {
		for (const nested of _domExceptionNames(cause, seen)) names.add(nested);
	}
	return names;
}

/** What the operator is told when they cancel Chrome's output chooser.
 * Not a failure: they closed the picker, and practice / SPLIT never needed it. */
export const CHOOSER_CANCELLED_NOTICE =
	'Audio output picker was cancelled. Unlabelled sinks stay selectable; practice and SPLIT ' +
	'do not need a named device.';

/** What the operator is told when `selectAudioOutput` is blocked (gesture lost
 * or the page is not allowed to ask). Distinct from the microphone notice
 * because this prompt is not the mic. */
export const OUTPUT_PROMPT_REFUSED_NOTICE =
	'The browser blocked the audio output picker. Unlabelled sinks stay selectable; practice ' +
	'and SPLIT do not need a named device.';

function _acceptPromptDenied(generation: number, error: unknown, notice: string): void {
	_assertCurrentHeadphoneOperation(generation, null);
	mixerState.headphones.error = notice;
	_recordHeadphoneDiagnostic('headphone_output_acquisition_denied', error, 'warn');
}

/** Branches on the prompt first: a mic AbortError is a dismissed getUserMedia
 * prompt, so it gets the mic notice, never the output-picker one. Only the
 * chooser separates a cancel (AbortError) from a block (NotAllowedError). */
function _promptDeniedNotice(error: unknown, source: 'chooser' | 'mic'): string {
	switch (source) {
		case 'mic':
			return MIC_DECLINED_NOTICE;
		case 'chooser':
			return _domExceptionNames(error).has('AbortError')
				? CHOOSER_CANCELLED_NOTICE
				: OUTPUT_PROMPT_REFUSED_NOTICE;
		default: {
			const _exhaustive: never = source;
			throw new Error(`Unhandled prompt source: ${String(_exhaustive)}`);
		}
	}
}

/** True when `selectAudioOutput` exists as a function but the runtime cannot
 * actually run the chooser. Chromium has been observed exposing the method and
 * still rejecting with DOMException `NotSupportedError` / message
 * `"Not supported"` (Sentry OPEN-DJ-BE-73). That is the same capability as
 * "no chooser", so I/O must fall through to enumerate-and-unlock instead of
 * toasting a fault. Operator cancel (`AbortError`) and permission refusal
 * are not this case. */
function audioOutputChooserIsUnsupported(error: unknown): boolean {
	if (typeof error !== 'object' || error === null) return false;
	const name = (error as { name?: unknown }).name;
	if (name === 'NotSupportedError') return true;
	const message = (error as { message?: unknown }).message;
	return typeof message === 'string' && /^not supported$/i.test(message.trim());
}

export function outputLooksLikeHeadphones(label: string): boolean {
	if (typeof label !== 'string') throw new TypeError('output label must be a string');
	return /headphone|headset|airpods|bluetooth/i.test(label);
}

/** After I/O unlock, pick a sole HEADPHONE CUE when nothing is selected yet.
 * Named tier: Bluetooth-token or headphone-looking labels. Leftover tier: any
 * other eligible output. A sole Scarlett / interface with no headphone token
 * is intentionally auto-selected so unlabeled Bluetooth names (WH-1000XM5,
 * a friend's over-ears) still land on CUE. */
export function cueOutputAutoSelectCandidate(
	outputs: readonly HeadphoneOutput[],
	selectedCueId: string | null
): string | null {
	if (selectedCueId !== null || outputs.length === 0) return null;
	const eligible = outputs.filter((output) => {
		if (output.id === '') return false;
		if (output.id === SYSTEM_DEFAULT_OUTPUT_ID) return false;
		if (output.label === SYSTEM_DEFAULT_OUTPUT_LABEL) return false;
		if (output.label === EXTERNAL_HEADPHONES_JACK_LABEL) return false;
		if (outputLooksLikeSpeakers(output.label)) return false;
		return true;
	});
	const named = eligible.filter(
		(output) => monitorLabelIsBluetooth(output.label) || outputLooksLikeHeadphones(output.label)
	);
	if (named.length === 1) return named[0].id;
	if (named.length > 1) return null;
	const leftover = eligible.filter(
		(output) => !monitorLabelIsBluetooth(output.label) && !outputLooksLikeHeadphones(output.label)
	);
	if (leftover.length === 1) return leftover[0].id;
	return null;
}

export function outputLooksLikeSpeakers(label: string): boolean {
	if (typeof label !== 'string') throw new TypeError('output label must be a string');
	return /speaker|built-in output|macbook/i.test(label) && !outputLooksLikeHeadphones(label);
}

export function inputLooksLikeHandsfree(label: string): boolean {
	if (typeof label !== 'string') throw new TypeError('input label must be a string');
	return /headphone|headset|hands-?free|airpods|bluetooth|\bhfp\b/i.test(label);
}

export const HANDSFREE_INPUT_NOTICE =
	'This AUDIO IN is a headset or Bluetooth hands-free mic. Choose a built-in or wired mic instead to keep Bluetooth audio quality.';

/** Transports a label guess must never auto-pick as the room: a virtual
 * device (BlackHole, a loopback) plays to nothing, and a display may have no
 * speakers. The operator can still choose either explicitly. */
const _AUTO_PICK_EXCLUDED_TRANSPORTS: ReadonlySet<string> = new Set(['virtual', 'display']);

export function preferredMasterOutputDeviceId(
	outputs: readonly HeadphoneOutput[],
	excludeId: string | null
): string | null {
	if (excludeId !== null && typeof excludeId !== 'string') {
		throw new TypeError('excluded master output id must be a string or null');
	}
	// CUEOUT-26: never the jack-muted speakers, and never the excluded (cue)
	// device under another name: the speaker/jack pair is one physical output.
	const candidates = outputs.filter(
		(output) =>
			output.id.trim() !== '' &&
			!outputCannotSound(outputs, output.id) &&
			// AIRPLAY-MAIN-01: a 2 s late room is the operator's choice, never a guess.
			!outputIsWirelessDelayed(output) &&
			(excludeId === null || !sameOutputDevice(outputs, output.id, excludeId))
	);
	const speakers = candidates.find((output) => outputLooksLikeSpeakers(output.label));
	if (speakers !== undefined) return speakers.id;
	const notPhones = candidates.find(
		(output) =>
			!outputLooksLikeHeadphones(output.label) &&
			(output.transport == null || !_AUTO_PICK_EXCLUDED_TRANSPORTS.has(output.transport))
	);
	return notPhones?.id ?? null;
}

export type DualSinkAssignment = {
	masterId: string | null;
	cueId: string | null;
	boothId: string | null;
	autoPinnedMaster: boolean;
	/** AUDFID-01: MAIN and CUE would be one physical output. The CUE is refused
	 * (`cueId` is null) and this says why; split cue is never entered for the
	 * operator, it is only ever their own `output_mode` choice. */
	cueRefusal?: string;
	/** CUEOUT-13: a BOOTH pick may not share the physical MAIN or CUE sink. */
	boothRefusal?: string;
};

/** AUDFID-01: why a CUE cannot share MAIN's output. Names the explicit fix. */
export function sameDeviceCueRefusalText(label: string, rejectedRole: 'CUE' | 'MAIN' = 'CUE'): string {
	return (
		`MAIN and CUE are the same output (${label}), so ${rejectedRole} was not routed there. ` +
		`Pick another ${rejectedRole} device, or choose Split cue (MAIN left / CUE right) yourself in the I/O panel.`
	);
}

export function sameDeviceBoothRefusalText(role: 'MAIN' | 'HEADPHONE CUE', label: string): string {
	return `BOOTH and ${role} are the same output (${label}), so BOOTH was not routed there. Pick another BOOTH device.`;
}

export function dualSinkAssignment(args: {
	outputs: readonly HeadphoneOutput[];
	selectedCueId: string | null;
	selectedMasterId: string | null;
	selectedBoothId?: string | null;
	/** CUEOUT-22: where the room already plays (the macOS default output in
	 * the Mac app). AUDFID-01: only ever used to see that a CUE would land on
	 * the room's own output; MAIN is never auto-pinned to it (no hidden
	 * default: an unpinned MAIN keeps following the system output). */
	currentRoomId?: string | null | undefined;
}): DualSinkAssignment {
	if (args.selectedCueId !== null && typeof args.selectedCueId !== 'string') {
		throw new TypeError('selected cue output id must be a string or null');
	}
	if (args.selectedMasterId !== null && typeof args.selectedMasterId !== 'string') {
		throw new TypeError('selected master output id must be a string or null');
	}
	if (
		args.selectedBoothId !== undefined &&
		args.selectedBoothId !== null &&
		typeof args.selectedBoothId !== 'string'
	) {
		throw new TypeError('selected booth output id must be a string or null');
	}
	const present = (id: string | null | undefined): id is string =>
		id !== undefined && id !== null && args.outputs.some((output) => output.id === id);
	const cueId = present(args.selectedCueId) ? args.selectedCueId : null;
	const labelOf = (id: string): string =>
		args.outputs.find((output) => output.id === id)?.label ?? id;
	const selectedBoothId = present(args.selectedBoothId) ? args.selectedBoothId : null;
	const withBooth = (
		base: Omit<DualSinkAssignment, 'boothId' | 'boothRefusal'>
	): DualSinkAssignment => {
		if (selectedBoothId === null) return { ...base, boothId: null };
		if (base.masterId !== null && sameOutputDevice(args.outputs, base.masterId, selectedBoothId)) {
			return {
				...base,
				boothId: null,
				boothRefusal: sameDeviceBoothRefusalText('MAIN', labelOf(selectedBoothId))
			};
		}
		if (base.cueId !== null && sameOutputDevice(args.outputs, base.cueId, selectedBoothId)) {
			return {
				...base,
				boothId: null,
				boothRefusal: sameDeviceBoothRefusalText('HEADPHONE CUE', labelOf(selectedBoothId))
			};
		}
		return { ...base, boothId: selectedBoothId };
	};
	const refuseCue = (masterId: string | null, sharedId: string): DualSinkAssignment =>
		withBooth({
			masterId,
			cueId: null,
			autoPinnedMaster: false,
			cueRefusal: sameDeviceCueRefusalText(labelOf(sharedId))
		});
	// CUEOUT-26: a MAIN the headphone jack has muted is no MAIN.
	const usableMaster =
		present(args.selectedMasterId) && !outputCannotSound(args.outputs, args.selectedMasterId)
			? args.selectedMasterId
			: null;
	// MAIN on the CUE device is not two outputs: the room would get nothing
	// while every probe reads healthy (silver, Mon 5 Oct 2026). AUDFID-01: nor
	// is it an automatic split (Tue 3 Nov 2026 the master went mono, left only).
	if (
		cueId !== null &&
		usableMaster !== null &&
		sameOutputDevice(args.outputs, usableMaster, cueId)
	) {
		return refuseCue(usableMaster, cueId);
	}
	const roomKnown = args.currentRoomId !== undefined;
	if (roomKnown) {
		// The Mac app: MAIN is never auto-pinned. An unpinned MAIN plays where
		// the room already is, so a CUE on that same output is refused.
		const room = present(args.currentRoomId) ? args.currentRoomId : null;
		if (
			cueId !== null &&
			usableMaster === null &&
			room !== null &&
			sameOutputDevice(args.outputs, room, cueId)
		) {
			return refuseCue(null, cueId);
		}
		return withBooth({ masterId: usableMaster, cueId, autoPinnedMaster: false });
	}
	// A browser cannot see where the room plays: CUEOUT-09's speaker guess.
	if (cueId !== null && usableMaster === null) {
		const preferred = preferredMasterOutputDeviceId(args.outputs, cueId);
		if (preferred !== null)
			return withBooth({ masterId: preferred, cueId, autoPinnedMaster: true });
		// No other output can sound (a MacBook with wired headphones in its jack).
		return refuseCue(null, cueId);
	}
	if (usableMaster === null) {
		const speakers = preferredMasterOutputDeviceId(args.outputs, cueId);
		if (speakers !== null && outputLooksLikeSpeakers(labelOf(speakers))) {
			return withBooth({ masterId: speakers, cueId, autoPinnedMaster: true });
		}
	}
	return withBooth({ masterId: usableMaster, cueId, autoPinnedMaster: false });
}

/** AUDFID-01: whether a remembered CUE may be passed to `pinnedSinkReapplyPlan`
 * for restore. Revalidates against MAIN/room whenever live CUE is null so a
 * prior same-device refusal cannot be reapplied after `selected_output_device_id`
 * is already null. */
export function rememberedCueIdForRestore(args: {
	outputs: readonly HeadphoneOutput[];
	rememberedCueId: string | null;
	liveCueId: string | null;
	liveCueAssignment: DualSinkAssignment;
	selectedMasterId: string | null;
	currentRoomId?: string | null | undefined;
}): string | null {
	if (args.rememberedCueId === null) return null;
	if (args.liveCueAssignment.cueRefusal !== undefined) return null;
	if (args.liveCueId !== null) return args.rememberedCueId;

	const rememberedCheck = dualSinkAssignment({
		outputs: args.outputs,
		selectedCueId: args.rememberedCueId,
		selectedMasterId: args.selectedMasterId,
		currentRoomId: args.currentRoomId
	});
	if (rememberedCheck.cueRefusal !== undefined) return null;
	return args.rememberedCueId;
}

/** `unknown` rather than a `{ setSinkId?: unknown }` shape: the real
 * `AudioContext`/`HTMLMediaElement` types in this project's DOM lib do not
 * declare the experimental `setSinkId`, so a structurally-typed parameter
 * makes every real caller a TS "weak type" mismatch (zero declared overlap).
 * `unknown` sidesteps that at the boundary; the runtime check is unchanged. */
export function audioContextSinkIdIsSupported(context: unknown): boolean {
	return (
		typeof context === 'object' &&
		context !== null &&
		typeof (context as { setSinkId?: unknown }).setSinkId === 'function'
	);
}

export function preferredAudioInputDeviceId(
	devices: readonly Pick<MediaDeviceInfo, 'kind' | 'deviceId' | 'label'>[]
): string | null {
	const inputs = devices.filter(
		(device) => device.kind === 'audioinput' && device.deviceId.trim() !== ''
	);
	const safe = inputs.filter((device) => !inputLooksLikeHandsfree(device.label));
	const builtIn = safe.find((device) => /macbook|built-in|internal microphone/i.test(device.label));
	if (builtIn !== undefined) return builtIn.deviceId;
	const named = safe.find((device) => device.label.trim() !== '' && device.deviceId !== 'default');
	if (named !== undefined) return named.deviceId;
	const namedDefault = safe.find((device) => device.deviceId === 'default');
	if (namedDefault !== undefined) return namedDefault.deviceId;
	return safe[0]?.deviceId ?? null;
}

export function unlockAudioInputConstraints(
	devices: readonly Pick<MediaDeviceInfo, 'kind' | 'deviceId' | 'label'>[],
	selectedInputDeviceId: string | null
): MediaTrackConstraints {
	const preferred = preferredAudioInputDeviceId(devices);
	const selected =
		selectedInputDeviceId !== null &&
		devices.some(
			(device) =>
				device.kind === 'audioinput' &&
				device.deviceId === selectedInputDeviceId &&
				!inputLooksLikeHandsfree(device.label)
		)
			? selectedInputDeviceId
			: null;
	const audio: MediaTrackConstraints = {
		echoCancellation: false,
		noiseSuppression: false,
		autoGainControl: false
	};
	// The operator's pick is `exact`: Chromium treats `ideal` as a hint and
	// opens the system default mic instead. The automatic fallback stays a hint.
	if (selected !== null) audio.deviceId = { exact: selected };
	else if (preferred !== null) audio.deviceId = { ideal: preferred };
	return audio;
}

function _probeAcquisitionKind(): HeadphoneAcquisitionKind {
	const enumerateDevices =
		typeof navigator !== 'undefined' &&
		navigator.mediaDevices !== undefined &&
		typeof navigator.mediaDevices.enumerateDevices === 'function';
	const setSinkId =
		typeof AudioContext !== 'undefined' && audioContextSinkIdIsSupported(AudioContext.prototype);
	const selectAudioOutput =
		typeof navigator !== 'undefined' &&
		navigator.mediaDevices !== undefined &&
		typeof (navigator.mediaDevices as Partial<_OutputSelectableMediaDevices>).selectAudioOutput ===
			'function';
	return headphoneAcquisitionKind({ enumerateDevices, setSinkId, selectAudioOutput });
}

/** AUDFID-01: why `output_mode` changed. Only `operator` may enter split cue;
 * a rollback may only restore a split the operator chose. */
export type OutputModeChangeReason =
	'operator' | 'device_change' | 'cue_pick' | 'cue_pick_rollback';

/** AUDFID-01: the one writer of `output_mode`. Split cue is only ever the
 * operator's own choice (Tue 3 Nov 2026 the master silently went split_cable,
 * mono and left only, after a refused pick), and every change is logged with
 * its reason (AUDFID-03). */
let _operatorChoseSplit = false;
/** AUDFID-03: split cue on MAIN is the operator's own choice right now. */
export function splitCueChosenByOperator(): boolean {
	return _operatorChoseSplit && mixerState.headphones.output_mode === 'split_cable';
}
function _setOutputMode(mode: HeadphoneOutputMode, reason: OutputModeChangeReason): void {
	const from = mixerState.headphones.output_mode;
	if (reason === 'operator') _operatorChoseSplit = mode === 'split_cable';
	if (mode === 'split_cable' && !_operatorChoseSplit) {
		throw new Error(
			`split cue is only entered by the operator's own choice; refused a ${reason} switch from ${from}`
		);
	}
	if (from === mode) return;
	mixerState.headphones.output_mode = mode;
	recordPerfEvent('output-mode-change', `output_mode ${from} -> ${mode} (reason ${reason})`, null, 'info');
}

export function setHeadphoneOutputMode(mode: unknown): void {
	assertHeadphoneOutputMode(mode);
	const previousMode = mixerState.headphones.output_mode;
	const refusalRevision = _routingRefusalRevision;
	if (mode !== 'two_outputs') {
		_clearHeadphoneSelection();
	}
	// The operator picked this mode; it is no longer CUEOUT-26's automatic split.
	mixerState.headphones.split_reason = null;
	_setOutputMode(mode, 'operator');
	if (previousMode !== mode && mode !== 'two_outputs') _clearOutputRoutingRefusal(refusalRevision);
	_clearResolvedRoutingRefusals();
	applyHeadphoneMix();
}

/** Activate the same CUE/MASTER/LEVEL monitor blend for a discrete 3/4 output
 * pair. Wiring stays in the engine; this function only makes its gains live. */
export function setMultichannelMonitorActive(active: boolean): void {
	_multichannelMonitorActive = active;
	applyHeadphoneMix();
}

/** Insert the practice equal-power pair between master and mute so cue and
 * master share one destination clock. Does not create a second sink. */
export function wirePracticeBlendIntoMasterPath(
	masterGain: AudioNode,
	muteGain: GainNode,
	nodes: HeadphoneNodes
): void {
	masterGain.connect(nodes.practiceMasterMix);
	nodes.practiceMasterMix.connect(muteGain);
	nodes.cueSum.connect(nodes.practiceCueMix);
	nodes.practiceCueMix.connect(muteGain);
}

/** Split-cable path: mono master on L, mono cue (plus MIX master) on R of the main output. */
export function wireSplitCableIntoMasterPath(
	masterGain: GainNode,
	muteGain: GainNode,
	nodes: HeadphoneNodes
): void {
	masterGain.connect(nodes.masterSplitter);
	nodes.masterSplitter.connect(nodes.masterLeftHalf, 0, 0);
	nodes.masterSplitter.connect(nodes.masterRightHalf, 1, 0);
	nodes.masterLeftHalf.connect(nodes.masterMono);
	nodes.masterRightHalf.connect(nodes.masterMono);
	nodes.masterMono.connect(nodes.splitLeftGain);
	nodes.splitLeftGain.connect(nodes.splitMerger, 0, 0);
	nodes.masterMono.connect(nodes.splitRightMasterGain);
	nodes.splitRightMasterGain.connect(nodes.splitMerger, 0, 1);
	nodes.cueSum.connect(nodes.cueSplitter);
	nodes.cueSplitter.connect(nodes.cueLeftHalf, 0, 0);
	nodes.cueSplitter.connect(nodes.cueRightHalf, 1, 0);
	nodes.cueLeftHalf.connect(nodes.cueMono);
	nodes.cueRightHalf.connect(nodes.cueMono);
	nodes.cueMono.connect(nodes.splitRightCueGain);
	nodes.splitRightCueGain.connect(nodes.splitMerger, 0, 1);
	nodes.splitMerger.connect(muteGain);
}

const HEADPHONE_DIAGNOSTIC_WINDOW_MS = 60_000;
let _lastHeadphoneDiagnosticAt = -Infinity;

function _safeErrorClass(error: unknown): string {
	const candidate = error instanceof Error ? error.name : typeof error;
	return /^[A-Za-z0-9_.-]{1,64}$/.test(candidate) ? candidate : 'unknown';
}

/** One bounded, privacy-safe record for repeated audio-route failures.  Keep
 * device ids, browser messages and media paths out: those may be present in a
 * DOMException and are not needed to diagnose topology. */
function _recordHeadphoneDiagnostic(
	operation: string,
	error: unknown,
	severity: 'warn' | 'error' = 'error'
): void {
	const now = Date.now();
	if (now - _lastHeadphoneDiagnosticAt < HEADPHONE_DIAGNOSTIC_WINDOW_MS) return;
	_lastHeadphoneDiagnosticAt = now;
	// The meters no longer sample on their own with the I/O panel closed.
	refreshHeadphoneSignals();
	const hp = mixerState.headphones;
	const fmt = (value: number | null) => (value === null ? 'na' : value.toFixed(3));
	recordPerfEvent(
		'headphone-diagnostic',
		[
			`operation=${operation.replace(/[^A-Za-z0-9_.-]/g, '_')}`,
			`error_class=${_safeErrorClass(error)}`,
			`mode=${hp.output_mode}`,
			`supported=${hp.supported}`,
			`cue_active=${hp.active}`,
			`master_route=${hp.routes.master.state}`,
			`cue_route=${hp.routes.cue.state}`,
			`master_rms=${fmt(hp.signals.master.rms)}`,
			`cue_rms=${fmt(hp.signals.cue.rms)}`,
			`input_rms=${fmt(hp.signals.input.rms)}`
		].join(' '),
		null,
		severity
	);
}

/** Calibration/session code uses this for failures that occur above a device
 * operation. It retains the same rate, privacy and deferred Sentry policy. */
export function recordHeadphoneFailureDiagnostic(operation: string, error: unknown): void {
	_recordHeadphoneDiagnostic(operation, error);
}

function _headphoneError(operation: string, error: unknown): Error {
	const message = _detail(error);
	mixerState.headphones.error = `${operation}: ${message}`;
	_recordHeadphoneDiagnostic(operation, error);
	return new Error(mixerState.headphones.error, { cause: error });
}

function _assertCurrentHeadphoneOperation(generation: number, nodes: HeadphoneNodes | null): void {
	assertHeadphoneOwnership(
		generation,
		_headphoneGeneration,
		nodes === null || nodes === _headphoneNodes
	);
}

/** CUEOUT-22: the installed Mac app's native cue output, created on first
 * use when the shell announced one. Null in Chrome and in any browser tab. */
let _nativeCueSink: NativeCueSinkClient | null = null;
/** The macOS default output at the last native listing: where the room plays. */
let _nativeRoomOutputId: string | null = null;
let _nativeEventsUnsubscribe: (() => void) | null = null;
/** Bumped by every dispose, so a client import still in flight across a
 * teardown never resurrects the sink the teardown just closed. */
let _nativeSinkEpoch = 0;

export function nativeCueSinkAvailable(): boolean {
	return nativeCueSinkConfig() !== null;
}

/** The live client, created on first use. Loaded lazily: the client and its
 * worker only matter in the Mac app, and a static import put them on the
 * initial load of "/" for every Chrome tab (library bundle budget). */
async function _nativeSink(): Promise<NativeCueSinkClient | null> {
	if (_nativeCueSink !== null && _nativeCueSink.disconnected === null) return _nativeCueSink;
	const config = nativeCueSinkConfig();
	if (config === null) return null;
	const epoch = _nativeSinkEpoch;
	const { NativeCueSinkClient } = await import('$lib/player/cue-native-sink-client');
	if (epoch !== _nativeSinkEpoch) return null;
	// A concurrent caller may have created the client while this one awaited.
	if (_nativeCueSink !== null && _nativeCueSink.disconnected === null) return _nativeCueSink;
	_nativeEventsUnsubscribe?.();
	_nativeCueSink?.dispose();
	const client = new NativeCueSinkClient(config);
	_nativeEventsUnsubscribe = client.onEvent(_onNativeCueEvent);
	_nativeCueSink = client;
	return client;
}

function _disposeNativeSink(): void {
	_nativeSinkEpoch += 1;
	_nativeEventsUnsubscribe?.();
	_nativeEventsUnsubscribe = null;
	_nativeCueSink?.dispose();
	_nativeCueSink = null;
	_nativeRoomOutputId = null;
}

function _onNativeCueEvent(event: NativeCueSinkEvent): void {
	switch (event.type) {
		case 'devices_changed':
			_onHeadphoneDeviceChange();
			return;
		case 'device_lost': {
			// The shell already stopped the device and never falls back to
			// another one, so the cue cannot land in the room. Say so; the
			// membership refresh that follows reconciles the selection and
			// restores the device if it comes back.
			_stopHeadphoneLiveness();
			mixerState.headphones.active = false;
			// The route a running Test validated is gone: it is cut, never answered as played.
			_outputMoveStarted();
			const message = 'headphone cue device disconnected; cue is off until it comes back';
			mixerState.headphones.error = message;
			recordPerfEvent('native-cue-device-lost', message, null, 'warn');
			pushToast(`NO HEADPHONE OUTPUT: ${message}`, 'error');
			_onHeadphoneDeviceChange();
			return;
		}
		case 'master_reasserted':
			// The shell put the macOS default back on the pinned MAIN. The page
			// did not call setMaster again, so record the pin here too.
			if (mixerState.headphones.selected_master_output_device_id !== null) {
				mixerState.headphones.routes.master = { state: 'selected', selected: true };
			}
			recordPerfEvent(
				'native-master-reasserted',
				`macOS moved the default output to ${event.from_uid ?? 'another device'}; MASTER was put back`,
				null,
				'info'
			);
			// Two default moves can leave the room `running` on a dead stream.
			_outputMoveStarted();
			if (_outputContext !== null) void _reopenCountedRoom(_outputContext);
			return;
		case 'master_pin_released': {
			// CUEOUT-26: the shell dropped a MAIN pin that could not sound or
			// that the system kept overriding. MAIN now follows the system
			// output; say why, then let a refresh re-plan (split cue when MAIN
			// and CUE are one output) instead of re-pinning the same device.
			mixerState.headphones.selected_master_output_device_id = null;
			mixerState.headphones.routes.master = { state: 'default', selected: false };
			// A MAIN pick or re-pin still in flight is retired, as a device change
			// that replaces MAIN does: it must not republish the released device.
			// Where MAIN lands is the system's call now, so nothing is known landed.
			_masterSelectSerial += 1;
			_masterRepinSerial += 1;
			_landedMasterSinkId = null;
			_outputMoveStarted();
			mixerState.headphones.error = event.message;
			recordPerfEvent(`native-master-pin-released-${event.reason}`, event.message, null, 'warn');
			pushToast(event.message, 'error');
			// The default already moved under the room, as on a reassert, and the
			// refresh below has no MAIN shown to correct: reopen it here, so a
			// room left `running` on a dead stream is reopened or refuses Tests.
			if (_outputContext !== null) void _reopenCountedRoom(_outputContext);
			_onHeadphoneDeviceChange();
			return;
		}
		case 'stats':
			return;
		case 'disconnected':
			// The shell drops its MAIN pin with the connection, so where MAIN
			// landed is no longer known: a Test fails closed until it is pinned again.
			_landedMasterSinkId = null;
			_outputMoveStarted();
			if (mixerState.headphones.active && _headphoneNodes?.nativeCue != null) {
				mixerState.headphones.active = false;
				mixerState.headphones.error = `headphone cue output stopped: ${event.reason}`;
				recordPerfEvent('native-cue-disconnected', event.reason, null, 'error');
			}
			return;
	}
}

/** Output listing and selection need `navigator.mediaDevices` in a browser;
 * the Mac app lists outputs natively and needs nothing from it. */
function _requireOutputSelectionApi(): void {
	if (nativeCueSinkAvailable()) {
		mixerState.headphones.supported = true;
		return;
	}
	requireHeadphoneDeviceApi();
}

export function requireHeadphoneDeviceApi(): MediaDevices {
	if (typeof navigator === 'undefined' || navigator.mediaDevices === undefined) {
		mixerState.headphones.supported = false;
		throw _headphoneError('headphone output unsupported', 'navigator.mediaDevices is unavailable');
	}
	if (typeof navigator.mediaDevices.enumerateDevices !== 'function') {
		mixerState.headphones.supported = false;
		throw _headphoneError('headphone output unsupported', 'enumerateDevices is unavailable');
	}
	mixerState.headphones.supported = true;
	return navigator.mediaDevices;
}

function _requireCueBridgeApi(mainContext: AudioContext): void {
	if (!audioContextSinkIdIsSupported(mainContext)) {
		throw _headphoneError(
			'headphone output unsupported',
			'AudioContext.setSinkId is unavailable; cue monitor needs a pinnable AudioContext. Use Chrome for two-device cue.'
		);
	}
	if (
		typeof AudioWorkletNode === 'undefined' ||
		typeof mainContext.audioWorklet?.addModule !== 'function'
	) {
		throw _headphoneError(
			'headphone output unsupported',
			'AudioWorkletNode is unavailable; cue monitor needs an AudioWorklet bridge. Use Chrome for two-device cue.'
		);
	}
}

function _requireCueSinkApi(
	context: AudioContext
): AudioContext & { setSinkId: (sinkId: string) => Promise<void> } {
	_requireCueBridgeApi(context);
	return _requireMasterSinkApi(context);
}

async function _applyCueSink(deviceId: string, nodes: HeadphoneNodes): Promise<void> {
	_outputMoveStarted();
	const native = nodes.nativeCue;
	if (native !== null) {
		const sampleRate = _outputContext?.sampleRate;
		if (sampleRate === undefined) throw new Error('cue bridge has no main context');
		// Counted as CUE work until the shell answers, even past the timeout: an
		// open landing after a newer pick, or after its own pick timed out and
		// rolled the menu back, puts the CUE off the menu and is corrected.
		_cuePicksInFlight += 1;
		let opened = false;
		const opening = native.open(deviceId, sampleRate).then(() => {
			nodes.cueDeviceId = deviceId;
			opened = true;
		});
		_settleCueWorkWhen(
			opening,
			_cueSelectSerial,
			_headphoneGeneration,
			() => opened && mixerState.headphones.selected_output_device_id !== deviceId
		);
		await withHeadphoneOperationTimeout('native cue open', opening);
		return;
	}
	const ctx = nodes.cueContext;
	if (ctx === null) {
		throw new Error('cue bridge is not initialized');
	}
	await applyCueSinkTransaction(_requireCueSinkApi(ctx), deviceId, nodes);
}

type _CueSinkContext = Pick<AudioContext, 'state' | 'resume' | 'suspend'> & {
	setSinkId: (sinkId: string) => Promise<void>;
};

/**
 * The id a browser `setSinkId` accepts for a picked output (CUEOUT-27).
 * `enumerateDevices` lists the system output as `"default"`, but Chrome only
 * resolves that pseudo-id once the page holds media permission: without it
 * `setSinkId("default")` rejects with NotFoundError "device default is not
 * found". The empty string is the spec's id for the user agent's default
 * output and needs no permission, so `"default"` is sent as `""`.
 */
export function browserSinkId(deviceId: string): string {
	return deviceId === 'default' ? '' : deviceId;
}

/**
 * CUEOUT-09: move the ONE shared cue context to `deviceId` as a transaction.
 * The context is live, so a half-applied change is audible: on any failure it
 * goes back to the device `holder` recorded. A setSinkId that timed out may
 * still land later, but calls on one context apply in order, so the restore
 * queued behind it wins. With nothing to restore to, or a restore that fails,
 * the context is suspended: silent beats playing on hardware the UI does not show.
 */
export async function applyCueSinkTransaction(
	ctx: _CueSinkContext,
	deviceId: string,
	holder: { cueDeviceId: string | null }
): Promise<void> {
	const previousId = holder.cueDeviceId;
	try {
		await withHeadphoneOperationTimeout('cue setSinkId', ctx.setSinkId(browserSinkId(deviceId)));
		holder.cueDeviceId = deviceId;
		if (ctx.state === 'suspended') {
			await withHeadphoneOperationTimeout('cue resume', ctx.resume());
		}
	} catch (error) {
		await _restoreCueSink(ctx, previousId, holder);
		throw error;
	}
}

async function _restoreCueSink(
	ctx: _CueSinkContext,
	previousId: string | null,
	holder: { cueDeviceId: string | null }
): Promise<void> {
	try {
		if (previousId === null) throw new Error('no previous cue device to restore');
		await withHeadphoneOperationTimeout(
			'cue restore setSinkId',
			ctx.setSinkId(browserSinkId(previousId))
		);
		holder.cueDeviceId = previousId;
	} catch (restoreError) {
		holder.cueDeviceId = null;
		const detail = _detail(restoreError);
		recordPerfEvent('cue-sink-restore-failed', `silencing cue: ${detail}`, null, 'error');
		await _suspendCueAsWork(ctx);
	}
}

/**
 * A bridge worklet threw, so its node outputs silence for good while the cue
 * context keeps running. Say so, and tear the bridge down: a dead bridge left
 * attached is what `_ensureCueBridge` would reuse, so re-selecting the output
 * could never recover. Returns the message it published.
 */
export async function failCueBridge(
	side: 'sender' | 'receiver',
	nodes: Pick<
		HeadphoneNodes,
		| 'bridgeSender'
		| 'bridgeReceiver'
		| 'bridgeInput'
		| 'cueContext'
		| 'cueDeviceId'
		| 'bridgeControl'
	> &
		Partial<Pick<HeadphoneNodes, 'nativeCue'>>
): Promise<string> {
	const message = `cue bridge ${side} worklet failed, so the headphones are silent; re-select the headphone output to rebuild it`;
	recordPerfEvent('cue-bridge-processor-error', message, null, 'error');
	pushToast(`NO HEADPHONE OUTPUT: ${message}`, 'error');
	mixerState.headphones.error = message;
	mixerState.headphones.active = false;
	_outputMoveStarted();
	// Zero the live monitor gains now: a rebuilt bridge must not start on the stale mix.
	applyHeadphoneMix();
	_stopHeadphoneLiveness();
	// The sender has no outputs; its only edge is the incoming one, so cut that or
	// the main graph keeps every dead worklet alive until route teardown.
	if (nodes.bridgeSender !== null) nodes.bridgeInput.disconnect(nodes.bridgeSender);
	nodes.bridgeSender?.disconnect();
	nodes.bridgeReceiver?.disconnect();
	const cueContext = nodes.cueContext;
	const native = nodes.nativeCue ?? null;
	nodes.nativeCue = null;
	nodes.bridgeSender = null;
	nodes.bridgeReceiver = null;
	nodes.bridgeControl = null;
	nodes.cueContext = null;
	nodes.cueDeviceId = null;
	_cueBridgeReady = null;
	if (cueContext !== null) await _closeCueContext(cueContext);
	if (native !== null) {
		native.detachPcm();
		await native.close().catch((closeError: unknown) => {
			const detail = _detail(closeError);
			recordPerfEvent('native-cue-close-failed', detail, null, 'warn');
		});
	}
	return message;
}

async function _closeCueContext(cueContext: AudioContext): Promise<void> {
	await cueContext.close().catch((closeError: unknown) => {
		const detail = _detail(closeError);
		recordPerfEvent('cue-bridge-context-close-failed', detail, null, 'warn');
	});
}

async function _ensureCueBridge(mainContext: AudioContext, nodes: HeadphoneNodes): Promise<void> {
	if (nodes.bridgeSender !== null && (nodes.cueContext !== null || nodes.nativeCue !== null))
		return;
	if (_cueBridgeReady !== null) {
		await _cueBridgeReady;
		return;
	}
	// Chrome never awaits here, so its start stays synchronous up to the cache below.
	const native = nativeCueSinkAvailable() ? await _nativeSink() : null;
	if (native !== null) {
		if (_cueBridgeReady !== null) {
			await _cueBridgeReady;
			return;
		}
		await _ensureNativeCueBridge(mainContext, nodes, native);
		return;
	}
	_requireCueBridgeApi(mainContext);
	// Declared first so the failure path can tell whether it is still the cached start.
	let ready: Promise<void> | null = null;
	ready = (async () => {
		const cueContext = new AudioContext({ sampleRate: mainContext.sampleRate });
		// Silent until `applyCueSinkTransaction` pins the headphone sink and resumes it:
		// a running context plays on the room default output in the meantime.
		await cueContext.suspend();
		let wired: CueBridgeWireResult;
		try {
			// On demand: the wiring and the worklet it names are only fetched once a cue
			// output is actually used, so neither is part of the initial load of "/".
			const { wireCueBridgeNodes } = await import('$lib/player/cue-bridge-wiring');
			wired = await wireCueBridgeNodes(mainContext, cueContext, {
				onUnderrun: () => {
					_bridgeUnderrunCount += 1;
				},
				onProcessorError: (side) => void failCueBridge(side, nodes)
			});
		} catch (error) {
			// Not cached: a failed start must not poison every later output selection,
			// and the half-built context must not outlive it.
			if (_cueBridgeReady === ready) _cueBridgeReady = null;
			await _closeCueContext(cueContext);
			throw error;
		}
		if (_headphoneNodes !== nodes) {
			// The route tore the graph down while this start was in flight. Publishing
			// onto the detached nodes would orphan a live AudioContext.
			wired.bridgeSender.disconnect();
			wired.bridgeReceiver.disconnect();
			await _closeCueContext(cueContext);
			throw new Error('cue bridge start finished after the headphone graph was disposed');
		}
		nodes.bridgeInput.connect(wired.bridgeSender);
		wired.bridgeReceiver.connect(cueContext.destination);
		nodes.bridgeSender = wired.bridgeSender;
		nodes.cueContext = cueContext;
		nodes.bridgeReceiver = wired.bridgeReceiver;
		nodes.bridgeControl = wired.bridgeControl;
	})();
	_cueBridgeReady = ready;
	await ready;
}

/** CUEOUT-13: a separate pinned context fed from the room-mix tap. */
async function _ensureBoothBridge(mainContext: AudioContext, nodes: HeadphoneNodes): Promise<void> {
	if (nodes.boothSender !== null && nodes.boothContext !== null) return;
	if (_boothBridgeReady !== null) {
		await _boothBridgeReady;
		return;
	}
	if (nativeCueSinkAvailable()) {
		throw new Error(
			'BOOTH output is unavailable in the Mac app because its native output bridge currently supports HEADPHONE CUE only.'
		);
	}
	_requireCueBridgeApi(mainContext);
	let ready: Promise<void> | null = null;
	ready = (async () => {
		const boothContext = new AudioContext({ sampleRate: mainContext.sampleRate });
		await boothContext.suspend();
		let wired: CueBridgeWireResult;
		try {
			const { wireCueBridgeNodes } = await import('$lib/player/cue-bridge-wiring');
			wired = await wireCueBridgeNodes(mainContext, boothContext, {
				onUnderrun: () => {
					_boothBridgeUnderrunCount += 1;
				},
				onProcessorError: (side) => {
					const message = `BOOTH bridge ${side} processor failed; BOOTH was silenced.`;
					mixerState.booth.route = { state: 'failed', selected: true };
					mixerState.headphones.error = message;
					recordPerfEvent('booth-bridge-processor-failed', message, null, 'error');
					void boothContext.suspend().catch((error: unknown) => {
						recordPerfEvent('booth-bridge-silence-failed', _detail(error), null, 'error');
					});
				}
			});
		} catch (error) {
			if (_boothBridgeReady === ready) _boothBridgeReady = null;
			await _closeCueContext(boothContext);
			throw error;
		}
		if (_headphoneNodes !== nodes) {
			wired.bridgeSender.disconnect();
			wired.bridgeReceiver.disconnect();
			await _closeCueContext(boothContext);
			throw new Error('booth bridge start finished after the headphone graph was disposed');
		}
		nodes.boothGain.connect(wired.bridgeSender);
		wired.bridgeReceiver.connect(boothContext.destination);
		nodes.boothSender = wired.bridgeSender;
		nodes.boothContext = boothContext;
		nodes.boothReceiver = wired.bridgeReceiver;
		nodes.boothControl = wired.bridgeControl;
	})();
	_boothBridgeReady = ready;
	await ready;
}

async function _applyBoothSink(deviceId: string, nodes: HeadphoneNodes): Promise<void> {
	const ctx = nodes.boothContext;
	if (ctx === null) throw new Error('booth bridge is not initialized');
	const sink = _requireCueSinkApi(ctx);
	_outputMoveStarted();
	try {
		await withHeadphoneOperationTimeout('booth setSinkId', sink.setSinkId(browserSinkId(deviceId)));
		nodes.boothDeviceId = deviceId;
		if (ctx.state === 'suspended')
			await withHeadphoneOperationTimeout('booth resume', ctx.resume());
	} catch (error) {
		nodes.boothDeviceId = null;
		await withHeadphoneOperationTimeout('booth silence', ctx.suspend()).catch(
			(silenceError: unknown) => {
				recordPerfEvent('booth-silence-failed', _detail(silenceError), null, 'error');
			}
		);
		throw error;
	}
}

/** CUEOUT-22: the sender worklet feeds the shell's native output through the
 * relay worker; there is no receiver and no second AudioContext. */
async function _ensureNativeCueBridge(
	mainContext: AudioContext,
	nodes: HeadphoneNodes,
	native: NativeCueSinkClient
): Promise<void> {
	if (
		typeof AudioWorkletNode === 'undefined' ||
		typeof mainContext.audioWorklet?.addModule !== 'function'
	) {
		throw _headphoneError(
			'headphone output unsupported',
			'AudioWorkletNode is unavailable; the cue monitor needs an AudioWorklet bridge'
		);
	}
	let ready: Promise<void> | null = null;
	ready = (async () => {
		let wired: { bridgeSender: AudioWorkletNode; relayPort: MessagePort };
		try {
			const { wireNativeCueSender } = await import('$lib/player/cue-bridge-wiring');
			wired = await wireNativeCueSender(mainContext, () => void failCueBridge('sender', nodes));
		} catch (error) {
			if (_cueBridgeReady === ready) _cueBridgeReady = null;
			throw error;
		}
		if (_headphoneNodes !== nodes) {
			wired.bridgeSender.disconnect();
			wired.relayPort.close();
			throw new Error('cue bridge start finished after the headphone graph was disposed');
		}
		native.attachPcmPort(wired.relayPort);
		nodes.bridgeInput.connect(wired.bridgeSender);
		nodes.bridgeSender = wired.bridgeSender;
		nodes.nativeCue = native;
	})();
	_cueBridgeReady = ready;
	await ready;
}

interface _OutputSelectableMediaDevices extends MediaDevices {
	selectAudioOutput(): Promise<MediaDeviceInfo>;
}

function _requireHeadphoneOutputAcquisitionApi(): _OutputSelectableMediaDevices {
	const mediaDevices = requireHeadphoneDeviceApi();
	if (
		typeof (mediaDevices as Partial<_OutputSelectableMediaDevices>).selectAudioOutput !== 'function'
	) {
		throw _headphoneError(
			'headphone output acquisition unsupported',
			'navigator.mediaDevices.selectAudioOutput is unavailable'
		);
	}
	return mediaDevices as _OutputSelectableMediaDevices;
}

let _watchingDeviceChanges = false;
let _lastMonitorSource: MonitorSource | undefined;
let _headphoneLiveness: ReturnType<typeof installCueBridgeHeadphoneLiveness> | null = null;
/** Bumped by every stop, so a monitor whose module finishes loading after a stop is never installed. */
let _headphoneLivenessGeneration = 0;

function _isAnyDeckPlaying(): boolean {
	return ([1, 2, 3, 4] as const).some((deck) => deckStates[deck].playing);
}

function _shouldMonitorHeadphoneOutput(): boolean {
	return (
		mixerState.headphones.active &&
		mixerState.headphones.output_mode === 'two_outputs' &&
		_isAnyDeckPlaying()
	);
}

function _selectedHeadphoneDeviceStillPresent(): boolean {
	const id = mixerState.headphones.selected_output_device_id;
	if (id === null) return false;
	return mixerState.headphones.outputs.some((output) => output.id === id);
}

function _stopHeadphoneLiveness(): void {
	_headphoneLivenessGeneration += 1;
	_headphoneLiveness?.uninstall();
	_headphoneLiveness = null;
	const hp = _headphonesWithLiveness();
	hp.liveness_verdict = 'idle';
	hp.liveness_snapshot = null;
}

function _readCueBridgeHealth(): { bufferMs: number; underrunCount: number } {
	const nodes = _headphoneNodes;
	const cue = nodes?.cueContext;
	const bufferMs =
		cue === null || cue === undefined ? 0 : CueBridgeRing.bufferLatencyMs(cue.sampleRate);
	let underrunCount = _bridgeUnderrunCount;
	const control = nodes?.bridgeControl;
	if (control !== null && control !== undefined) {
		underrunCount = control[2] ?? 0;
	}
	return { bufferMs, underrunCount };
}

function _startHeadphoneLiveness(nodes: HeadphoneNodes): void {
	_stopHeadphoneLiveness();
	const cue = nodes.cueContext;
	if (cue === null) return;
	const hp = _headphonesWithLiveness();
	hp.liveness_verdict = 'idle';
	hp.liveness_snapshot = null;
	const generation = _headphoneLivenessGeneration;
	void import('$lib/rb/headphone-output-liveness')
		.then(({ installCueBridgeHeadphoneLiveness: install }) => {
			if (generation !== _headphoneLivenessGeneration) return;
			_headphoneLiveness = _installCueBridgeLiveness(install, cue);
		})
		.catch((error: unknown) => {
			const message = `headphone output monitor failed to load: ${_detail(error)}`;
			recordPerfEvent('headphone-output-liveness-load-failed', message, null, 'error');
			pushToast(message, 'error');
		});
}

/** Suspend and resume the cue context so the browser re-opens its output device. */
async function _rebindCueContext(cue: AudioContext, reason: 'dead' | 'stalled'): Promise<void> {
	// A CUE Test sounding now went into silence: cut it rather than pass it.
	_outputMoveStarted('cue');
	try {
		await withHeadphoneOperationTimeout('cue rebind suspend', cue.suspend());
		await withHeadphoneOperationTimeout('cue rebind resume', cue.resume());
		recordPerfEvent(
			'headphone-output-rebind',
			`cue context re-bound after ${reason} output`,
			null,
			'info'
		);
	} catch (error) {
		const detail = _detail(error);
		recordPerfEvent('headphone-output-rebind-failed', `${reason}: ${detail}`, null, 'error');
	}
}

function _installCueBridgeLiveness(
	install: typeof installCueBridgeHeadphoneLiveness,
	cue: AudioContext
): ReturnType<typeof installCueBridgeHeadphoneLiveness> {
	return install(
		cue,
		{
			pushToast,
			recordPerfEvent: (kind, message, severity) => recordPerfEvent(kind, message, null, severity),
			setInterval: (fn, ms) => setInterval(fn, ms),
			clearInterval: (handle) => clearInterval(handle as ReturnType<typeof setInterval>),
			now: () => performance.now(),
			onSnapshot: (snapshot) => _publishHeadphoneLiveness(snapshot),
			// The cue context's own recovery: the base detector's default would
			// suspend and resume the ROOM context and leave this one dead.
			rebindDeadOutput: () => void _rebindCueContext(cue, 'dead'),
			recoverOutput: () => void _rebindCueContext(cue, 'stalled'),
			watchDeviceChanges:
				typeof navigator !== 'undefined' && navigator.mediaDevices !== undefined
					? (handler) => {
							navigator.mediaDevices.addEventListener('devicechange', handler);
							return () => navigator.mediaDevices.removeEventListener('devicechange', handler);
						}
					: undefined
		},
		_shouldMonitorHeadphoneOutput,
		_selectedHeadphoneDeviceStillPresent,
		_readCueBridgeHealth
	);
}
/** Last CUE id while two_outputs was live, so a vanished sink can restore. */
let _rememberedCueId: string | null = null;
/** MAIN / practice click, not a device vanishing. Blocks auto-restore. */
let _cueClearedByOperator = false;
/** Last selected BOOTH, retained across a temporary unplug. */
let _rememberedBoothId: string | null = null;
/** An explicit None selection prevents a later automatic restore. */
let _boothClearedByOperator = false;

function _onHeadphoneDeviceChange(): void {
	void refreshHeadphoneOutputs(_lastMonitorSource).catch((error: unknown) => {
		mixerState.headphones.error = _detail(error);
	});
}

function _watchHeadphoneDeviceChanges(mediaDevices: MediaDevices): void {
	if (_watchingDeviceChanges) return;
	mediaDevices.addEventListener('devicechange', _onHeadphoneDeviceChange);
	_watchingDeviceChanges = true;
}

function _unwatchHeadphoneDeviceChanges(): void {
	if (!_watchingDeviceChanges) return;
	if (typeof navigator !== 'undefined' && navigator.mediaDevices !== undefined) {
		navigator.mediaDevices.removeEventListener('devicechange', _onHeadphoneDeviceChange);
	}
	_watchingDeviceChanges = false;
}

function _clearHeadphoneSelection(): void {
	_stopHeadphoneLiveness();
	mixerState.headphones.selected_output_device_id = null;
	mixerState.headphones.active = false;
	mixerState.headphones.routes.cue = { state: 'default', selected: false };
	_cueClearedByOperator = true;
	_rememberSavedOutput('cue', null);
}

/** The browser's own answer, or null when it will not be asked (Safari has no
 * `microphone` descriptor). Never throws: an unknown state means ask. */
async function _microphonePermissionState(): Promise<string | null> {
	try {
		if (typeof navigator === 'undefined' || navigator.permissions === undefined) return null;
		const status = await navigator.permissions.query({ name: 'microphone' as PermissionName });
		return status.state;
	} catch {
		return null;
	}
}

async function _unlockHeadphoneOutputLabels(mediaDevices: MediaDevices): Promise<void> {
	const listed = await withHeadphoneOperationTimeout(
		'enumerateDevices',
		mediaDevices.enumerateDevices()
	);
	const audio = unlockAudioInputConstraints(listed, mixerState.headphones.selected_input_device_id);
	const stream = await withHeadphoneOperationTimeout(
		'getUserMedia',
		mediaDevices.getUserMedia({ audio, video: false })
	);
	for (const track of stream.getTracks()) track.stop();
}

function _requireMasterSinkApi(
	context: AudioContext
): AudioContext & { setSinkId: (sinkId: string) => Promise<void> } {
	if (!audioContextSinkIdIsSupported(context)) {
		mixerState.headphones.routes.master = {
			state: 'unsupported',
			selected: mixerState.headphones.selected_master_output_device_id !== null
		};
		throw new Error(
			'AudioContext.setSinkId is unavailable; master follows the OS default. Use Chrome for two-device cue.'
		);
	}
	return context as AudioContext & { setSinkId: (sinkId: string) => Promise<void> };
}

/** Move the room output to `deviceId` without publishing anything. Callers
 * that may be superseded publish with _publishMasterSink only after they have
 * checked they are still the newest pick. */
async function _moveMasterSink(deviceId: string, context: AudioContext): Promise<void> {
	_outputMoveStarted();
	// Where the sink landed is a fact about this route's room: a move that
	// settles after a teardown must not be trusted by the routes replacing it.
	const generation = _headphoneGeneration;
	const native = nativeCueSinkAvailable() ? await _nativeSink() : null;
	if (native !== null) {
		// The webview plays the room mix on the macOS default output, so MASTER
		// is pinned by making the device the default; the shell puts it back if
		// macOS moves the default (a headphone plug, a Bluetooth reconnect)
		// while the pin holds (CUEOUT-09 P0).
		await _awaitMasterMove(
			'native master select',
			native.setMaster(deviceId),
			deviceId,
			context,
			generation
		);
		if (generation === _headphoneGeneration) _landedMasterSinkId = deviceId;
		return;
	}
	const ctx = _requireMasterSinkApi(context);
	await _awaitMasterMove('master setSinkId', ctx.setSinkId(browserSinkId(deviceId)), deviceId, context, generation);
	if (generation === _headphoneGeneration) _landedMasterSinkId = deviceId;
}

/** Await one MAIN sink move under the operation timeout. A move that times out
 * is not cancelled: it stays MAIN switching work until it settles (or the grace
 * passes), and one that lands late is corrected back to the MAIN shown, so it
 * never leaves the room on a device the menu no longer shows. */
async function _awaitMasterMove(
	operation: string,
	move: Promise<unknown>,
	deviceId: string,
	context: AudioContext,
	generation: number
): Promise<void> {
	try {
		await withHeadphoneOperationTimeout(operation, move);
	} catch (error) {
		if (error instanceof Error && error.name === IO_OPERATION_TIMEOUT_ERROR_NAME) {
			_settleLateMasterMove(move, deviceId, context, generation);
		}
		throw error;
	}
}

function _settleLateMasterMove(
	move: Promise<unknown>,
	deviceId: string,
	context: AudioContext,
	generation: number
): void {
	if (generation !== _headphoneGeneration) return;
	_lateMasterMovesInFlight += 1;
	let counted = true;
	const release = (): void => {
		if (!counted) return;
		counted = false;
		if (generation === _headphoneGeneration) _lateMasterMovesInFlight -= 1;
	};
	const timer = setTimeout(() => {
		release();
		if (generation === _headphoneGeneration) _settleDeferredReassert();
	}, CUE_LATE_SETTLE_GRACE_MS);
	const landed = (): void => {
		clearTimeout(timer);
		if (generation === _headphoneGeneration) {
			_landedMasterSinkId = deviceId;
			// The sink moved under whatever started since (past the grace a Test
			// may be sounding): announce it, so that Test is cut.
			_outputMoveStarted();
		}
		release();
		// Landed late on the MAIN still shown: nothing to move back, but the
		// repeated move may have left the room `running` on a dead stream.
		if (
			generation === _headphoneGeneration &&
			_masterMovesPending() === 0 &&
			_shownMasterTarget() === deviceId
		) {
			void _reopenCountedRoom(context);
			return;
		}
		_correctLateSinkMove(deviceId, context, generation);
	};
	const failed = (): void => {
		clearTimeout(timer);
		release();
		if (generation === _headphoneGeneration) _settleDeferredReassert();
	};
	void move.then(landed, failed);
}

function _publishMasterSink(context: AudioContext): void {
	_outputContext = context;
	mixerState.headphones.routes.master = { state: 'selected', selected: true };
}

async function _applyMasterSink(deviceId: string, context: AudioContext): Promise<void> {
	await _moveMasterSink(deviceId, context);
	_publishMasterSink(context);
}

/**
 * A superseded pick's sink move landed after the newer pick's. The output is
 * now physically on `movedId` while the menu shows the newer device, and a
 * re-pick of that device would take the no-op path. With no other move
 * pending, move the sink back to the device shown, following the menu if a
 * newer pick lands meanwhile, then reopen the room: repeated moves are what
 * leave a context `running` on a dead stream. A failure shows the retry error
 * unless a newer pick has started since.
 */
/** Where the room should play for the MAIN shown. In the browser a cleared MAIN
 * plays on the system default, so a late move off it is corrected back there.
 * (The Mac shell's default is its pin.) */
function _shownMasterTarget(): string | null {
	return (
		mixerState.headphones.selected_master_output_device_id ??
		(nativeCueSinkAvailable() ? null : 'default')
	);
}

function _reassertShownMasterSink(movedId: string | null, context: AudioContext): void {
	const shownTarget = _shownMasterTarget;
	const routeShown = (): boolean =>
		mixerState.headphones.routes.master.state ===
		(mixerState.headphones.selected_master_output_device_id === null ? 'default' : 'selected');
	const shownId = shownTarget();
	if (shownId === null || shownId === movedId) return;
	// Another move is pending and may land anywhere (or fail): correct once
	// the last one settles, from where the sink actually landed.
	if (_masterMovesPending() !== 0) {
		_deferredReassertContext = context;
		return;
	}
	if (!routeShown()) return;
	const endMainMove = _beginMasterMove();
	// Teardown advances the generation: a correction scheduled before it must
	// not move, reopen or report against the routes that replaced it.
	const generation = _headphoneGeneration;
	void (async () => {
		let target = shownId;
		let serial = _masterSelectSerial;
		try {
			// Ends once a pass lands with no newer pick since it started: each
			// further pass awaits a move that a newer pick caused, so a fixed pass
			// count could exit while the sink still sits on a stale target.
			for (;;) {
				serial = _masterSelectSerial;
				await _moveMasterSink(target, context);
				if (generation !== _headphoneGeneration) return;
				const now = shownTarget();
				if (now === null || !routeShown()) return;
				if (serial === _masterSelectSerial && now === target) break;
				target = now;
			}
			const reopenFailure = await _reopenRoomOutput(context);
			if (generation !== _headphoneGeneration) return;
			if (reopenFailure !== null) {
				recordPerfEvent('master-output-reassert-failed', reopenFailure, null, 'error');
				if (serial === _masterSelectSerial) _publishReopenFailure(reopenFailure);
			}
		} catch (error: unknown) {
			if (generation !== _headphoneGeneration) return;
			const detail = _detail(error);
			recordPerfEvent('master-output-reassert-failed', detail, null, 'error');
			if (serial === _masterSelectSerial) {
				_publishReopenFailure(detail, true);
				// The sink may still be on the late move's device: fail closed, so
				// no Test answers for the MAIN shown (the default included).
				if (mixerState.headphones.routes.master.state !== 'unsupported') {
					mixerState.headphones.routes.master = {
						state: 'failed',
						selected: mixerState.headphones.selected_master_output_device_id !== null
					};
				}
			}
		} finally {
			endMainMove();
			if (generation === _headphoneGeneration) _settleDeferredReassert();
		}
	})();
}

/**
 * A sink move that a newer pick or a teardown superseded landed late. Under
 * the same generation, correct it through its own room. Once a teardown has
 * retired it, its room went with that route, so nothing is moved, reopened or
 * reported through it into the replacement session: a browser setSinkId moved
 * only that dead context, and a native move cannot land at all, since the
 * teardown disposed the client awaiting its reply (and the shell applied its
 * set_master before the replacement's own pick, which was sent later).
 */
function _correctLateSinkMove(
	movedId: string | null,
	context: AudioContext,
	generation: number
): void {
	if (generation === _headphoneGeneration) _reassertShownMasterSink(movedId, context);
}

/** Run a correction that was deferred while other moves were pending, once none
 * is. It compares the menu with where the sink last landed. */
function _settleDeferredReassert(): void {
	const context = _deferredReassertContext;
	if (context === null || _masterMovesPending() !== 0) return;
	_deferredReassertContext = null;
	_reassertShownMasterSink(_landedMasterSinkId, context);
}

/** Reopen the room after a MAIN move nobody else reopens (the shell put MAIN
 * back, or a timed-out move landed late on the MAIN shown), counted as MAIN
 * switching so no Test beeps through it. A pick or teardown meanwhile owns MAIN. */
async function _reopenCountedRoom(context: AudioContext): Promise<void> {
	const generation = _headphoneGeneration;
	const serial = _masterSelectSerial;
	const endMainMove = _beginMasterMove();
	let failure: string | null = null;
	try {
		failure = await _reopenRoomOutput(context);
	} finally {
		endMainMove();
		if (generation === _headphoneGeneration) _settleDeferredReassert();
	}
	if (failure !== null && generation === _headphoneGeneration && serial === _masterSelectSerial)
		_publishReopenFailure(failure);
}

/** Suspend and resume the room so the browser reopens a dead stream; null on
 * success, else the reason (IOPIN-18, headphones-room-reopen.ts). Loaded on
 * the first pick so it stays off the first paint of "/". */
async function _reopenRoomOutput(context: AudioContext): Promise<string | null> {
	const generation = _headphoneGeneration;
	const serial = _masterSelectSerial;
	try {
		const { reopenRoomOutput } = await import('$lib/player/headphones-room-reopen');
		const failure = await reopenRoomOutput(context, withHeadphoneOperationTimeout);
		// Only a reopen that still owns the route clears its retry state: an old
		// one landing after a teardown or a newer pick says nothing of that room.
		if (failure === null && generation === _headphoneGeneration && serial === _masterSelectSerial) {
			// The room reopened, so a retry error still shown no longer holds.
			if (_mainReopenError !== null && mixerState.headphones.error === _mainReopenError)
				mixerState.headphones.error = null;
			_mainReopenError = null;
		}
		return failure;
	} catch (error) {
		return _detail(error);
	}
}

/** The message of a thrown value, for logs and the I/O panel error. */
function _detail(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

/** Record a failure a superseded pick hit (none when null); the newer pick
 * owns the menu and the room, so nothing is shown. */
function _logSupersededPick(detail: string | null): void {
	if (detail !== null)
		recordPerfEvent('master-output-select-superseded-failure', detail, null, 'warn');
}

/** Record and show a reopen failure. Callers check their pick is current first. */
function _publishReopenFailure(detail: string, recorded = false): void {
	if (!recorded) recordPerfEvent('master-output-reopen-failed', detail, null, 'error');
	mixerState.headphones.error =
		_mainReopenError = `Audio stayed silent after the output change (${detail}). Pick the device again.`;
}

/**
 * The cue device went away. Suspend its context rather than leave it running:
 * Chrome may reroute a context whose sink vanished to the default output, which
 * would put the monitor mix in the room. A restored device resumes it only
 * after its sink lands (`applyCueSinkTransaction`).
 */
export async function silenceVanishedCueOutput(
	nodes:
		| (Pick<HeadphoneNodes, 'cueContext'> &
				Partial<Pick<HeadphoneNodes, 'nativeCue' | 'cueDeviceId'>>)
		| null,
	/** Given the close or suspend itself, which may outlive the timeout. */
	track?: (underlying: Promise<unknown>) => void
): Promise<void> {
	_outputMoveStarted();
	const native = nodes?.nativeCue ?? null;
	if (native !== null) {
		const closing = native.close().then(() => {
			if (nodes !== null && 'cueDeviceId' in nodes) nodes.cueDeviceId = null;
		});
		track?.(closing);
		await withHeadphoneOperationTimeout('native cue close after device vanished', closing);
		return;
	}
	const cueContext = nodes?.cueContext ?? null;
	if (cueContext === null || cueContext.state !== 'running') return;
	const suspending = cueContext.suspend();
	track?.(suspending);
	await withHeadphoneOperationTimeout('cue suspend after device vanished', suspending);
}

async function _reapplyPinnedSinks(
	monitorSource: MonitorSource | undefined,
	plan: PinnedSinkReapplyPlan
): Promise<void> {
	if (monitorSource === undefined) return;
	const refresh = _outputRefreshSerial;
	if (plan.applyMaster) {
		const masterId = mixerState.headphones.selected_master_output_device_id;
		if (masterId !== null) {
			const { context } = monitorSource();
			await _repinMasterSink(masterId, context);
			// A newer device change planned the CUE from a newer listing while this
			// re-pin was pending; this plan's CUE half is stale.
			if (refresh !== _outputRefreshSerial) return;
		}
	}
	if (plan.clearCue) {
		_stopHeadphoneLiveness();
		mixerState.headphones.active = false;
		// Counted as CUE work until the browser's suspend or the shell's close
		// itself settles, even past its timeout: one landing after a newer CUE
		// pick opened would otherwise silence that CUE with nothing to correct it.
		// Takes its own CUE serial: a restore still landing from an earlier
		// device change is superseded, so it cannot republish the CUE cleared here.
		const serial = ++_cueSelectSerial;
		const generation = _headphoneGeneration;
		_cuePicksInFlight += 1;
		let underlying: Promise<unknown> | null = null;
		try {
			await silenceVanishedCueOutput(_headphoneNodes, (operation) => (underlying = operation));
		} finally {
			if (underlying === null) _cueWorkSettled(serial !== _cueSelectSerial, generation);
			else _settleCueWorkWhen(underlying, serial, generation);
		}
	}
	if (plan.applyCue || plan.restoreCue) {
		const cueId = mixerState.headphones.selected_output_device_id;
		if (cueId !== null) {
			const { context, masterGain } = monitorSource();
			const nodes = ensureHeadphoneGraph(context, masterGain);
			const serial = ++_cueSelectSerial;
			const generation = _headphoneGeneration;
			_cuePicksInFlight += 1;
			try {
				await _ensureCueBridge(context, nodes);
				await _applyCueSink(cueId, nodes);
			} catch (error) {
				if (serial === _cueSelectSerial) throw error;
				_logSupersededPick(_detail(error));
			} finally {
				_cueWorkSettled(serial !== _cueSelectSerial, generation);
			}
			if (serial === _cueSelectSerial && generation === _headphoneGeneration) {
				mixerState.headphones.active = true;
				_startHeadphoneLiveness(nodes);
			}
		}
	}
	if (plan.clearBooth) {
		_outputMoveStarted();
		const nodes = _headphoneNodes;
		if (
			nodes?.boothContext !== null &&
			nodes?.boothContext !== undefined &&
			nodes.boothContext.state === 'running'
		) {
			await withHeadphoneOperationTimeout(
				'booth suspend after device vanished',
				nodes.boothContext.suspend()
			);
		}
		if (nodes !== null) nodes.boothDeviceId = null;
		mixerState.booth.route = { state: 'default', selected: false };
	}
	if (plan.applyBooth || plan.restoreBooth) {
		const boothId = mixerState.booth.selected_output_device_id;
		if (boothId !== null) {
			const { context, masterGain } = monitorSource();
			const nodes = ensureHeadphoneGraph(context, masterGain);
			await _ensureBoothBridge(context, nodes);
			await _applyBoothSink(boothId, nodes);
			mixerState.booth.route = { state: 'selected', selected: true };
		}
	}
}

/** A device change's automatic MAIN re-pin, counted and serialed like a MAIN
 * pick: the Test sees MAIN switching until it lands, and a pick or a newer
 * re-pin made meanwhile supersedes it, so a late landing is moved back to the
 * MAIN shown and a late failure only logs. A landed re-pin reopens the room. */
async function _repinMasterSink(deviceId: string, context: AudioContext): Promise<void> {
	const serial = _masterSelectSerial;
	const repin = ++_masterRepinSerial;
	const refresh = _outputRefreshSerial;
	const generation = _headphoneGeneration;
	// A newer device change retires it too, even one that moves no MAIN (it
	// cleared MAIN to the system default, say).
	const superseded = (): boolean =>
		serial !== _masterSelectSerial ||
		repin !== _masterRepinSerial ||
		refresh !== _outputRefreshSerial;
	const endMainMove = _beginMasterMove();
	let moved = false;
	try {
		await _moveMasterSink(deviceId, context);
		moved = true;
	} catch (error) {
		if (!superseded() && generation === _headphoneGeneration) throw error;
		_logSupersededPick(_detail(error));
	} finally {
		endMainMove();
		if (generation === _headphoneGeneration) _settleDeferredReassert();
	}
	if (!moved) return;
	if (superseded()) {
		// Back to the MAIN shown, the browser's system default included when a
		// newer device change cleared MAIN (counted, reopened, failed closed).
		_correctLateSinkMove(deviceId, context, generation);
		return;
	}
	if (generation !== _headphoneGeneration) return;
	// Reopened like a pick: an automatic move can leave the room `running` on a
	// dead stream too. A newer pick or device change meanwhile owns MAIN. Still
	// counted as MAIN switching, so no Test beeps through the suspend.
	const endReopenMove = _beginMasterMove();
	let reopenFailure: string | null;
	try {
		reopenFailure = await _reopenRoomOutput(context);
	} finally {
		endReopenMove();
		if (generation === _headphoneGeneration) _settleDeferredReassert();
	}
	if (superseded() || generation !== _headphoneGeneration) return;
	_publishMasterSink(context);
	if (reopenFailure !== null) _publishReopenFailure(reopenFailure);
}

/** Issue #10092: `source` summed to mono (L and R halves at 0.5) into a gain that starts closed. */
function _monoSum(context: AudioContext, source: AudioNode): GainNode {
	const splitter = context.createChannelSplitter(2);
	const left = context.createGain();
	const right = context.createGain();
	const out = context.createGain();
	left.gain.value = 0.5;
	right.gain.value = 0.5;
	out.gain.value = 0;
	source.connect(splitter);
	splitter.connect(left, 0, 0);
	splitter.connect(right, 1, 0);
	left.connect(out);
	right.connect(out);
	return out;
}

/** Build the monitor graph once and hand it back so the engine can wire the
 * per-channel cue gains into `cueSum`. Idempotent: the engine calls it on
 * every graph build and every headphone selection. */
export function ensureHeadphoneGraph(context: AudioContext, masterGain: GainNode): HeadphoneNodes {
	_outputContext = context;
	if (_headphoneNodes !== null) return _headphoneNodes;
	const cueSum = context.createGain();
	const masterMonitor = context.createGain();
	const masterCue = context.createGain();
	masterCue.gain.value = 0;
	const cueMix = context.createGain();
	const masterMix = context.createGain();
	const level = context.createGain();
	const delay = context.createDelay(HEAD_DELAY_MAX_MS / 1000);
	const practiceCueMix = context.createGain();
	const practiceMasterMix = context.createGain();
	const masterSplitter = context.createChannelSplitter(2);
	const cueSplitter = context.createChannelSplitter(2);
	const masterLeftHalf = context.createGain();
	const masterRightHalf = context.createGain();
	const cueLeftHalf = context.createGain();
	const cueRightHalf = context.createGain();
	const masterMono = context.createGain();
	const cueMono = context.createGain();
	const splitLeftGain = context.createGain();
	const splitRightCueGain = context.createGain();
	const splitRightMasterGain = context.createGain();
	const splitMerger = context.createChannelMerger(2);
	const canMeasureBuses = typeof context.createAnalyser === 'function';
	const masterSignalAnalyser = canMeasureBuses ? context.createAnalyser() : null;
	const cueSignalAnalyser = canMeasureBuses ? context.createAnalyser() : null;
	const meterSilence = canMeasureBuses ? context.createGain() : null;
	if (meterSilence !== null) meterSilence.gain.value = 0;
	masterLeftHalf.gain.value = 0.5;
	masterRightHalf.gain.value = 0.5;
	cueLeftHalf.gain.value = 0.5;
	cueRightHalf.gain.value = 0.5;
	splitLeftGain.gain.value = 0;
	splitRightCueGain.gain.value = 0;
	splitRightMasterGain.gain.value = 0;
	const bridgeInput = context.createGain();
	bridgeInput.gain.value = 1;
	const boothGain = context.createGain();
	boothGain.gain.value = effectiveBoothGain();
	const boothMute = context.createGain();
	boothMute.gain.value = masterMuteGainValue(isMasterMuted());
	const boothDelay = context.createDelay(MASTER_DELAY_LINE_S);
	boothDelay.delayTime.value = masterDelaySeconds(mixerState.headphones.master_delay_ms);
	cueSum.connect(cueMix);
	masterGain.connect(masterMonitor);
	masterMonitor.connect(masterMix);
	// Issue #10088: MASTER CUE taps the master bus into the cue sum (closed until switched on).
	masterGain.connect(masterCue);
	masterCue.connect(cueSum);
	// Issue #10092 MONO SPLIT legs: a mono sum (the two halves at 0.5) of cue to L and of master to R,
	// closed until the switch opens them; the stereo cueMix / masterMix close instead.
	const monoCueGain = _monoSum(context, cueSum);
	const monoMasterGain = _monoSum(context, masterMonitor);
	const monoSplitMerger = context.createChannelMerger(2);
	monoCueGain.connect(monoSplitMerger, 0, 0);
	monoMasterGain.connect(monoSplitMerger, 0, 1);
	monoSplitMerger.connect(level);
	cueMix.connect(level);
	masterMix.connect(level);
	level.connect(delay);
	delay.connect(bridgeInput);
	// CUEOUT-13: BOOTH taps the clean master bus on a parallel mute+delay
	// chain so practice/split cue blend (which feeds _masterMuteGain then
	// _masterDelayNode) never reaches the booth speakers.
	masterGain.connect(boothMute);
	boothMute.connect(boothDelay);
	boothDelay.connect(boothGain);
	attachExtraMasterMuteNode(boothMute);
	// Keep analyser taps in the pulled graph through a silent sink.  They
	// observe the app buses and add no audible path or physical-output claim.
	if (masterSignalAnalyser !== null && cueSignalAnalyser !== null && meterSilence !== null) {
		masterMonitor.connect(masterSignalAnalyser);
		// HEADPHONE CUE follows MIX/LEVEL, not an upstream pre-volume branch.
		level.connect(cueSignalAnalyser);
		masterSignalAnalyser.connect(meterSilence);
		cueSignalAnalyser.connect(meterSilence);
		meterSilence.connect(context.destination);
	}
	_headphoneNodes = {
		cueSum,
		masterMonitor,
		masterCue,
		monoCueGain,
		monoMasterGain,
		monoSplitMerger,
		cueMix,
		masterMix,
		level,
		delay,
		bridgeInput,
		bridgeSender: null,
		cueContext: null,
		bridgeReceiver: null,
		cueDeviceId: null,
		bridgeControl: null,
		boothGain,
		boothMute,
		boothDelay,
		boothSender: null,
		boothContext: null,
		boothReceiver: null,
		boothDeviceId: null,
		boothControl: null,
		nativeCue: null,
		practiceCueMix,
		practiceMasterMix,
		masterSplitter,
		cueSplitter,
		masterLeftHalf,
		masterRightHalf,
		cueLeftHalf,
		cueRightHalf,
		masterMono,
		cueMono,
		splitLeftGain,
		splitRightCueGain,
		splitRightMasterGain,
		splitMerger,
		masterSignalAnalyser,
		cueSignalAnalyser,
		meterSilence
	};
	applyHeadphoneMix();
	_startSignalMeters(_headphoneNodes);
	return _headphoneNodes;
}

/**
 * The cue bus, for a source that is NOT one of the four decks.
 *
 * `cueSum` is the single point every output mode already honours: `practice`
 * blends it into the main path (`wirePracticeBlendIntoMasterPath`),
 * `two_outputs` sends it only to the monitor sink, and `split_cable` puts it
 * on the right leg. So anything joined here inherits the whole CUEOUT routing
 * policy, including CUEOUT-09's rule that the MAIN speaker line is never
 * interrupted, instead of carrying a second copy of it.
 *
 * Returns null rather than building the graph: a caller that is not the engine
 * has no master bus to hand `ensureHeadphoneGraph`, and "no engine yet" is a
 * refusal the caller must report, never something to paper over.
 */
export function peekCueBus(): { context: AudioContext; cueSum: GainNode } | null {
	if (_outputContext === null || _headphoneNodes === null) return null;
	return { context: _outputContext, cueSum: _headphoneNodes.cueSum };
}

function _disposeHeadphoneGraph(): void {
	_stopHeadphoneLiveness();
	_stopSignalMeters();
	const nodes = _headphoneNodes;
	_headphoneNodes = null;
	_outputContext = null;
	_cueBridgeReady = null;
	_boothBridgeReady = null;
	_bridgeUnderrunCount = 0;
	_boothBridgeUnderrunCount = 0;
	attachExtraMasterMuteNode(null);
	if (nodes === null) return;
	nodes.bridgeSender?.disconnect();
	nodes.bridgeReceiver?.disconnect();
	nodes.boothSender?.disconnect();
	nodes.boothReceiver?.disconnect();
	nodes.bridgeInput.disconnect();
	if (nodes.cueContext !== null) {
		void nodes.cueContext.close();
	}
	if (nodes.boothContext !== null) {
		void nodes.boothContext.close();
	}
	if (nodes.nativeCue !== null) {
		// Dropping the socket is what closes the device on the shell side.
		_disposeNativeSink();
	}
	for (const node of [
		nodes.cueSum,
		nodes.masterMonitor,
		nodes.cueMix,
		nodes.masterMix,
		nodes.level,
		nodes.delay,
		nodes.boothGain,
		nodes.boothMute,
		nodes.boothDelay,
		nodes.practiceCueMix,
		nodes.practiceMasterMix,
		nodes.masterSplitter,
		nodes.cueSplitter,
		nodes.masterLeftHalf,
		nodes.masterRightHalf,
		nodes.cueLeftHalf,
		nodes.cueRightHalf,
		nodes.masterMono,
		nodes.cueMono,
		nodes.splitLeftGain,
		nodes.splitRightCueGain,
		nodes.splitRightMasterGain,
		nodes.splitMerger,
		...(nodes.masterSignalAnalyser === null ? [] : [nodes.masterSignalAnalyser]),
		...(nodes.cueSignalAnalyser === null ? [] : [nodes.cueSignalAnalyser]),
		...(nodes.meterSilence === null ? [] : [nodes.meterSilence])
	]) {
		node.disconnect();
	}
}

/** Route teardown: retire every in-flight operation, then release the graph. */
export function disposeHeadphoneMonitor(): void {
	_headphoneGeneration += 1;
	_resetRoutingRefusals();
	_lastMonitorSource = undefined;
	_rememberedCueId = null;
	_cueClearedByOperator = false;
	_rememberedBoothId = null;
	_boothClearedByOperator = false;
	_deferredReassertContext = null;
	_landedMasterSinkId = null;
	_mainReopenError = null;
	_masterSinkMovesInFlight = 0;
	_lateMasterMovesInFlight = 0;
	_cueRollback = null;
	_cuePicksInFlight = 0;
	_staleCuePickGeneration = null;
	_unwatchHeadphoneDeviceChanges();
	releaseHeadphoneGraphOfFailedBuild();
}

/**
 * IOPIN-12: release the monitor graph of an engine graph build that THREW,
 * and nothing else. The build ran lazily inside a headphone or master output
 * selection (`monitorSource()` in its try block), so retiring in-flight
 * operations here, as route teardown does, would make that selection's own
 * catch report "stale headphone operation" in place of the build's real
 * error. Route state (remembered cue, device watch, monitor source) belongs
 * to the still-mounted route and is kept for the next build.
 */
export function releaseHeadphoneGraphOfFailedBuild(): void {
	_masterDelayNode = null;
	_multichannelMonitorActive = false;
	_disposeHeadphoneGraph();
	_disposeNativeSink();
}

/** Whether this browser or shell can pin an output at all. Asked of the
 * prototype so the answer does not need an engine context to exist yet. */
function _outputPinningIsSupported(): boolean {
	// CUEOUT-22: the Mac app pins both outputs natively, without setSinkId.
	if (nativeCueSinkAvailable()) return true;
	return (
		typeof AudioContext !== 'undefined' && audioContextSinkIdIsSupported(AudioContext.prototype)
	);
}

let _ioDeviceAccessAttempts = 0;

/** How many enumeration attempts have published an access state. A caller
 * that asks for an enumeration reads this before and after, so a request that
 * was rejected before it ever ran is told from one that ran and failed. */
export function ioDeviceAccessAttempts(): number {
	return _ioDeviceAccessAttempts;
}

/**
 * IOPIN-14: record that the device list could NOT be read, and why.
 *
 * The output list keeps what an earlier attempt read, or falls back to the
 * system default alone: the machine is still playing through something, and
 * a failed question is never drawn as "no devices".
 */
export function publishIoDeviceAccessFailure(
	status: 'api_missing' | 'enumeration_failed' | 'timeout',
	error: unknown
): void {
	_ioDeviceAccessAttempts += 1;
	mixerState.headphones.device_access = ioDeviceAccessForFailure({
		status,
		error,
		outputPinning: _outputPinningIsSupported()
	});
	if (mixerState.headphones.outputs.length === 0) {
		mixerState.headphones.outputs = systemDefaultOutputOnly();
	}
}

function _savedOutputs(): {
	master: SavedIoDevice | null;
	cue: SavedIoDevice | null;
	booth: SavedIoDevice | null;
} {
	return loadMixerConfig().saved_outputs;
}

/** Remember the operator's pick by id and name, so a later session can say
 * what became of it. `null` forgets the role. */
function _rememberSavedOutput(role: 'master' | 'cue' | 'booth', deviceId: string | null): void {
	const listed =
		deviceId === null
			? undefined
			: mixerState.headphones.outputs.find((output) => output.id === deviceId);
	persistMixerConfig({
		saved_outputs: {
			..._savedOutputs(),
			[role]: listed === undefined ? null : { id: listed.id, label: listed.label }
		}
	});
}

export async function refreshHeadphoneOutputs(monitorSource?: MonitorSource): Promise<void> {
	if (monitorSource !== undefined) _lastMonitorSource = monitorSource;
	const generation = _headphoneGeneration;
	const refreshStartedAt = _outputRefreshSerial;
	const previousOutputs = mixerState.headphones.outputs;
	const previousInputs = mixerState.headphones.inputs;
	const previousNativeRoom = _nativeRoomOutputId;
	const native = nativeCueSinkAvailable() ? await _nativeSink() : null;
	let mediaDevices: MediaDevices | null = null;
	if (native === null) {
		try {
			mediaDevices = requireHeadphoneDeviceApi();
		} catch (error) {
			publishIoDeviceAccessFailure('api_missing', error);
			throw error;
		}
		// Watch before listing: a listing that fails today must still be retried
		// by the plug-in event that fixes it. The native sink pushes its own
		// device changes instead (`_onNativeCueEvent`).
		_watchHeadphoneDeviceChanges(mediaDevices);
	}
	let devices: MediaDeviceInfo[];
	let permission: string | null;
	let listing: ReturnType<typeof listIoDevices>;
	let nativeRoom: string | null | undefined;
	try {
		if (native !== null) {
			// CUEOUT-22: outputs come from the shell, already named, so no
			// microphone grant is needed to list them. Inputs (AUDIO IN, the
			// calibration mic) still come from the webview when it exposes them.
			const listed = await withHeadphoneOperationTimeout('native output listing', native.list());
			const room = listed.find((device) => device.is_default);
			// Staged with the listing: published only if this refresh is still the newest.
			nativeRoom = room === undefined ? null : nativeDeviceId(room.uid);
			mixerState.headphones.supported = true;
			devices =
				typeof navigator !== 'undefined' &&
				typeof navigator.mediaDevices?.enumerateDevices === 'function'
					? await withHeadphoneOperationTimeout(
							'enumerateDevices',
							navigator.mediaDevices.enumerateDevices()
						)
					: [];
			_assertCurrentHeadphoneOperation(generation, null);
			permission = await _microphonePermissionState();
			listing = listNativeShellDevices(nativeOutputsAsHeadphoneOutputs(listed), devices);
		} else {
			devices = await withHeadphoneOperationTimeout(
				'enumerateDevices',
				(mediaDevices as MediaDevices).enumerateDevices()
			);
			_assertCurrentHeadphoneOperation(generation, null);
			permission = await _microphonePermissionState();
			listing = listIoDevices(devices);
			// CUEOUT-26 / PRRT_kwDOSEvNd86y2ORW: Chromium withholds labels until the
			// user grants device access. CoreAudio still names the jack-muted speaker,
			// but joining before labels exist throws and surfaces enumeration_failed
			// instead of permission_needed. Defer classification until names are listed.
			if (!listing.names_withheld) {
				const coreAudio = await withHeadphoneOperationTimeout(
					'CoreAudio output listing',
					listCoreAudioOutputs()
				);
				if (coreAudio !== null) {
					listing = {
						...listing,
						outputs: joinElectronCoreAudioOutputs(listing.outputs, coreAudio)
					};
				}
			}
		}
		_assertCurrentHeadphoneOperation(generation, null);
	} catch (error) {
		_assertCurrentHeadphoneOperation(generation, null);
		// A newer refresh owns the listing; this one's failure is out of date.
		if (refreshStartedAt !== _outputRefreshSerial) return;
		if (ioOperationTimedOut(error)) {
			// IOPIN-5369 / OPEN-DJ-BE-77: a hung list is the named `timeout` panel
			// state. `_headphoneError` records headphone-diagnostic at `error`,
			// which always POSTs to Sentry. Leave the sinks that were already
			// listed (or the system default) and return.
			publishIoDeviceAccessFailure('timeout', error);
			mixerState.headphones.error = error instanceof Error ? error.message : String(error);
			return;
		}
		publishIoDeviceAccessFailure('enumeration_failed', error);
		throw _headphoneError('headphone output enumeration failed', error);
	}
	// Device changes start refreshes without awaiting earlier ones, so a slow
	// listing can return after a newer one: its snapshot is out of date, and
	// publishing it would move the routes back past the latest device change.
	if (refreshStartedAt !== _outputRefreshSerial) return;
	if (
		_headphoneListingUnchanged(
			previousOutputs,
			previousInputs,
			listing,
			previousNativeRoom,
			nativeRoom
		)
	) {
		return;
	}
	const refresh = ++_outputRefreshSerial;
	if (nativeRoom !== undefined) _nativeRoomOutputId = nativeRoom;
	mixerState.headphones.outputs = listing.outputs;
	mixerState.headphones.inputs = listing.inputs;
	const shownMasterBefore = mixerState.headphones.selected_master_output_device_id;
	const previousMasterId = mixerState.headphones.selected_master_output_device_id;
	const previousCueId = mixerState.headphones.selected_output_device_id;
	const previousBoothId = mixerState.booth.selected_output_device_id;
	const previousInputId = mixerState.headphones.selected_input_device_id;
	if (previousMasterId !== null && !listing.outputs.some((output) => output.id === previousMasterId)) {
		_setRoutingRefusal({
			bus: 'master',
			device_id: previousMasterId,
			message: _staleDeviceMessage('master', previousMasterId),
			code: 'invalid'
		}, false, 'stale');
	}
	if (previousCueId !== null && !listing.outputs.some((output) => output.id === previousCueId)) {
		_setRoutingRefusal({
			bus: 'cue',
			device_id: previousCueId,
			message: _staleDeviceMessage('cue', previousCueId),
			code: 'invalid'
		}, false, 'stale');
	}
	if (previousInputId !== null && !listing.inputs.some((input) => input.id === previousInputId)) {
		_setRoutingRefusal({
			bus: 'input',
			device_id: previousInputId,
			message: _staleDeviceMessage('input', previousInputId),
			code: 'invalid'
		}, false, 'stale');
	}
	if (previousCueId !== null) _rememberedCueId = previousCueId;
	if (previousBoothId !== null) _rememberedBoothId = previousBoothId;
	const reconciled = reconcileHeadphoneOutputRefresh(
		mixerState.headphones.active,
		mixerState.headphones.selected_output_device_id,
		mixerState.headphones.outputs
	);
	mixerState.headphones.active = reconciled.active;
	mixerState.headphones.selected_output_device_id = reconciled.selected_output_device_id;
	const assignment = dualSinkAssignment({
		outputs: mixerState.headphones.outputs,
		selectedCueId: mixerState.headphones.selected_output_device_id,
		selectedMasterId: mixerState.headphones.selected_master_output_device_id,
		selectedBoothId: mixerState.booth.selected_output_device_id,
		currentRoomId: _nativeCueSink === null ? undefined : _nativeRoomOutputId
	});
	// AUDFID-01: a CUE that now shares MAIN's output is dropped from the live
	// route (the saved CUE is kept), never turned into an automatic split.
	if (assignment.cueRefusal !== undefined) {
		mixerState.headphones.selected_output_device_id = null;
		mixerState.headphones.routes.cue = { state: 'default', selected: false };
	}
	mixerState.headphones.selected_master_output_device_id = assignment.masterId;
	mixerState.booth.selected_output_device_id = assignment.boothId;
	// A MAIN pick still in flight is retired: it must not republish, or
	// fail, a MAIN this device change replaced. A sounding Test is cut too,
	// even when nothing re-pins (MAIN cleared to the system default).
	if (assignment.masterId !== shownMasterBefore) {
		_masterSelectSerial += 1;
		_outputMoveStarted();
	}
	if (assignment.masterId === null) {
		mixerState.headphones.routes.master = { state: 'default', selected: false };
		// The live room may still be bound to the vanished sink: move it to the
		// system default (counted, reopened, failed closed) before a Test trusts it.
		if (shownMasterBefore !== null && _outputContext !== null)
			_reassertShownMasterSink(_landedMasterSinkId, _outputContext);
	}
	const cueSafeForRestore = rememberedCueIdForRestore({
		outputs: mixerState.headphones.outputs,
		rememberedCueId: _rememberedCueId,
		liveCueId: mixerState.headphones.selected_output_device_id,
		liveCueAssignment: assignment,
		selectedMasterId: mixerState.headphones.selected_master_output_device_id,
		currentRoomId: _nativeCueSink === null ? undefined : _nativeRoomOutputId
	});
	const plan = pinnedSinkReapplyPlan({
		previousMasterId,
		nextMasterId: assignment.masterId,
		previousCueId,
		nextCueId: mixerState.headphones.selected_output_device_id,
		rememberedCueId: cueSafeForRestore,
		cueClearedByOperator: _cueClearedByOperator,
		previousBoothId,
		nextBoothId: assignment.boothId,
		rememberedBoothId: assignment.boothRefusal === undefined ? _rememberedBoothId : null,
		boothClearedByOperator: _boothClearedByOperator,
		outputs: mixerState.headphones.outputs
	});
	if (plan.keepTwoOutputs) {
		_setOutputMode('two_outputs', 'device_change');
	}
	if (plan.restoreCue && cueSafeForRestore !== null) {
		mixerState.headphones.selected_output_device_id = cueSafeForRestore;
		mixerState.headphones.active = true;
	}
	if (plan.restoreBooth && _rememberedBoothId !== null) {
		mixerState.booth.selected_output_device_id = _rememberedBoothId;
	}
	const inputStillPresent =
		mixerState.headphones.selected_input_device_id !== null &&
		mixerState.headphones.inputs.some(
			(input) => input.id === mixerState.headphones.selected_input_device_id
		)
			? mixerState.headphones.selected_input_device_id
			: null;
	mixerState.headphones.selected_input_device_id =
		inputStillPresent ?? preferredAudioInputDeviceId(devices);
	// A failed reopen's retry error stands until a reopen succeeds.
	mixerState.headphones.error = _mainReopenError;
	// A device change that cleared CUE must update what a failing pick rolls back to.
	if (_cuePicksInFlight === 0) _noteLandedCue();
	_ioDeviceAccessAttempts += 1;
	const access = ioDeviceAccessForListing({
		listing,
		permission,
		outputPinning: _outputPinningIsSupported()
	});
	// A withheld listing proves nothing about which devices are present, so
	// the saved picks are only compared against a real one.
	if (access.status === 'listed') {
		access.notices.push(
			...savedIoDeviceNotices({
				saved: _savedOutputs(),
				outputs: listing.outputs,
				selectedMasterId: mixerState.headphones.selected_master_output_device_id,
				selectedCueId: mixerState.headphones.selected_output_device_id,
				selectedBoothId: mixerState.booth.selected_output_device_id
			})
		);
	}
	const repaired = masterRepairedFromCue({
		previousMasterId,
		cueId: assignment.cueId,
		nextMasterId: assignment.masterId,
		autoPinnedMaster: assignment.autoPinnedMaster
	});
	if (repaired !== null) {
		const label = (id: string): string =>
			mixerState.headphones.outputs.find((output) => output.id === id)?.label ?? id;
		const message = `MAIN output was on the headphone CUE device ${label(repaired.from)}; moved MAIN to ${label(repaired.to)} so the room can hear the mix.`;
		access.notices.push(message);
		recordPerfEvent('main-output-repaired-from-cue', message, null, 'warn');
	}
	if (assignment.cueRefusal !== undefined) {
		_setRoutingRefusal({
			bus: 'cue',
			device_id: previousCueId ?? mixerState.headphones.selected_master_output_device_id ?? '',
			message: assignment.cueRefusal,
			code: 'invalid'
		}, true, 'collision');
	}
	if (assignment.boothRefusal !== undefined) {
		_setRoutingRefusal({
			bus: 'booth',
			device_id: previousBoothId ?? '',
			message: assignment.boothRefusal,
			code: 'invalid'
		}, true, 'collision');
	}
	// A returned device or a moved-off collision no longer justifies its refusal.
	_clearResolvedRoutingRefusals();
	mixerState.headphones.device_access = access;
	applyHeadphoneMix();
	try {
		await _reapplyPinnedSinks(monitorSource ?? _lastMonitorSource, plan);
		_assertCurrentHeadphoneOperation(generation, null);
		// Persist only once the repaired MAIN is actually pinned, so a saved
		// conflicting assignment cannot come back on the next launch.
		if (repaired !== null) _rememberSavedOutput('master', repaired.to);
	} catch (error) {
		_assertCurrentHeadphoneOperation(generation, null);
		throw _headphoneError('headphone output enumeration failed', error);
	}
}

/** Must be called from a visible user gesture. Uses the browser output
 * chooser when `selectAudioOutput` exists AND the call actually succeeds;
 * a gated chooser (`NotSupportedError`) is treated as missing and falls
 * through. Otherwise enumerates sinks so the operator can pick headphones,
 * unlocking the names with a short-lived getUserMedia on the built-in mic
 * (not a Bluetooth headset mic) ONLY when that would actually help -- see
 * `labelUnlockDecision`. A declined microphone, a cancelled chooser, and a
 * blocked output prompt are supported states, not acquisition failures. */
export async function acquireHeadphoneOutput(monitorSource: MonitorSource): Promise<void> {
	const generation = _headphoneGeneration;
	try {
		if (nativeCueSinkAvailable()) {
			// The shell names every output itself, so outputs need no unlock.
			// The webview's inputs (AUDIO IN, the calibration mic) still do when
			// it withholds them, and this press is the operator's consent.
			await refreshHeadphoneOutputs(monitorSource);
			_assertCurrentHeadphoneOperation(generation, null);
			// A declined or absent microphone only leaves the inputs unnamed: the
			// outputs are already named, so cue picking below still runs.
			if (
				mixerState.headphones.device_access.status !== 'listed' &&
				(await _unlockWebviewInputs(generation))
			) {
				await refreshHeadphoneOutputs(monitorSource);
				_assertCurrentHeadphoneOperation(generation, null);
			}
			await _autoSelectSoleBluetoothCue(monitorSource, generation);
			return;
		}
		const kind = _probeAcquisitionKind();
		if (kind === 'unsupported') {
			requireHeadphoneDeviceApi();
		}
		if (kind === 'chooser') {
			try {
				const device = await withHeadphoneOperationTimeout(
					'selectAudioOutput',
					_requireHeadphoneOutputAcquisitionApi().selectAudioOutput()
				);
				_assertCurrentHeadphoneOperation(generation, null);
				mixerState.headphones.outputs = mergeHeadphoneOutput(mixerState.headphones.outputs, device);
				await selectHeadphoneOutput(device.deviceId, monitorSource);
				_assertCurrentHeadphoneOperation(generation, null);
				return;
			} catch (error) {
				if (headphonePromptDenied(error)) {
					_acceptPromptDenied(generation, error, _promptDeniedNotice(error, 'chooser'));
					return;
				}
				if (!audioOutputChooserIsUnsupported(error)) throw error;
				// Function exists, runtime cannot run it. Same capability as
				// Chrome without selectAudioOutput: enumerate then unlock labels.
			}
		}
		const mediaDevices = requireHeadphoneDeviceApi();
		// List first: a hung or denied permission prompt must never leave the I/O
		// selects empty, so the unlabelled devices are always selectable and the
		// unlock refusal is named afterwards rather than emptying the menu.
		await refreshHeadphoneOutputs(monitorSource);
		_assertCurrentHeadphoneOperation(generation, null);
		const namesWithheld = mixerState.headphones.device_access.status !== 'listed';
		const decision = labelUnlockDecision(await _microphonePermissionState(), namesWithheld);
		_assertCurrentHeadphoneOperation(generation, null);
		if (decision === 'declined') {
			// Not an error: nothing failed, the operator chose this. Saying so here
			// and returning leaves the unlabelled sinks selectable and never opens
			// a stream the browser would refuse anyway.
			mixerState.headphones.error = MIC_DECLINED_NOTICE;
			return;
		}
		if (decision === 'ask') {
			try {
				await _unlockHeadphoneOutputLabels(mediaDevices);
			} catch (error) {
				if (microphoneIsMissing(error)) {
					// A machine with no microphone is the `declined` case with the
					// choice taken out of the operator's hands: the sinks listed
					// above stay selectable, their names stay hidden, and nothing
					// here failed. Any other rejection still travels.
					_assertCurrentHeadphoneOperation(generation, null);
					mixerState.headphones.error = MIC_ABSENT_NOTICE;
					return;
				}
				if (headphonePromptDenied(error)) {
					// Live prompt refusal is the same state as Permissions API
					// `denied`: the operator said no (or the page is not allowed
					// to ask). It is not an acquisition fault and must not become
					// a Sentry error (OPEN-DJ-BE-6N).
					_acceptPromptDenied(generation, error, _promptDeniedNotice(error, 'mic'));
					return;
				}
				throw error;
			}
			_assertCurrentHeadphoneOperation(generation, null);
		}
		await refreshHeadphoneOutputs(monitorSource);
		_assertCurrentHeadphoneOperation(generation, null);
		await _autoSelectSoleBluetoothCue(monitorSource, generation);
	} catch (error) {
		_assertCurrentHeadphoneOperation(generation, null);
		throw _headphoneError('headphone output acquisition failed', error);
	}
}

/**
 * IOPIN-14, `request` mode only (the dev server): name the devices when I/O
 * opens, asking for the microphone grant the browser needs IF it has never
 * been asked.
 *
 * The request is made only when the Permissions API answers `prompt`. A
 * `granted` origin lists without a stream and so without a prompt, which is
 * what makes this a once-per-origin question; `denied`, and a browser with no
 * such permission to query, are left to the named state and its button.
 *
 * Unlike `acquireHeadphoneOutput` this never selects a device: opening I/O
 * changes no route (IOPIN-03). The stream is stopped as soon as it opens.
 */
export async function requestIoDeviceNames(monitorSource?: MonitorSource): Promise<void> {
	const generation = _headphoneGeneration;
	await refreshHeadphoneOutputs(monitorSource);
	_assertCurrentHeadphoneOperation(generation, null);
	if (mixerState.headphones.device_access.status !== 'permission_needed') return;
	const permission = await _microphonePermissionState();
	_assertCurrentHeadphoneOperation(generation, null);
	if (permission !== 'prompt') return;
	let requestError: unknown = null;
	try {
		await _unlockHeadphoneOutputLabels(requireHeadphoneDeviceApi());
	} catch (error) {
		requestError = error;
	}
	_assertCurrentHeadphoneOperation(generation, null);
	// List again whatever the answer was: a grant names the devices, a refusal
	// turns the state into `permission_denied` with how to re-allow.
	await refreshHeadphoneOutputs(monitorSource);
	_assertCurrentHeadphoneOperation(generation, null);
	if (requestError === null || ioDeviceAccessRequestWasNotGranted(requestError)) return;
	if (microphoneIsMissing(requestError)) {
		mixerState.headphones.error = MIC_ABSENT_NOTICE;
		return;
	}
	// Recorded on the panel and in the diagnostic ring, not thrown: the listing
	// above is the state, and this is why it is still withheld.
	_headphoneError('audio device access request failed', requestError);
}

/** CUEOUT-22: ask the webview for the microphone grant that names its inputs.
 * False when nothing was opened. A declined or absent microphone sets no
 * error: the panel's access state already says why AUDIO IN is unnamed, and
 * the MIC_* notices talk about hidden OUTPUT names, which the shell names. */
async function _unlockWebviewInputs(generation: number): Promise<boolean> {
	const decision = labelUnlockDecision(await _microphonePermissionState(), true);
	_assertCurrentHeadphoneOperation(generation, null);
	if (decision === 'declined') return false;
	// AUDFID-04: the name unlock opens a microphone too, so it passes the same
	// gate as every Mac app mic (CUEOUT-8393): while MAIN plays the inputs stay
	// unnamed and the refusal is logged, instead of risking a silent MAIN.
	const roomSignal = mixerState.headphones.signals.master;
	const refusal = micOpenRefusal({
		macAppWebview: true,
		masterRms: roomSignal.state === 'measured' ? roomSignal.rms : null
	});
	if (refusal !== null) {
		recordPerfEvent('mic-open-refused', `input name unlock: ${refusal}`, null, 'warn');
		return false;
	}
	try {
		await _unlockHeadphoneOutputLabels(requireHeadphoneDeviceApi());
	} catch (error) {
		if (!microphoneIsMissing(error)) throw error;
		_assertCurrentHeadphoneOperation(generation, null);
		return false;
	}
	_assertCurrentHeadphoneOperation(generation, null);
	return true;
}

async function _autoSelectSoleBluetoothCue(
	monitorSource: MonitorSource,
	generation: number
): Promise<void> {
	const candidate = cueOutputAutoSelectCandidate(
		mixerState.headphones.outputs,
		mixerState.headphones.selected_output_device_id
	);
	if (candidate === null) return;
	await selectHeadphoneOutput(candidate, monitorSource);
	_assertCurrentHeadphoneOperation(generation, null);
}

/** AUDFID-01: throw the same-output refusal for a CUE pick that would land
 * on MAIN's output (the pinned MAIN, or in the Mac app the room's output). */
function _assertCueNotOnMainOutput(cueId: string): void {
	const boothId = mixerState.booth.selected_output_device_id;
	if (boothId !== null && sameOutputDevice(mixerState.headphones.outputs, boothId, cueId)) {
		const label =
			mixerState.headphones.outputs.find((output) => output.id === boothId)?.label ?? boothId;
		const refusal = sameDeviceBoothRefusalText('HEADPHONE CUE', label);
		_refuseRouting('cue', cueId, refusal, 'invalid', 'collision');
	}
	const assignment = dualSinkAssignment({
		outputs: mixerState.headphones.outputs,
		selectedCueId: cueId,
		selectedMasterId: mixerState.headphones.selected_master_output_device_id,
		currentRoomId: _nativeCueSink === null ? undefined : _nativeRoomOutputId
	});
	if (assignment.cueRefusal === undefined) return;
	_refuseRouting('cue', cueId, assignment.cueRefusal, 'invalid', 'collision');
}

/** CUEOUT-13: pin or clear the independent room-mix BOOTH sink. */
export async function selectBoothOutput(
	deviceId: string,
	monitorSource: MonitorSource
): Promise<void> {
	const refusalRevision = _routingRefusalRevision;
	if (typeof deviceId !== 'string') throw new TypeError('booth output device id must be a string');
	if (deviceId === '') {
		const ctx = _headphoneNodes?.boothContext ?? null;
		_outputMoveStarted();
		if (ctx !== null && ctx.state === 'running') {
			await withHeadphoneOperationTimeout('booth silence', ctx.suspend());
		}
		if (_headphoneNodes !== null) _headphoneNodes.boothDeviceId = null;
		mixerState.booth.selected_output_device_id = null;
		mixerState.booth.route = { state: 'default', selected: false };
		_rememberedBoothId = null;
		_boothClearedByOperator = true;
		_rememberSavedOutput('booth', null);
		_clearResolvedRoutingRefusals();
		return;
	}
	if (deviceId.trim() === '')
		throw new TypeError('booth output device id must be empty or non-blank');
	if (nativeCueSinkAvailable()) {
		_refuseRouting(
			'booth',
			deviceId,
			'BOOTH output is unavailable in the Mac app because its native output bridge currently supports HEADPHONE CUE only.',
			'unsupported'
		);
	}
	_requireOutputSelectionApi();
	_assertListedDevice('booth', deviceId, mixerState.headphones.outputs);
	assertHeadphoneOutputSelection(deviceId, mixerState.headphones.outputs);
	const assignment = dualSinkAssignment({
		outputs: mixerState.headphones.outputs,
		selectedCueId: mixerState.headphones.selected_output_device_id,
		selectedMasterId: mixerState.headphones.selected_master_output_device_id,
		selectedBoothId: deviceId
	});
	if (assignment.boothRefusal !== undefined) {
		_refuseRouting('booth', deviceId, assignment.boothRefusal, 'invalid', 'collision');
	}
	const previous = mixerState.booth.selected_output_device_id;
	const { context, masterGain } = monitorSource();
	const nodes = ensureHeadphoneGraph(context, masterGain);
	try {
		await _ensureBoothBridge(context, nodes);
		await _applyBoothSink(deviceId, nodes);
		mixerState.booth.selected_output_device_id = deviceId;
		mixerState.booth.route = { state: 'selected', selected: true };
		_rememberedBoothId = deviceId;
		_boothClearedByOperator = false;
		_rememberSavedOutput('booth', deviceId);
		_clearRoutingRefusal('booth', refusalRevision);
		_clearResolvedRoutingRefusals();
		_lastMonitorSource = monitorSource;
	} catch (error) {
		mixerState.booth.selected_output_device_id = previous;
		mixerState.booth.route = { state: 'failed', selected: previous !== null };
		throw _headphoneError('booth output selection failed', error);
	}
}

export async function selectHeadphoneOutput(
	deviceId: string,
	monitorSource: MonitorSource
): Promise<void> {
	const generation = _headphoneGeneration;
	const previousId = mixerState.headphones.selected_output_device_id;
	const previousActive = mixerState.headphones.active;
	const previousMode = mixerState.headphones.output_mode;
	const refusalRevision = _routingRefusalRevision;
	_assertListedDevice('cue', deviceId, mixerState.headphones.outputs);
	assertHeadphoneOutputSelection(deviceId, mixerState.headphones.outputs);
	_assertCueNotOnMainOutput(deviceId);
	// AIRPLAY-MAIN-01: refused before the try, like CUEOUT-26's MAIN refusal,
	// so the live CUE route is never marked failed by a pick that cannot work.
	_refuseRoutingOnThrow('cue', deviceId, () =>
		assertCueNotWirelessDelayed(deviceId, mixerState.headphones.outputs)
	);
	let nodes: HeadphoneNodes | null = null;
	/** This pick's CUE serial; null until it is a pick (validated, not a no-op). */
	let cueSerial: number | null = null;
	const cueSuperseded = (): boolean => cueSerial !== null && cueSerial !== _cueSelectSerial;
	try {
		_requireOutputSelectionApi();
		assertHeadphoneOutputSelection(deviceId, mixerState.headphones.outputs);
		const plan = cueOutputChangePlan({
			currentCueId: previousId,
			nextCueId: deviceId,
			currentActive: previousActive
		});
		if (plan.skip) {
			const live = _headphoneNodes;
			if (live !== null && mixerState.headphones.active) _startHeadphoneLiveness(live);
			_clearRoutingRefusal('cue', refusalRevision);
			_clearResolvedRoutingRefusals();
			return;
		}
		// The first of overlapping picks notes what it found; later ones keep
		// what the last published CUE left, not an older pick's optimistic one.
		if (_cuePicksInFlight === 0 || _cueRollback === null) _noteLandedCue();
		cueSerial = ++_cueSelectSerial;
		_cuePicksInFlight += 1;
		mixerState.headphones.selected_output_device_id = deviceId;
		_setOutputMode('two_outputs', 'cue_pick');
		mixerState.headphones.split_reason = null;
		mixerState.headphones.error = null;
		const { context, masterGain } = monitorSource();
		nodes = ensureHeadphoneGraph(context, masterGain);
		await _ensureCueBridge(context, nodes);
		if (plan.applyMixBeforePlay) applyHeadphoneMix();
		const liveNodes = nodes;
		const assignment = dualSinkAssignment({
			outputs: mixerState.headphones.outputs,
			selectedCueId: deviceId,
			selectedMasterId: mixerState.headphones.selected_master_output_device_id,
			currentRoomId: _nativeCueSink === null ? undefined : _nativeRoomOutputId
		});
		const cueReady = (async () => {
			await _applyCueSink(deviceId, liveNodes);
			_assertCurrentHeadphoneOperation(generation, liveNodes);
		})();
		const masterReady = (async () => {
			if (!plan.pinMasterInParallel) return;
			if (assignment.autoPinnedMaster && assignment.masterId !== null) {
				try {
					await selectMasterOutput(assignment.masterId, monitorSource);
					_assertCurrentHeadphoneOperation(generation, nodes);
				} catch (error) {
					mixerState.headphones.error = _detail(error);
				}
			}
		})();
		await Promise.all([cueReady, masterReady]);
		// A newer CUE pick (ordinary or split) started meanwhile: it owns the
		// route, the mode and the saved CUE, so this one publishes nothing.
		if (cueSuperseded()) return;
		const transaction = headphoneReselectionResult(true);
		if (!transaction.replaceCurrentElement || !transaction.publishSelection) {
			throw new Error('accepted headphone sink pin did not produce a complete publish transaction');
		}
		mixerState.headphones.selected_output_device_id = deviceId;
		mixerState.headphones.active = true;
		mixerState.headphones.routes.cue = { state: 'selected', selected: true };
		_setOutputMode('two_outputs', 'cue_pick');
		_rememberedCueId = deviceId;
		_cueClearedByOperator = false;
		_rememberSavedOutput('cue', deviceId);
		_noteLandedCue();
		applyHeadphoneMix();
		_lastMonitorSource = monitorSource;
		_startHeadphoneLiveness(nodes);
		_clearRoutingRefusal('cue', refusalRevision);
		_clearResolvedRoutingRefusals();
	} catch (error) {
		if (cueSerial === null) {
			throw error;
		}
		if (cueSuperseded()) {
			recordPerfEvent('cue-output-select-superseded-failure', _detail(error), null, 'warn');
			return;
		}
		// A teardown retired it: the routes it would roll back belong to the
		// mount that replaced it, so it rejects as stale and writes nothing.
		_assertCurrentHeadphoneOperation(generation, null);
		const back = _cueRollback ?? { id: previousId, active: previousActive, mode: previousMode };
		mixerState.headphones.selected_output_device_id = back.id;
		mixerState.headphones.active = back.active;
		_setOutputMode(back.mode, 'cue_pick_rollback');
		mixerState.headphones.routes.cue = { state: 'failed', selected: back.id !== null };
		_assertCurrentHeadphoneOperation(generation, nodes);
		throw _headphoneError('headphone output selection failed', error);
	} finally {
		if (cueSerial !== null) _cueWorkSettled(cueSuperseded(), generation);
	}
}

/** Silence a cue context as CUE work held until the browser's suspend itself
 * settles, even past the operation timeout: a suspend that lands after a newer
 * CUE pick is then corrected, never left silencing that pick. */
/** Close the native CUE as counted CUE work, like `_suspendCueAsWork`. The
 * close is a landing: once it lands the CUE is open nowhere, even if a newer
 * pick's open landed first, so the settle that follows reopens the CUE shown. */
function _closeNativeCueAsWork(
	nodes: Pick<HeadphoneNodes, 'cueDeviceId'>,
	native: Pick<NativeCueSinkClient, 'close'>
): Promise<void> {
	_cuePicksInFlight += 1;
	const closing = native.close().then(() => {
		nodes.cueDeviceId = null;
	});
	_settleCueWorkWhen(closing, _cueSelectSerial, _headphoneGeneration);
	return withHeadphoneOperationTimeout('native cue close', closing);
}

function _suspendCueAsWork(ctx: { suspend(): Promise<void> }): Promise<void> {
	_cuePicksInFlight += 1;
	const suspending = ctx.suspend();
	_settleCueWorkWhen(suspending, _cueSelectSerial, _headphoneGeneration);
	return withHeadphoneOperationTimeout('cue silence', suspending);
}

/** One unit of CUE sink work (a pick, or a correction) settled. Once none is
 * in flight, and if any was superseded, correct the sink to the menu. */
function _cueWorkSettled(superseded: boolean, generation: number): void {
	// Only the current mount's work is counted: a teardown zeroes the count, so
	// a retired mount's work, even one that never settles, holds nothing here.
	if (generation !== _headphoneGeneration) return;
	_cuePicksInFlight -= 1;
	if (superseded) _staleCuePickGeneration = generation;
	if (_cuePicksInFlight > 0) return;
	// Whichever mount's work settles last, the current mount's stale work is
	// corrected; a retired mount's staleness is dropped with that mount.
	const stale = _staleCuePickGeneration;
	_staleCuePickGeneration = null;
	if (stale !== null && stale === _headphoneGeneration) _reconcileCueSink();
}

/**
 * Superseded CUE picks have settled. Their browser sink work still landed in
 * call order, so a stale rollback (to the device that pick started from) or a
 * stale resume (of a cue context a split suspended) can land after the newest
 * pick. Once no pick is in flight, put the cue context back where the menu says.
 */
function _reconcileCueSink(): void {
	const nodes = _headphoneNodes;
	const ctx = nodes?.cueContext ?? null;
	// The Mac shell's native CUE has no cue context: it is open on
	// `cueDeviceId`, or closed (null).
	const native = nodes?.nativeCue ?? null;
	if (nodes === null || (ctx === null && native === null)) return;
	const shown = mixerState.headphones.selected_output_device_id;
	const fail = (error: unknown): void => {
		recordPerfEvent('cue-output-reassert-failed', _detail(error), null, 'error');
	};
	// Counted like a pick: a pick that starts while this correction is pending
	// makes it stale, so whatever it leaves landing after that pick (a rollback,
	// a suspend) is corrected in turn.
	const serial = _cueSelectSerial;
	const generation = _headphoneGeneration;
	const settled = (): void => _cueWorkSettled(serial !== _cueSelectSerial, generation);
	if (shown === null || !mixerState.headphones.active) {
		// A split, or a CUE that is not playing: no second output may sound.
		const mute = shown !== null || mixerState.headphones.output_mode === 'split_cable';
		if (mute && native !== null && nodes.cueDeviceId !== null)
			void _closeNativeCueAsWork(nodes, native).catch(fail);
		else if (mute && ctx !== null && ctx.state === 'running')
			void _suspendCueAsWork(ctx).catch(fail);
		return;
	}
	// On the CUE shown and sounding: nothing to correct. One a stale suspend
	// silenced (or a stale native close closed) is re-applied, which reopens it.
	if (nodes.cueDeviceId === shown && (native !== null || ctx?.state !== 'suspended')) return;
	_cuePicksInFlight += 1;
	void _applyCueSink(shown, nodes)
		.catch((error: unknown) => {
			fail(error);
			// Not retried: say so, unless a newer pick owns the CUE by now.
			if (serial === _cueSelectSerial && generation === _headphoneGeneration) {
				mixerState.headphones.error = `CUE did not follow the last switch (${_detail(error)}). Pick the CUE device again.`;
			}
		})
		.finally(settled);
}

export async function selectMasterOutput(
	deviceId: string,
	monitorSource: MonitorSource
): Promise<void> {
	const generation = _headphoneGeneration;
	const previousId = mixerState.headphones.selected_master_output_device_id;
	const refusalRevision = _routingRefusalRevision;
	_assertListedDevice('master', deviceId, mixerState.headphones.outputs);
	assertHeadphoneOutputSelection(deviceId, mixerState.headphones.outputs);
	// CUEOUT-26: refused before the try, so a refusal never marks the live
	// MAIN route failed; the current MAIN keeps playing. A refusal is not a
	// pick, so it takes no serial and supersedes nothing.
	_refuseRoutingOnThrow('master', deviceId, () =>
		assertMasterCanSound(deviceId, mixerState.headphones.outputs)
	);
	const cueId = mixerState.headphones.selected_output_device_id;
	const boothId = mixerState.booth.selected_output_device_id;
	if (boothId !== null && sameOutputDevice(mixerState.headphones.outputs, deviceId, boothId)) {
		const label =
			mixerState.headphones.outputs.find((output) => output.id === boothId)?.label ?? boothId;
		const refusal = sameDeviceBoothRefusalText('MAIN', label);
		_refuseRouting('master', deviceId, refusal, 'invalid', 'collision');
	}
	if (
		mixerState.headphones.output_mode === 'two_outputs' &&
		cueId !== null &&
		sameOutputDevice(mixerState.headphones.outputs, deviceId, cueId)
	) {
		// CUEOUT-25 / AUDFID-01: MAIN on the CUE's own output is refused before
		// the try, so the live MAIN route is never failed and keeps playing. It
		// is never turned into split cue: that is only the operator's own mode.
		const label =
			mixerState.headphones.outputs.find((output) => output.id === cueId)?.label ?? cueId;
		const refusal = sameDeviceCueRefusalText(label, 'MAIN');
		_refuseRouting('master', deviceId, refusal, 'invalid', 'collision');
	}
	// Ordering: validate, THEN take the serial, THEN cause side effects. After
	// every await the pick asks whether it is still current BEFORE it publishes
	// anything (route, error, saved output, rollback). A superseded pick
	// publishes nothing but always logs a failure it hit; the newer pick owns
	// the menu and the room, and its own reopen resumes a room an older pick
	// left suspended (see _reopenRoomOutput). A teardown rejects the pick as
	// stale and undoes its optimistic menu write.
	let serial: number | null = null;
	/** The MAIN route as this pick's optimistic menu write found it. */
	let routeAtWrite: object | null = null;
	/** A re-pick of the landed MAIN: its failures never fail the live route. */
	let repeatPick = false;
	const superseded = (): boolean => serial !== _masterSelectSerial;
	const logSuperseded = _logSupersededPick;
	try {
		_requireOutputSelectionApi();
		assertHeadphoneOutputSelection(deviceId, mixerState.headphones.outputs);
		serial = ++_masterSelectSerial;
		// A repeat only when the sink is known to be on the shown MAIN: a shown
		// pick whose own move and a newer pick both failed left the sink on the
		// device before it, and with no landing since a remount the new room
		// plays on the OS default whatever the menu shows, so it is moved.
		const landed = _landedMasterSinkId;
		if (
			_masterMovesPending() === 0 &&
			landed !== null &&
			sameOutputDevice(mixerState.headphones.outputs, landed, deviceId) &&
			sinkSelectIsNoop(previousId, deviceId, previousId !== null)
		) {
			repeatPick = true;
			const { context } = monitorSource();
			// Same menu row again, with no move pending. setSinkId stays skipped
			// (OUT-change lag), but the stream may already be dead. Re-assert the
			// Mac app's OS default, then reopen. This must not fail the live
			// route: that is the trap that made a second pick unable to bring
			// audio back. It is how the operator answers "Pick the device again",
			// so a clean reopen clears that error.
			let failure: string | null = null;
			if (nativeCueSinkAvailable()) {
				// Counted like any move: a newer pick that lands while this
				// re-assert is pending must not trust the sink to stay put.
				const endMainMove = _beginMasterMove();
				try {
					await _moveMasterSink(deviceId, context);
				} catch (error) {
					failure = _detail(error);
				} finally {
					endMainMove();
				}
				if (superseded()) {
					// This re-assert may have landed after the newer pick's move:
					// put the sink back on the device the menu shows.
					if (failure !== null) logSuperseded(failure);
					_correctLateSinkMove(_landedMasterSinkId, context, generation);
					return;
				}
			}
			const reopenFailure = await _reopenRoomOutput(context);
			if (superseded()) {
				if (failure !== null) logSuperseded(failure);
				if (reopenFailure !== null) logSuperseded(reopenFailure);
				return;
			}
			_assertCurrentHeadphoneOperation(generation, null);
			// Each failure is recorded as itself; the re-assert's is shown first,
			// since a reopen cannot help a room still pinned to the wrong default.
			if (failure !== null)
				recordPerfEvent('master-output-reassert-failed', failure, null, 'error');
			if (reopenFailure !== null)
				recordPerfEvent('master-output-reopen-failed', reopenFailure, null, 'error');
			const shown =
				failure !== null && reopenFailure !== null
					? `${failure}; reopen: ${reopenFailure}`
					: (failure ?? reopenFailure);
			if (shown !== null) {
				_publishReopenFailure(shown, true);
			} else {
				_publishMasterSink(context);
				mixerState.headphones.error = null;
				_clearRoutingRefusal('master', refusalRevision);
				_clearResolvedRoutingRefusals();
			}
			return;
		}
		const { context, masterGain } = monitorSource();
		mixerState.headphones.selected_master_output_device_id = deviceId;
		routeAtWrite = mixerState.headphones.routes.master;
		ensureHeadphoneGraph(context, masterGain);
		const endMainMove = _beginMasterMove();
		try {
			await _moveMasterSink(deviceId, context);
		} finally {
			endMainMove();
		}
		if (superseded()) {
			_correctLateSinkMove(deviceId, context, generation);
			return;
		}
		_assertCurrentHeadphoneOperation(generation, null);
		const reopenFailure = await _reopenRoomOutput(context);
		if (superseded()) {
			if (reopenFailure !== null) logSuperseded(reopenFailure);
			return;
		}
		_assertCurrentHeadphoneOperation(generation, null);
		// Published after the last await, so nothing that lands while the
		// reopen is pending (a refused pick writing 'failed') outlives it.
		_publishMasterSink(context);
		_lastMonitorSource = monitorSource;
		mixerState.headphones.selected_master_output_device_id = deviceId;
		if (reopenFailure === null) mixerState.headphones.error = null;
		else _publishReopenFailure(reopenFailure);
		_rememberSavedOutput('master', deviceId);
		if (reopenFailure === null) _clearRoutingRefusal('master', refusalRevision);
		_clearResolvedRoutingRefusals();
	} catch (error) {
		if (error instanceof IoRoutingRefusalError) throw error;
		if (serial !== null && superseded()) {
			logSuperseded(_detail(error));
			// This move failed, so a correction an older landing deferred
			// behind it is all that can bring the sink back to the menu.
			_settleDeferredReassert();
			return;
		}
		if (generation !== _headphoneGeneration) {
			// A teardown retired it (IOPIN-12): undo its own optimistic menu write
			// so nothing it started is left shown, but only while that write is
			// still what the menu shows and no MAIN route was published since it.
			// A route a new mount set up is never rolled back or failed.
			if (
				routeAtWrite !== null &&
				mixerState.headphones.routes.master === routeAtWrite &&
				mixerState.headphones.selected_master_output_device_id === deviceId
			) {
				mixerState.headphones.selected_master_output_device_id = previousId;
			}
			_assertCurrentHeadphoneOperation(generation, null);
		}
		// A re-pick wrote nothing and owns a live route: only its error surfaces.
		if (repeatPick) throw _headphoneError('master output selection failed', error);
		// The newest pick failed: undo its optimistic menu write.
		mixerState.headphones.selected_master_output_device_id = previousId;
		if (mixerState.headphones.routes.master.state !== 'unsupported') {
			mixerState.headphones.routes.master = { state: 'failed', selected: previousId !== null };
		}
		_assertCurrentHeadphoneOperation(generation, null);
		throw _headphoneError('master output selection failed', error);
	}
}

export async function selectAudioInput(deviceId: string): Promise<void> {
	const generation = _headphoneGeneration;
	const refusalRevision = _routingRefusalRevision;
	try {
		_assertListedDevice('input', deviceId, mixerState.headphones.inputs);
		assertHeadphoneOutputSelection(deviceId, mixerState.headphones.inputs);
		requireHeadphoneDeviceApi();
		_assertCurrentHeadphoneOperation(generation, null);
		mixerState.headphones.selected_input_device_id = deviceId;
		const chosen = mixerState.headphones.inputs.find((input) => input.id === deviceId);
		if (chosen !== undefined && inputLooksLikeHandsfree(chosen.label)) {
			mixerState.headphones.error = HANDSFREE_INPUT_NOTICE;
		} else {
			mixerState.headphones.error = null;
		}
		_clearRoutingRefusal('input', refusalRevision);
	} catch (error) {
		_assertCurrentHeadphoneOperation(generation, null);
		if (error instanceof IoRoutingRefusalError) throw error;
		throw _headphoneError('audio input selection failed', error);
	}
}

// ---------------------------------------------------------------- AUDFID-05 launch restore

export type LaunchOutputRestorePlan =
	| { kind: 'skip'; reason: string }
	/** `moveMain` false (AUDIO-DEVICE-07): the Mac app's MAIN is the macOS output,
	 * so the launch restores only the CUE and MAIN stays where macOS plays. */
	| { kind: 'restore'; master: SavedIoDevice; cue: SavedIoDevice; moveMain: boolean }
	| { kind: 'practice'; missing: SavedIoDevice[] };

/** AUDFID-05 (decided by the maintainer, Tue 3 Nov 2026): restore two_outputs on exactly
 * the saved MAIN and CUE when both are listed at launch; otherwise practice,
 * naming what is missing. A listing that could not be read (withheld names,
 * which only an input open would unlock) restores nothing: inputs are never
 * opened at launch (IOPIN-14). */
export function launchOutputRestorePlan(args: {
	saved: { master: SavedIoDevice | null; cue: SavedIoDevice | null };
	outputs: readonly HeadphoneOutput[];
	listed: boolean;
	/** AUDIO-DEVICE-07: MAIN is the macOS default output (the Mac app). */
	mainIsSystemOutput: boolean;
}): LaunchOutputRestorePlan {
	const { master, cue } = args.saved;
	if (master === null || cue === null)
		return { kind: 'skip', reason: 'no saved MAIN and CUE pair' };
	if (!args.listed)
		return { kind: 'skip', reason: 'the device list is not readable without opening an input' };
	const present = (device: SavedIoDevice): boolean =>
		args.outputs.some((output) => output.id === device.id);
	const missing = [master, cue].filter((device) => !present(device));
	if (missing.length > 0) return { kind: 'practice', missing };
	return { kind: 'restore', master, cue, moveMain: !args.mainIsSystemOutput };
}

export function launchRestoredText(mainLabel: string, cueLabel: string): string {
	return `Restored: MAIN ${mainLabel}, CUE ${cueLabel}`;
}

export function launchMissingText(missing: readonly SavedIoDevice[]): string {
	const names = missing.map((device) => device.label || device.id).join(' and ');
	return `Started in practice mode: saved ${missing.length === 1 ? 'device' : 'devices'} ${names} ${missing.length === 1 ? 'is' : 'are'} not connected.`;
}

let _launchRestoreRan = false;
/** Where the room was before the launch restore moved it, for Undo. */
let _roomBeforeLaunchRestore: string | null = null;

function _publishLaunchRestore(
	state: NonNullable<typeof mixerState.headphones.launch_restore>
): void {
	mixerState.headphones.launch_restore = state;
	recordPerfEvent(
		'launch-output-restore',
		`${state.status}: ${state.message}`,
		null,
		state.status === 'failed' ? 'error' : 'info'
	);
}

/** AUDFID-05: run once per session, after the mount listing. Never opens an
 * input; picks only outputs, through the ordinary MAIN and CUE picks. */
export async function restoreSavedOutputsAtLaunch(monitorSource: MonitorSource): Promise<void> {
	if (_launchRestoreRan) return;
	_launchRestoreRan = true;
	const plan = launchOutputRestorePlan({
		saved: _savedOutputs(),
		outputs: mixerState.headphones.outputs,
		listed: mixerState.headphones.device_access.status === 'listed',
		mainIsSystemOutput: mainFollowsSystemOutput()
	});
	const savedBooth = _savedOutputs().booth;
	switch (plan.kind) {
		case 'skip':
			_publishLaunchRestore({
				status: 'skipped',
				message: plan.reason,
				main_label: null,
				cue_label: null,
				missing: []
			});
			return;
		case 'practice': {
			// The default launch mode is already practice; the saved picks are kept
			// so the devices come back once they are connected and picked again.
			const message = launchMissingText(plan.missing);
			_publishLaunchRestore({
				status: 'practice',
				message,
				main_label: null,
				cue_label: null,
				missing: plan.missing.map((d) => d.label || d.id)
			});
			pushToast(message, 'warn');
			return;
		}
		case 'restore': {
			_roomBeforeLaunchRestore =
				mixerState.headphones.selected_master_output_device_id ?? _nativeRoomOutputId;
			try {
				// AUDIO-DEVICE-07: never move the macOS output at launch; the operator's
				// current macOS pick is MAIN (silver Tue 3 Nov 2026: HYPERBOOM came back
				// on every relaunch while the maintainer listened on his Sony headphones).
				if (plan.moveMain) await selectMasterOutput(plan.master.id, monitorSource);
				await selectHeadphoneOutput(plan.cue.id, monitorSource);
				if (
					!nativeCueSinkAvailable() &&
					savedBooth !== null &&
					mixerState.headphones.outputs.some((output) => output.id === savedBooth.id)
				) {
					await selectBoothOutput(savedBooth.id, monitorSource);
				}
			} catch (error) {
				const message = `Could not restore MAIN ${plan.master.label} and CUE ${plan.cue.label}: ${_detail(error)}`;
				_publishLaunchRestore({
					status: 'failed',
					message,
					main_label: plan.master.label,
					cue_label: plan.cue.label,
					missing: []
				});
				if (error instanceof IoRoutingRefusalError) {
					pushToast(error.refusal.message, 'warn', undefined, error, {}, 'performance:io:routing-refusal');
				} else {
					pushToast(message, 'error');
				}
				return;
			}
			const mainLabel = plan.moveMain ? plan.master.label : 'the macOS output';
			const message = launchRestoredText(mainLabel, plan.cue.label);
			_publishLaunchRestore({
				status: 'restored',
				message,
				main_label: mainLabel,
				cue_label: plan.cue.label,
				missing: []
			});
			pushToast(message, 'info', 15_000, undefined, {}, 'launch-output-restore', {
				label: 'Undo',
				handler: () => void undoLaunchOutputRestore(monitorSource)
			});
			return;
		}
		default: {
			const unhandled: never = plan;
			throw new Error(`unhandled launch restore plan: ${String(unhandled)}`);
		}
	}
}

/** AUDFID-05 Undo: back to practice (the CUE route closes) and the room back
 * on the output it played on before the restore, when that is still listed.
 * Agents reach the same end state with `output_mode: practice` and
 * `headphone_master_select`. */
export async function undoLaunchOutputRestore(monitorSource: MonitorSource): Promise<void> {
	const restored = mixerState.headphones.launch_restore;
	if (restored?.status !== 'restored')
		throw new Error('nothing to undo: the outputs were not restored at launch');
	setHeadphoneOutputMode('practice');
	const before = _roomBeforeLaunchRestore;
	if (
		before !== null &&
		before !== mixerState.headphones.selected_master_output_device_id &&
		mixerState.headphones.outputs.some((o) => o.id === before)
	) {
		await selectMasterOutput(before, monitorSource);
	}
	_publishLaunchRestore({ ...restored, status: 'undone', message: `Undone: ${restored.message}` });
}

/** Test seam: a remount in the same session never restores twice; tests reset. */
export function resetLaunchRestoreForTest(): void {
	_launchRestoreRan = false;
	_roomBeforeLaunchRestore = null;
	mixerState.headphones.launch_restore = null;
}
