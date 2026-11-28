/**
 * MIDI action glue for the P0 controller build (build unit: midi core).
 * Rune module (.svelte.ts): consumes the engine's $state stores and runs
 * the LED-feedback $effect root.
 *
 * Maps MidiAction emissions from webmidi.svelte.ts onto the audio engine.
 *
 * IPC NOTE (worktree base 6bb35aa): src/lib/rb/performance-ipc.svelte.ts
 * (Codex's typed command path) does NOT exist at this commit, so deck
 * COMMANDS call the engine directly - but each command goes through ONE
 * clearly-marked adapter function below (REBASE ADAPTER block) so the
 * rebase onto the landed IPC is a per-function 5-line change. Mixer knobs /
 * faders / pitch are continuous controls, not commands, and go direct to
 * the engine setters permanently by design.
 *
 * Requirements (mini-PRD):
 *   ✔︎ attachMidiGlue(): registers THE action handler + starts the LED
 *     feedback effect; returns a teardown fn.
 *   ✔︎ Deck commands (play/cue/hot-cue/loop) via REBASE ADAPTERs; button
 *     actions fire on press only, releases are ignored by design.
 *   ✔︎ Action on an empty deck -> pushToast, no engine throw.
 *     [if] play pressed on an empty deck [then] toast 'Deck N is empty',
 *       engine untouched
 *     [if] hot-cue pad pressed for a slot the track does not have [then]
 *       toast, no cueJump ⛔️
 *   ✔︎ Continuous controls -> engine setters direct (setTrim/setEq/
 *     setFader/setCrossfader/setMaster, setPitch).
 *     [if] a mixer_channel eq action arrives without band [then ⛔️] throw
 *     [if] pitch fader value 1.0 arrives with range 16 [then] setPitch
 *       receives 1.16 exactly (never out-of-range throw from rounding)
 *   ✔︎ Browse encoder/load delegate to a registered BrowseAdapter (the
 *     BrowserPanel on /performance and /practice, PRACTICE-15080); absence is
 *     logged loudly with a toast.
 *   ✔︎ LED feedback: LedRule triggers evaluated reactively against
 *     deckStates -> sendLed queue.
 *     [if] deck 1 starts playing and a deck_playing LedRule exists [then]
 *       a Note On with velocityOn is queued for that device
 */

import { untrack } from 'svelte';
import { pushToast } from '$lib/stores.svelte';
import {
	DISPLACED_WARNING_MESSAGE,
	DISPLACED_WARNING_SHOW_MS
} from '$lib/rb/midi/displaced-control-warning';
import { registerDisplacedWarningSink } from '$lib/rb/midi/takeover-state.svelte';
import { stemPartGains } from '$lib/rb/stem-graph';
import { controllerStemPadsAvailable } from '$lib/rb/midi/controller-stem-pads';
import {
	beatSyncMasterDeck,
	deckStates,
	engine,
	mixerState,
	peekDeckMeterReading,
	pitchRanges
} from '$lib/rb/audio-engine.svelte';
import { onMidiFaderMove } from '$lib/rb/fader-ghost.svelte';
import { dispatchPerformanceCommand } from '$lib/rb/performance-ipc.svelte';
import {
	activeMidiControlId,
	getDeviceDeckOffset,
	getDeviceMap,
	midiState,
	registerActionHandler,
	sendCc,
	sendLed,
	unregisterActionHandler
} from '$lib/rb/midi/webmidi.svelte';
import type { DeviceMap, LedTrigger, MidiAction, MidiInputValue } from '$lib/rb/midi/midi-types';
import { offsetLedTrigger, offsetMeterOutput } from '$lib/rb/midi/deck-offset';
import {
	controllerPadMode,
	clearControllerManualLoop,
	cycleControllerManualLoop,
	releaseControllerDevice,
	resetControllerPadRuntime,
	runControllerPad,
	selectControllerPadMode,
	setControllerEq,
	toggleControllerAutoLoop,
	toggleControllerStemEq
} from '$lib/rb/midi/controller-pad-runtime.svelte';
import type { DeckId } from '$lib/rb/deck-slots';
import type { HotCueSlot } from '$lib/rb/hot-cue-types';
import { effectiveBeatSync } from '$lib/player/grid-features';
import { clearPendingLoopIn } from '$lib/rb/manual-loop-commands';
import { JogWheel } from '$lib/rb/midi/jog';
import { getBrowseAdapter, type BrowseAdapter } from '$lib/rb/midi/browse-adapter';
import {
	startTakeoverEngineSync,
	takeoverContinuous
} from '$lib/rb/midi/takeover-engine-sync.svelte';
import {
	faderControlId,
	knobId,
	noteKnobHandInput,
	stemKnobRole
} from '$lib/rb/knob-control.svelte';
import { stemDialAssignment, type EqDial } from '$lib/rb/stem-dial-map';

export {
	controllerPadMode,
	releaseControllerDevice,
	resetControllerPadRuntime as _resetControllerStateForTests
};

// ------------------------------------------------------- browse delegation

const MIDI_METER_INTERVAL_MS = 50;

function _requireBrowseAdapter(what: string): BrowseAdapter | null {
	const adapter = getBrowseAdapter();
	if (adapter === null) {
		// Loud, not fatal: hardware works before the browser panel mounts.
		console.error(`[midi-glue] ${what} arrived but no BrowseAdapter is registered`);
		pushToast('Browse control ignored - track browser not ready', 'error');
		return null;
	}
	return adapter;
}

// ---------------------------------------------------------------- _helpers

function _deckIsEmpty(deck: DeckId): boolean {
	return deckStates[deck].stable_id === null;
}

function _toastEmptyDeck(deck: DeckId, what: string): void {
	pushToast(`Deck ${deck} is empty - load a track before ${what}`, 'error');
}

function _pressed(value: MidiInputValue): boolean {
	if (value.kind !== 'button') {
		throw new Error(`button action received non-button input ${value.kind}`);
	}
	return value.pressed;
}

/** Test-only reset: MASTER CUE off (issue #10088 moved it into mixer state). */
export function _resetMasterCueForTests(): void {
	mixerState.headphones.master_cue = false;
}

/** Issue #10088: MASTER CUE is engine state (`master_cue`); the glue only dispatches it. */
function _setMasterCue(enabled: boolean): void {
	if (mixerState.headphones.master_cue === enabled) return;
	void dispatchPerformanceCommand({ type: 'master_cue', enabled });
}

function _dispatchHeadphoneMix(value: number): void {
	void dispatchPerformanceCommand({ type: 'headphone_mix', value });
}

// ----------------------------------------------------------- REBASE ADAPTERS
// Deck COMMANDS. Each function is the single call site to swap to the
// typed performance-ipc command path when Codex's abstraction lands.
// Keep each body a one-liner-per-branch so the rebase diff stays 5 lines.

/** REBASE ADAPTER: play/pause toggle command for one deck. */
function _cmdPlayToggle(deck: DeckId, pressT0Ms?: number): void {
	void dispatchPerformanceCommand(
		{ type: 'play', deck, playing: !deckStates[deck].playing },
		pressT0Ms
	);
}

/** REBASE ADAPTER: physical CUE button command for one deck. */
function _cmdPressCue(deck: DeckId, pressT0Ms?: number): void {
	void dispatchPerformanceCommand({ type: 'cue', deck }, pressT0Ms);
}

/** REBASE ADAPTER: hot-cue pad command (jump to slot's in point). Slot-
 * addressed, not a raw ms (#884): hot_cue_trigger, unlike a plain seek, can
 * honour BeatSyncMax and arm for the deck's own next downbeat. pressT0Ms is
 * the MIDI receipt stamp, same contract as _cmdPlayToggle/_cmdPressCue. */
function _cmdHotCue(deck: DeckId, slot: HotCueSlot, pressT0Ms?: number): void {
	void dispatchPerformanceCommand({ type: 'hot_cue_trigger', deck, slot }, pressT0Ms);
}

/** REBASE ADAPTER: engage an auto/beat loop from the current position. */
function _cmdBeatLoop(deck: DeckId, beats: number): void {
	void dispatchPerformanceCommand({ type: 'beat_loop', deck, beats });
}

function _cmdBeatJump(deck: DeckId, beats: number): void {
	void dispatchPerformanceCommand({ type: 'beat_jump', deck, beats });
}

/** REBASE ADAPTER: disengage the active loop. */
function _cmdLoopExit(deck: DeckId): void {
	void dispatchPerformanceCommand({ type: 'loop', deck, loop: null });
}

function _scaleLoop(deck: DeckId, factor: 0.5 | 2): void {
	const loop = deckStates[deck].loop;
	if (loop === null || !loop.engaged) {
		pushToast(`Deck ${deck}: no active loop to ${factor === 0.5 ? 'halve' : 'double'}`, 'info');
		return;
	}
	if (loop.beat_length !== null) {
		// Preserve the PQTZ anchor and beat identity, including pad-toggle state.
		void dispatchPerformanceCommand({
			type: 'beat_loop',
			deck,
			beats: loop.beat_length * factor,
			start_ms: loop.in_ms
		});
		return;
	}
	const lengthMs = loop.out_ms - loop.in_ms;
	void dispatchPerformanceCommand({
		type: 'loop',
		deck,
		loop: { in_ms: loop.in_ms, out_ms: loop.in_ms + lengthMs * factor }
	});
}

function _tempoNudge(deck: DeckId, direction: -1 | 1): void {
	const bpm = deckStates[deck].bpm;
	if (bpm === null || bpm <= 0) {
		pushToast(`Deck ${deck}: tempo nudge needs a measured BPM`, 'error');
		return;
	}
	const ratio = deckStates[deck].pitch + (direction * 0.1) / bpm;
	const range = pitchRanges[deck] / 100;
	if (Math.abs(ratio - 1) > range + 1e-9) {
		pushToast(`Deck ${deck}: tempo nudge exceeds the selected pitch range`, 'error');
		return;
	}
	void dispatchPerformanceCommand({ type: 'tempo', deck, ratio });
}

const _jogWheels = new Map<DeckId, JogWheel>();

function _jogWheel(deck: DeckId): JogWheel {
	const existing = _jogWheels.get(deck);
	if (existing) return existing;
	const wheel = new JogWheel(
		() => {
			const st = deckStates[deck];
			if (st.duration_ms === null) throw new Error(`deck_jog: deck ${deck} has no duration`);
			const master = beatSyncMasterDeck();
			return {
				playing: st.playing,
				followsSyncMaster: effectiveBeatSync(st) && master !== null && master !== deck,
				pitch: st.pitch,
				rangePct: pitchRanges[deck],
				positionMs: st.position_ms,
				durationMs: st.duration_ms
			};
		},
		{
			seek: (positionMs) => {
				void dispatchPerformanceCommand({
					type: 'seek',
					deck,
					position_ms: positionMs,
					exact: true
				});
			},
			tempo: (ratio) => {
				void dispatchPerformanceCommand({ type: 'tempo', deck, ratio });
			},
			bendRefused: () => pushToast(`Deck ${deck}: follows Beat Sync, turn it off to nudge`, 'error')
		}
	);
	_jogWheels.set(deck, wheel);
	return wheel;
}

// ------------------------------------------------------------ action switch

/** Hot-cue in-point for a slot, or null when the slot is empty. */
function _findHotCue(deck: DeckId, slot: HotCueSlot): number | null {
	const cue = deckStates[deck].hot_cues.find((c) => c.slot === slot);
	return cue === undefined ? null : cue.in_ms;
}

function _unhandledMidiAction(action: never): never {
	throw new Error(`Unhandled MidiAction: ${JSON.stringify(action)}`);
}

function _ifPressedOnLoadedDeck(
	value: MidiInputValue,
	deck: DeckId,
	what: string,
	then: () => void | Promise<unknown>
): void | Promise<unknown> {
	if (!_pressed(value)) return;
	if (_deckIsEmpty(deck)) return _toastEmptyDeck(deck, what);
	return then();
}

type _MidiGlueCtx = {
	deviceId: string | undefined;
	pressT0Ms: number | undefined;
	physicalControlId: string | undefined;
};

type _DeckTransportAction = Extract<
	MidiAction,
	{ type: 'deck_play_toggle' | 'deck_cue' | 'deck_hot_cue' }
>;
type _DeckLoopAction = Extract<
	MidiAction,
	{
		type:
			| 'deck_beat_loop'
			| 'deck_beat_jump'
			| 'deck_auto_loop_toggle'
			| 'deck_loop_exit'
			| 'deck_manual_loop_cycle'
			| 'deck_loop_in'
			| 'deck_loop_out'
			| 'deck_loop_scale';
	}
>;
type _DeckKeyTempoAction = Extract<
	MidiAction,
	{ type: 'deck_sync_toggle' | 'deck_key_sync_toggle' | 'deck_key_nudge' | 'deck_tempo_nudge' }
>;

function _handleDeckHotCue(
	action: Extract<MidiAction, { type: 'deck_hot_cue' }>,
	value: MidiInputValue,
	pressT0Ms?: number
): void {
	if (!_pressed(value)) return;
	if (_deckIsEmpty(action.deck)) return _toastEmptyDeck(action.deck, 'hot cues');
	const cue = _findHotCue(action.deck, action.slot);
	if (cue === null) {
		// Empty slot is a REAL library state, not an error to throw on.
		pushToast(`Deck ${action.deck}: no hot cue in slot ${action.slot}`, 'info');
		return;
	}
	_cmdHotCue(action.deck, action.slot, pressT0Ms);
}

function _handleDeckTransport(
	action: _DeckTransportAction,
	value: MidiInputValue,
	pressT0Ms?: number
): void {
	switch (action.type) {
		case 'deck_play_toggle':
			_ifPressedOnLoadedDeck(value, action.deck, 'play', () =>
				_cmdPlayToggle(action.deck, pressT0Ms)
			);
			return;
		case 'deck_cue':
			_ifPressedOnLoadedDeck(value, action.deck, 'cueing', () =>
				_cmdPressCue(action.deck, pressT0Ms)
			);
			return;
		case 'deck_hot_cue':
			_handleDeckHotCue(action, value, pressT0Ms);
			return;
	}
}

function _handleDeckLoop(
	action: _DeckLoopAction,
	value: MidiInputValue,
	ctx: _MidiGlueCtx
): void | Promise<unknown> {
	const { deviceId } = ctx;
	switch (action.type) {
		case 'deck_beat_loop':
			_ifPressedOnLoadedDeck(value, action.deck, 'looping', () =>
				_cmdBeatLoop(action.deck, action.beats)
			);
			return;
		case 'deck_beat_jump':
			_ifPressedOnLoadedDeck(value, action.deck, 'beat jumping', () =>
				_cmdBeatJump(action.deck, action.beats)
			);
			return;
		case 'deck_auto_loop_toggle':
			_ifPressedOnLoadedDeck(value, action.deck, 'looping', () =>
				toggleControllerAutoLoop(action.deck, deviceId, pushToast)
			);
			return;
		case 'deck_loop_exit':
			_ifPressedOnLoadedDeck(value, action.deck, 'looping', () => {
				clearControllerManualLoop(action.deck, deviceId);
				clearPendingLoopIn(deckStates[action.deck]);
				_cmdLoopExit(action.deck);
			});
			return;
		case 'deck_manual_loop_cycle':
			_ifPressedOnLoadedDeck(value, action.deck, 'looping', () =>
				cycleControllerManualLoop(action.deck, deviceId, pushToast)
			);
			return;
		case 'deck_loop_in':
			_ifPressedOnLoadedDeck(
				value,
				action.deck,
				'looping',
				() => void dispatchPerformanceCommand({ type: 'loop_in', deck: action.deck })
			);
			return;
		case 'deck_loop_out':
			return _ifPressedOnLoadedDeck(value, action.deck, 'looping', () =>
				dispatchPerformanceCommand({ type: 'loop_out', deck: action.deck })
			);
		case 'deck_loop_scale':
			_ifPressedOnLoadedDeck(value, action.deck, 'resizing a loop', () =>
				_scaleLoop(action.deck, action.factor)
			);
			return;
	}
}

function _handleDeckKeyAndTempo(action: _DeckKeyTempoAction, value: MidiInputValue): void {
	switch (action.type) {
		case 'deck_sync_toggle':
			_ifPressedOnLoadedDeck(
				value,
				action.deck,
				'syncing',
				() =>
					void dispatchPerformanceCommand({
						type: 'beat_sync',
						deck: action.deck,
						enabled: !deckStates[action.deck].beat_sync_enabled
					})
			);
			return;
		case 'deck_key_sync_toggle':
			_ifPressedOnLoadedDeck(
				value,
				action.deck,
				'key sync',
				() =>
					void dispatchPerformanceCommand({
						type: 'key_sync',
						deck: action.deck,
						enabled: !deckStates[action.deck].key_sync_enabled
					})
			);
			return;
		case 'deck_key_nudge':
			_ifPressedOnLoadedDeck(
				value,
				action.deck,
				'changing key',
				() =>
					void dispatchPerformanceCommand({
						type: 'key_nudge',
						deck: action.deck,
						semitones: action.semitones
					})
			);
			return;
		case 'deck_tempo_nudge':
			_ifPressedOnLoadedDeck(value, action.deck, 'nudging tempo', () =>
				_tempoNudge(action.deck, action.direction)
			);
			return;
	}
}

function _handleDeckJog(
	action: Extract<MidiAction, { type: 'deck_jog' }>,
	value: MidiInputValue
): void {
	if (value.kind !== 'relative') {
		throw new Error(`deck_jog requires a relative binding, got ${value.kind}`);
	}
	if (_deckIsEmpty(action.deck)) return;
	_jogWheel(action.deck).turn(value.delta, action.scale ?? 1);
}

function _handleControllerPadMode(
	action: Extract<MidiAction, { type: 'controller_pad_mode' }>,
	value: MidiInputValue,
	deviceId: string | undefined
): void {
	if (!_pressed(value)) return;
	selectControllerPadMode(deviceId, action.deck, action.mode, _syncLeds, pushToast);
}

function _handleDeckStemEqToggle(
	action: Extract<MidiAction, { type: 'deck_stem_eq_toggle' }>,
	value: MidiInputValue
): void {
	if (_pressed(value)) toggleControllerStemEq(action.deck, pushToast);
}

function _handleControllerPad(
	action: Extract<MidiAction, { type: 'controller_pad' }>,
	value: MidiInputValue,
	ctx: _MidiGlueCtx
): void {
	runControllerPad(
		ctx.deviceId,
		action.deck,
		action.pad,
		action.shifted,
		_pressed(value),
		pushToast,
		ctx.pressT0Ms
	);
}

function _noteMidiEq(deck: DeckId, band: EqDial): void {
	noteKnobHandInput(knobId(deck, band), 'midi');
	if (mixerState.channels[deck].stem_eq_mode) {
		const stems = deckStates[deck].stems;
		if (stems.status === 'ready') {
			const stem = stemDialAssignment(stems.available_controls)[band];
			if (stem !== null) {
				noteKnobHandInput(knobId(deck, stemKnobRole(stem)), 'midi');
			}
		}
	}
}

function _handleMixerChannel(
	action: Extract<MidiAction, { type: 'mixer_channel' }>,
	value: MidiInputValue,
	ctx: _MidiGlueCtx
): void {
	const v = takeoverContinuous(action, value, ctx.deviceId, ctx.physicalControlId);
	if (v === null) return;
	if (action.target === 'trim') {
		noteKnobHandInput(knobId(action.deck, 'trim'), 'midi');
		void dispatchPerformanceCommand({ type: 'trim', deck: action.deck, value: v });
	} else if (action.target === 'eq') {
		if (action.band === undefined) {
			throw new Error('mixer_channel eq action requires band (device map bug)');
		}
		_noteMidiEq(action.deck, action.band);
		setControllerEq(action.deck, action.band, v, pushToast, ctx.pressT0Ms);
	} else if (action.target === 'fader') {
		noteKnobHandInput(faderControlId(action.deck), 'midi');
		onMidiFaderMove(action.deck, v, mixerState.channels[action.deck].fader);
		void dispatchPerformanceCommand({ type: 'fader', deck: action.deck, value: v }, ctx.pressT0Ms);
	} else if (action.target === 'filter') {
		noteKnobHandInput(knobId(action.deck, 'filter'), 'midi');
		void dispatchPerformanceCommand({ type: 'filter', deck: action.deck, value: v }, ctx.pressT0Ms);
	} else {
		const _exhaustive: never = action.target;
		throw new Error(`Unhandled mixer_channel target: ${_exhaustive}`);
	}
}

// Commanded-move runner never animates crossfader or master; nothing to cancel.
function _handleMixerGlobal(
	action: Extract<MidiAction, { type: 'mixer_global' }>,
	value: MidiInputValue,
	ctx: _MidiGlueCtx
): void {
	const v = takeoverContinuous(action, value, ctx.deviceId, ctx.physicalControlId);
	if (v === null) return;
	if (action.target === 'crossfader') {
		void dispatchPerformanceCommand({ type: 'crossfader', value: v }, ctx.pressT0Ms);
	} else if (action.target === 'master') {
		void dispatchPerformanceCommand({ type: 'master_volume', value: v });
	} else {
		const _exhaustive: never = action.target;
		throw new Error(`Unhandled mixer_global target: ${_exhaustive}`);
	}
}

function _handleChannelCue(
	action: Extract<MidiAction, { type: 'channel_cue' }>,
	value: MidiInputValue
): void {
	if (!_pressed(value)) return;
	void dispatchPerformanceCommand({
		type: 'channel_cue',
		deck: action.deck,
		enabled: !mixerState.channels[action.deck].cue_enabled
	});
}

function _handleHeadphoneMix(
	action: Extract<MidiAction, { type: 'headphone_mix' }>,
	value: MidiInputValue,
	ctx: _MidiGlueCtx
): void {
	const v = takeoverContinuous(action, value, ctx.deviceId, ctx.physicalControlId);
	if (v === null) return;
	noteKnobHandInput(knobId('hp', 'hp-mix'), 'midi');
	_dispatchHeadphoneMix(v);
}

function _handleHeadphoneLevel(
	action: Extract<MidiAction, { type: 'headphone_level' }>,
	value: MidiInputValue,
	ctx: _MidiGlueCtx
): void {
	const v = takeoverContinuous(action, value, ctx.deviceId, ctx.physicalControlId);
	if (v === null) return;
	noteKnobHandInput(knobId('hp', 'hp-level'), 'midi');
	void dispatchPerformanceCommand({
		type: 'headphone_level',
		value: v
	});
}

function _handleMasterCue(
	action: Extract<MidiAction, { type: 'master_cue' }>,
	value: MidiInputValue
): void {
	if (action.mode === 'latch') {
		if (!_pressed(value)) return;
		_setMasterCue(!mixerState.headphones.master_cue);
	} else if (action.mode === 'hold') {
		_setMasterCue(_pressed(value));
	} else {
		const _exhaustive: never = action.mode;
		throw new Error(`Unhandled master_cue mode: ${_exhaustive}`);
	}
}

// Commanded-move runner never animates pitch; nothing to cancel.
function _handleDeckPitch(
	action: Extract<MidiAction, { type: 'deck_pitch' }>,
	value: MidiInputValue,
	ctx: _MidiGlueCtx
): void {
	const v = takeoverContinuous(action, value, ctx.deviceId, ctx.physicalControlId);
	if (v === null) return;
	if (_deckIsEmpty(action.deck)) return _toastEmptyDeck(action.deck, 'pitching');
	const ratio = pitchRatioFromFader(v, pitchRanges[action.deck]);
	_jogWheels.get(action.deck)?.tempoMoved(ratio);
	void dispatchPerformanceCommand({ type: 'tempo', deck: action.deck, ratio });
}

function _handleBrowseEncoder(
	action: Extract<MidiAction, { type: 'browse_encoder' }>,
	value: MidiInputValue
): void {
	if (value.kind !== 'relative') {
		throw new Error(`browse_encoder requires a relative binding, got ${value.kind}`);
	}
	_requireBrowseAdapter('browse_encoder')?.moveSelection(value.delta);
}

function _handleBrowseLoad(
	action: Extract<MidiAction, { type: 'browse_load' }>,
	value: MidiInputValue
): void {
	if (!_pressed(value)) return;
	_requireBrowseAdapter('browse_load')?.loadSelected(action.deck);
}

function _handleColorFx(
	action: Extract<MidiAction, { type: 'color_fx' }>,
	value: MidiInputValue
): void {
	_ifPressedOnLoadedDeck(
		value,
		action.deck,
		'colour FX',
		() =>
			void dispatchPerformanceCommand({
				type: 'color_fx',
				deck: action.deck,
				effect: action.effect
			})
	);
}

function _routeMidiAction(
	action: MidiAction,
	value: MidiInputValue,
	ctx: _MidiGlueCtx,
	pressT0Ms: number | undefined,
	deviceId: string | undefined
): void | Promise<unknown> {
	switch (action.type) {
		case 'deck_play_toggle':
		case 'deck_cue':
		case 'deck_hot_cue':
			_handleDeckTransport(action, value, pressT0Ms);
			return;
		case 'deck_beat_loop':
		case 'deck_beat_jump':
		case 'deck_auto_loop_toggle':
		case 'deck_loop_exit':
		case 'deck_manual_loop_cycle':
		case 'deck_loop_in':
		case 'deck_loop_out':
		case 'deck_loop_scale':
			return _handleDeckLoop(action, value, ctx);
		case 'deck_sync_toggle':
		case 'deck_key_sync_toggle':
		case 'deck_key_nudge':
		case 'deck_tempo_nudge':
			_handleDeckKeyAndTempo(action, value);
			return;
		case 'deck_jog':
			_handleDeckJog(action, value);
			return;
		case 'controller_pad_mode':
			_handleControllerPadMode(action, value, deviceId);
			return;
		case 'deck_stem_eq_toggle':
			_handleDeckStemEqToggle(action, value);
			return;
		case 'controller_pad':
			_handleControllerPad(action, value, ctx);
			return;
		case 'mixer_channel':
			_handleMixerChannel(action, value, ctx);
			return;
		case 'mixer_global':
			_handleMixerGlobal(action, value, ctx);
			return;
		case 'channel_cue':
			_handleChannelCue(action, value);
			return;
		case 'headphone_mix':
			_handleHeadphoneMix(action, value, ctx);
			return;
		case 'headphone_level':
			_handleHeadphoneLevel(action, value, ctx);
			return;
		case 'master_cue':
			_handleMasterCue(action, value);
			return;
		case 'deck_pitch':
			_handleDeckPitch(action, value, ctx);
			return;
		case 'browse_encoder':
			_handleBrowseEncoder(action, value);
			return;
		case 'browse_load':
			_handleBrowseLoad(action, value);
			return;
		case 'color_fx':
			_handleColorFx(action, value);
			return;
		case 'mixer_deck_pair_select':
			if (!_pressed(value)) return;
			void dispatchPerformanceCommand(
				action.deck === undefined
					? { type: 'mixer_deck_pair_select', pair: action.pair }
					: { type: 'mixer_deck_pair_select', pair: action.pair, deck: action.deck }
			);
			return;
		case 'shift_modifier':
			// Consumed inside webmidi.svelte.ts; reaching the glue is a bug.
			throw new Error('shift_modifier must never reach the action glue');
		default: {
			const _exhaustive: never = action;
			return _unhandledMidiAction(_exhaustive);
		}
	}
}

/** The action switch. Exported for unit tests; production wiring goes
 * through attachMidiGlue() -> registerActionHandler. */
export function handleMidiAction(
	action: MidiAction,
	value: MidiInputValue,
	_deviceId?: string,
	pressT0Ms?: number,
	controlId?: string
): void | Promise<unknown> {
	const physicalControlId = controlId ?? activeMidiControlId();
	const ctx: _MidiGlueCtx = {
		deviceId: _deviceId,
		pressT0Ms,
		physicalControlId
	};
	return _routeMidiAction(action, value, ctx, pressT0Ms, _deviceId);
}

/** Fader position 0..1 -> playbackRate ratio within +-range%.
 * Orientation: 0 -> -range, 1 -> +range; hardware that runs the other way
 * sets invert on its binding (device-map concern, not glue). Exported for
 * unit tests. */
export function pitchRatioFromFader(value01: number, rangePct: number): number {
	if (!Number.isFinite(value01) || value01 < 0 || value01 > 1) {
		throw new RangeError(`pitchRatioFromFader: value01 must be 0..1, got ${value01}`);
	}
	return 1 + (value01 * 2 - 1) * (rangePct / 100);
}

// ------------------------------------------------------------- led feedback

/** True when a LedRule's watched state is currently active. Reads ONLY
 * reactive stores so the caller's $effect re-runs on change. */
export function ledTriggerActive(trigger: LedTrigger, deviceId?: string): boolean {
	if (trigger.kind === 'stem_active' || trigger.kind === 'stem_solo') {
		const stems = deckStates[trigger.deck].stems;
		if (!controllerStemPadsAvailable(stems)) return false;
		if (trigger.kind === 'stem_solo') return stems.controls[trigger.stem].solo;
		return (
			(stemPartGains(stems.controls)[trigger.stem === 'vocal' ? 'vocals' : trigger.stem] ?? 0) > 0
		);
	} else if (trigger.kind === 'deck_playing') {
		return deckStates[trigger.deck].playing;
	} else if (trigger.kind === 'deck_loaded') {
		return deckStates[trigger.deck].stable_id !== null;
	} else if (trigger.kind === 'loop_engaged') {
		const loop = deckStates[trigger.deck].loop;
		return loop !== null && loop.engaged;
	} else if (trigger.kind === 'loop_beats_engaged') {
		const loop = deckStates[trigger.deck].loop;
		return loop !== null && loop.engaged && loop.beat_length === trigger.beats;
	} else if (trigger.kind === 'beat_sync_enabled') {
		return deckStates[trigger.deck].beat_sync_enabled;
	} else if (trigger.kind === 'beat_sync_effective') {
		return effectiveBeatSync(deckStates[trigger.deck]);
	} else if (trigger.kind === 'stem_eq_enabled') {
		return (
			mixerState.channels[trigger.deck].stem_eq_mode &&
			deckStates[trigger.deck].stems.status === 'ready'
		);
	} else if (trigger.kind === 'pad_mode_selected') {
		return controllerPadMode(deviceId, trigger.deck) === trigger.mode;
	} else if (trigger.kind === 'hot_cue_present') {
		return (
			(trigger.padMode === undefined ||
				controllerPadMode(deviceId, trigger.deck) === trigger.padMode) &&
			deckStates[trigger.deck].hot_cues.some((c) => c.slot === trigger.slot)
		);
	} else if (trigger.kind === 'channel_cue_enabled') {
		return mixerState.channels[trigger.deck].cue_enabled;
	} else if (trigger.kind === 'shift_held') {
		return deviceId !== undefined && midiState.shiftHeldByDevice[deviceId] === true;
	} else if (trigger.kind === 'master_cue_active') {
		return mixerState.headphones.master_cue;
	} else if (trigger.kind === 'sync_master') {
		return beatSyncMasterDeck() === trigger.deck;
	}
	const _exhaustive: never = trigger;
	throw new Error(`Unhandled LedTrigger: ${JSON.stringify(_exhaustive)}`);
}

/** Engine-backed, mode-resolved output snapshot. Last matching rule owns an
 * address, just as the bounded MIDI writer coalesces writes to that address.
 * A connected device's deck offset shifts each rule's trigger deck (#10105);
 * without a device id (practice replica) the map's native decks are used. */
export function midiLedFeedback(
	map: DeviceMap,
	deviceId?: string
): { ch: number; note: number; velocity: number }[] {
	const offset = deviceId === undefined ? 0 : getDeviceDeckOffset(deviceId);
	const outputs = new Map<string, { ch: number; note: number; velocity: number }>();
	for (const rule of map.leds ?? []) {
		const trigger = offsetLedTrigger(rule.trigger, offset);
		if (
			rule.padMode !== undefined &&
			'deck' in trigger &&
			controllerPadMode(deviceId, trigger.deck) !== rule.padMode
		)
			continue;
		const { ch, note, velocityOn, velocityOff } = rule.out;
		outputs.set(`${ch}:${note}`, {
			ch,
			note,
			velocity: ledTriggerActive(trigger, deviceId) ? velocityOn : velocityOff
		});
	}
	return [...outputs.values()];
}

function _syncLeds(): void {
	for (const device of midiState.devices) {
		const map = getDeviceMap(device.id);
		if (map === null || map.leds === undefined || map.leds.length === 0) continue;
		if (!device.hasOutput) {
			// Map declares LEDs but the port has no output side: loud, once per sync.
			console.error(`[midi-glue] ${device.name}: LedRules declared but device has no MIDI output`);
			continue;
		}
		for (const output of midiLedFeedback(map, device.id)) {
			sendLed(device.id, output.ch, output.note, output.velocity);
		}
	}
}

function _syncMeters(forceZero = false): void {
	for (const device of midiState.devices) {
		const map = getDeviceMap(device.id);
		if (map === null || map.meters === undefined || map.meters.length === 0) continue;
		if (!device.hasOutput) continue;
		const offset = getDeviceDeckOffset(device.id);
		for (const meter of map.meters) {
			const deck = offsetMeterOutput(meter, offset).deck;
			const segments = forceZero ? 0 : peekDeckMeterReading(deck).segments;
			const value = midiMeterValue(segments, meter.out.maxValue);
			sendCc(device.id, meter.out.ch, meter.out.cc, value);
		}
	}
}

export function midiMeterValue(segments: number, maxValue: number): number {
	if (!Number.isInteger(segments) || segments < 0 || segments > 10) {
		throw new RangeError(`midiMeterValue: segments must be an integer in 0..10, got ${segments}`);
	}
	if (!Number.isInteger(maxValue) || maxValue < 1 || maxValue > 127) {
		throw new RangeError(`midiMeterValue: maxValue must be an integer in 1..127, got ${maxValue}`);
	}
	return Math.round((segments / 10) * maxValue);
}

// ---------------------------------------------------------------- lifecycle

let _attached = false;

/** Wire the whole glue layer: register the action handler and start the
 * reactive LED-feedback effect. Call ONCE from the /performance page mount
 * (after registerDeviceMap calls, before/after initMidi both fine).
 * Returns a teardown that stops the LED effect. */
export function attachMidiGlue(): () => void {
	if (_attached) throw new Error('attachMidiGlue: already attached');
	_attached = true;
	registerActionHandler(handleMidiAction);
	let connected = new Set(midiState.devices.map((device) => device.id));
	const stopLeds = $effect.root(() => {
		$effect(() => {
			const current = new Set(midiState.devices.map((device) => device.id));
			untrack(() => {
				for (const id of connected) if (!current.has(id)) releaseControllerDevice(id);
			});
			connected = current;
		});
		$effect(() => {
			_syncLeds();
		});
	});
	const stopTakeoverSync = startTakeoverEngineSync();
	const meterTimer = setInterval(() => _syncMeters(), MIDI_METER_INTERVAL_MS);
	return () => {
		_syncMeters(true);
		clearInterval(meterTimer);
		stopLeds();
		stopTakeoverSync();
		// Release the handler webmidi holds, not just this module's latch.
		// registerActionHandler() throws while one is registered, so leaving it
		// behind made the next attach (a /performance remount) throw from
		// inside requestMidiAccess(), whose catch also calls
		// setMidiEnabledChoice(false) -- losing the user's MIDI opt-in on the
		// way out. unregisterActionHandler()'s docstring already said the
		// teardown calls it; only the call was missing.
		unregisterActionHandler();
		resetControllerPadRuntime();
		_attached = false;
	};
}

// PVPIN-12193: the small orange toast for a control left displaced; its
// Turn off action persists the warning off in config.
registerDisplacedWarningSink((disable) =>
	pushToast(
		DISPLACED_WARNING_MESSAGE,
		'warn',
		DISPLACED_WARNING_SHOW_MS,
		undefined,
		{},
		'midi-displaced-control',
		{ label: 'Turn off', handler: disable }
	)
);
