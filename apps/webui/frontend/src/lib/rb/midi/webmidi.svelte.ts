/**
 * WebMIDI runtime for the P0 controller build (build unit: midi core).
 * Rune module - MUST stay .svelte.ts (rune_outside_svelte otherwise,
 * same bug class as stores.svelte.ts / audio-engine.svelte.ts).
 *
 * Grounding: SPIKE-CONTROLLERS.md section 2 - both target controllers are
 * class-compliant plain Note/CC with no SysEx, so this module requests
 * MIDI access with sysex: false and decodes exactly three families:
 * Note On/Off, Control Change, Pitch Bend. Chrome gates all WebMIDI behind
 * a permission prompt (spike 2a, sources 25/26); Safari has no WebMIDI at
 * all (spike 2c, source 28) - surfaced as permission === 'unsupported'.
 *
 * Requirements (mini-PRD):
 *   ✔︎ initMidi(): navigator.requestMIDIAccess({ sysex: false });
 *     permission $state walks prompt -> granted | denied; missing API ->
 *     unsupported. Fail-fast: init on an unsupported browser throws.
 *     [if] initMidi() on Safari [then ⛔️] permission 'unsupported' + throw
 *     [if] user denies the Chrome prompt [then] permission 'denied', no
 *       silent retry loop
 *   ✔︎ Device discovery + hot-plug: statechange rescans; each input is
 *     resolved against registered DeviceMaps by nameMatch regex; inputs
 *     with no map still get a listener so their traffic learn-logs.
 *     [if] a controller is plugged in mid-session [then] it appears in
 *       midiState.devices and starts dispatching without a reload
 *   ✔︎ Dispatch: [status,d1,d2] -> MidiSource decode -> binding lookup
 *     (shift layer first, unshifted fallback) -> handler emit. EVERY
 *     inbound message lands in the learn log, mapped or not.
 *     [if] a message arrives with no matching binding [then] a learn-log
 *       entry with mapped false + reason, NEVER a silent drop ⛔️
 *   ✔︎ 14-bit CC pairing (deck_pitch lsbOffset): MSB stored, emit fires on
 *     LSB completing the pair (standard MSB-then-LSB order, spike 2a).
 *     [if] MSB 0x40 then LSB 0x00 arrive [then] one continuous14 emit with
 *       raw 8192
 *   ✔︎ Shift layer: shift_modifier bindings flip midiState.shiftHeldByDevice[device]
 *     on press/release (one controller never shifts another); shifted bindings win while held.
 *   ✔︎ Learn log: rolling $state ring buffer, newest first, capped at
 *     LEARN_LOG_CAP (50).
 *   ✔︎ LED sender: per-device coalescing queue flushed on a throttle
 *     timer; last write per (ch,note) wins within a flush window.
 *   ✔︎ Output pairing: the k-th connected input named N pairs with the
 *     k-th output named N (zero-based, map iteration order), matching the
 *     native MIDI bridge; a missing k-th output leaves hasOutput false.
 *     [if] two inputs share a port name [then] each routes LEDs to its own
 *       matching output occurrence, not the first name match
 *   ✔︎ Input listeners (subscribeMidiInput, #10251): every inbound message reaches each
 *     subscriber before the map branches; a throwing listener is logged, never breaks dispatch.
 *     [if] a practice drill subscriber misses a press because the binding throws [then] ⛔️
 *   ✔︎ Deck offset (#10105): the midi_deck_offsets pref (port name -> 0 | 2) shifts every
 *     action's deck before the handler and the learn log; a map that binds deck 3/4 is refused.
 *     [if] a FLX4 set to decks 3-4 plays deck 1, or its learn log says 'Play (deck 1)' [then] ⛔️
 */

import type {
	DeviceMap,
	LearnLogEntry,
	MidiAction,
	MidiBinding,
	MidiInputMessage,
	MidiInputValue,
	MidiSource
} from '$lib/rb/midi/midi-types';
import {
	clearAllShiftHeld,
	midiState,
	setDeviceShiftHeld,
	type MidiDeviceInfo,
	type MidiPermission
} from '$lib/rb/midi/midi-state.svelte';
import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import {
	bindingKey as _bindingKey,
	chKey as _chKey,
	combine14,
	decodeRelative,
	decodeRelativeCentered,
	decodeSource
} from '$lib/rb/midi/decode';
import { djioRedirectTarget } from '$lib/rb/audio-output-topology';
import { hasSavedExternalRouting } from '$lib/rb/mixer-mode';
import {
	resolveMapTier,
	type DeviceMapTier,
	type MapTierResolution,
	type RegisteredDeviceMap
} from '$lib/rb/midi/device-map-tier';
import { nativeShellKind } from '$lib/shell/native-shell';
import { uiPrefs } from '$lib/rb/prefs.svelte';
import {
	mapMaxDeck,
	offsetAction,
	resolveDeckOffset,
	type DeckOffset,
	type DeckOffsetResolution
} from '$lib/rb/midi/deck-offset';
import type { DeckId } from '$lib/rb/deck-id';

// The pure wire decoders live in decode.ts (webmidi crossed the 600-line file
// limit). Re-exported here so callers and tests keep their import path.
export { combine14, decodeRelative, decodeRelativeCentered, decodeSource };

// -------------------------------------------------------------- constants

/** Messages the learn log keeps, so a saved capture covers a whole sweep. */
export const LEARN_LOG_CAP = 500;
/** Rows the learn-log view shows unless the user asks for all of them. */
export const LEARN_LOG_VIEW_ROWS = 50;
/** LED queue flush interval. Coalesces bursts (e.g. hot-cue bank refresh)
 * into one send per (ch,note) per window. */
export const LED_THROTTLE_MS = 15;

/** Wire status nibbles for the outbound queue. Queued writes are keyed by
 * status so Note-On LED writes and CC meter writes share one coalescing
 * flush without ever being confused for each other. */
export const MIDI_STATUS_NOTE_ON = 0x90;
export const MIDI_STATUS_CC = 0xb0;

// ------------------------------------------------------------ rune stores

// midiState and its types live in the midi-state.svelte.ts leaf (see its
// docstring); re-exported so callers and tests keep their import path.
export { midiState };
export type { MidiDeviceInfo, MidiPermission };

/** Rolling learn log, newest first. THE debugging tool for writing device
 * maps: unmapped traffic is captured here, never dropped. */
export const learnLog: LearnLogEntry[] = $state([]);

// -------------------------------------------------- non-reactive runtime

interface _MidiOutputPort {
	send(data: number[]): void;
}

interface _ResolvedDevice {
	id: string;
	name: string;
	manufacturer: string;
	detachInput: () => void;
	output: _MidiOutputPort | null;
	map: DeviceMap | null;
	/** Which tier `map` came from, and whether it shadows a builtin (device row chip). */
	tier: MapTierResolution;
	/** binding lookup key -> binding (see _bindingKey). */
	index: Map<string, MidiBinding>;
	/** 14-bit pairing state per MSB controller: `${ch}:${msbId}` -> value. */
	msbValues: Map<string, number>;
	/** LSB controller reverse index: `${ch}:${lsbId}` -> MSB binding. */
	lsbIndex: Map<string, MidiBinding>;
}

let _access: MIDIAccess | null = null;
let _transport: 'none' | 'webmidi' | 'native' = 'none';
/** Tauri 2's unlisten resolves once the `plugin:event|unlisten` IPC has landed. */
let _nativeUnlisten: (() => void | Promise<void>) | null = null;
let _nativePollTimer: ReturnType<typeof setInterval> | null = null;
let _djioRedirectIssued = false;

interface _NativeMidiDevice {
	id: string;
	name: string;
	manufacturer: string;
	hasOutput: boolean;
}

interface _NativeMidiMessage {
	deviceId: string;
	deviceName: string;
	timestampMicros: number;
	data: number[];
}
export type { DeviceMapTier, RegisteredDeviceMap } from '$lib/rb/midi/device-map-tier';

const _deviceMaps: RegisteredDeviceMap[] = [];
const _resolved: Map<string, _ResolvedDevice> = new Map();
let _actionHandler:
	| ((action: MidiAction, value: MidiInputValue, deviceId: string, pressT0Ms: number) => void | Promise<unknown>)
	| null =
	null;
/** THE takeover rearm listener, registered by takeover-state.svelte.ts at
 * import. Inverted (rather than imported) so the takeover policy loads with the
 * rest of the on-demand MIDI engine instead of wherever webmidi's reactive
 * state is read on first paint. Null means the policy module has not loaded,
 * which means no absolute value has ever been observed and there is nothing to
 * rearm: the policy is only fed through the action glue, and loading the glue
 * loads the policy (and this registration) before initMidi resolves a port. */
let _takeoverRearm: ((deviceId: string) => void) | null = null;
let _learnTap: ((entry: LearnLogEntry) => void) | null = null;
/** Synchronous dispatch context. The public handler signature remains the
 * receipt-stamp contract; action glue reads this only during that call. */
let _activeControlId: string | undefined;

// LED queue: deviceId -> (`${ch}:${note}` -> velocity), flushed on a timer.
const _ledQueues: Map<string, Map<string, number>> = new Map();
/** device id -> the map whose init handshake was last sent to it. Keyed by map
 * identity so a plain rescan (same map object) sends nothing. */
const _initSentFor: Map<string, DeviceMap> = new Map();
let _ledTimer: ReturnType<typeof setInterval> | null = null;

// ---------------------------------------------------------------- _helpers



/** Highest native deck per map, computed once per map object (dispatch hot path). */
const _maxDeckByMap: WeakMap<DeviceMap, DeckId | null> = new WeakMap();

function _mapMaxDeckCached(map: DeviceMap): DeckId | null {
	if (!_maxDeckByMap.has(map)) _maxDeckByMap.set(map, mapMaxDeck(map));
	return _maxDeckByMap.get(map) ?? null;
}

/** The device's deck offset as requested by the midi_deck_offsets pref (keyed by
 * port name; an absent key means decks 1-2), accepted or refused against its map. */
function _deckOffsetResolution(device: _ResolvedDevice): DeckOffsetResolution {
	if (device.map === null) return { offset: 0, refusal: null };
	const requested = uiPrefs.midi_deck_offsets[device.name] ?? 0;
	return resolveDeckOffset(requested, _mapMaxDeckCached(device.map), device.map.vendor);
}

function _pushLearnLog(entry: LearnLogEntry): void {
	learnLog.unshift(entry);
	if (learnLog.length > LEARN_LOG_CAP) learnLog.length = LEARN_LOG_CAP;
	try {
		_learnTap?.(entry);
	} catch (exc) {
		console.error('[midi] learn tap failed', exc);
	}
}

function _buildIndex(map: DeviceMap): {
	index: Map<string, MidiBinding>;
	lsbIndex: Map<string, MidiBinding>;
} {
	const index = new Map<string, MidiBinding>();
	const lsbIndex = new Map<string, MidiBinding>();
	for (const b of map.bindings) {
		const key = _bindingKey(b.shift === true, b.source);
		if (index.has(key)) {
			throw new Error(
				`DeviceMap ${map.vendor}: duplicate binding for ${key} - maps must be unambiguous`
			);
		}
		index.set(key, b);
		if (b.action.type === 'deck_pitch' && b.action.lsbOffset !== null) {
			if (b.source.kind !== 'cc') {
				throw new Error(`DeviceMap ${map.vendor}: 14-bit deck_pitch must bind a cc source`);
			}
			lsbIndex.set(_chKey(b.source.ch, b.source.id + b.action.lsbOffset), b);
		}
	}
	return { index, lsbIndex };
}

function _resolveMap(portName: string): MapTierResolution {
	return resolveMapTier(_deviceMaps, portName);
}

function _findOutputFor(
	access: MIDIAccess,
	inputName: string,
	occurrence: number
): _MidiOutputPort | null {
	let seen = 0;
	for (const output of access.outputs.values()) {
		// Count connected outputs only, as inputs are counted, or a stale twin shifts every pairing.
		if (output.name !== inputName || output.state !== 'connected') continue;
		if (seen === occurrence) return output;
		seen += 1;
	}
	return null;
}

function _publishResolvedDevices(): void {
	midiState.devices = [..._resolved.values()].map((d) => ({
		id: d.id,
		name: d.name,
		manufacturer: d.manufacturer,
		mapVendor: d.map?.vendor ?? null,
		hasOutput: d.output !== null,
		mapTier: d.tier.mapTier,
		shadowsBuiltin: d.tier.shadowsBuiltin,
		shadowedVendor: d.tier.shadowedVendor,
		maxDeck: d.map === null ? null : _mapMaxDeckCached(d.map)
	}));
}

/** Send the map's connect-time handshake once per (device, map). A plain rescan
 * finds the same map object and sends nothing; an unplug forgets the device
 * (removal loops), so a reconnect sends again; a different map (an installed
 * reload) sends its own. Raw and in order, bypassing the coalescing LED queue. */
function _sendInitHandshake(device: _ResolvedDevice): void {
	const init = device.map?.init;
	if (device.map === null || init === undefined || init.length === 0) {
		_initSentFor.delete(device.id);
		return;
	}
	if (_initSentFor.get(device.id) === device.map) return;
	if (device.output === null) {
		console.error(
			`[midi] ${device.name}: map declares ${init.length} init messages but the device has no MIDI output`
		);
		return; // not marked sent: a later snapshot that adds the output sends it
	}
	for (const message of init) device.output.send([...message]);
	_initSentFor.set(device.id, device.map);
}

function _rescanWebMidiPorts(): void {
	if (_access === null) throw new Error('_rescanWebMidiPorts before WebMIDI init');
	// This page is leaving for djio; attaching handlers now would only be torn down.
	if (_djioRedirectIssued) return;
	const seen = new Set<string>();
	const inputOccurrenceByName = new Map<string, number>();
	for (const input of _access.inputs.values()) {
		if (input.state !== 'connected') continue;
		seen.add(input.id);
		const name = input.name ?? '';
		const occurrence = inputOccurrenceByName.get(name) ?? 0;
		inputOccurrenceByName.set(name, occurrence + 1);
		if (_resolved.has(input.id)) continue;
		const tier = _resolveMap(name);
		const map = tier.map;
		const { index, lsbIndex } =
			map !== null
				? _buildIndex(map)
				: { index: new Map<string, MidiBinding>(), lsbIndex: new Map<string, MidiBinding>() };
		const device: _ResolvedDevice = {
			id: input.id,
			name,
			manufacturer: input.manufacturer ?? '',
			detachInput: () => {
				input.onmidimessage = null;
			},
			output: _findOutputFor(_access, name, occurrence),
			map,
			tier,
			index,
			msbValues: new Map(),
			lsbIndex
		};
		input.onmidimessage = (ev: MIDIMessageEvent) => _dispatch(device, ev);
		_resolved.set(input.id, device);
		_sendInitHandshake(device);
		_rearmTakeover(input.id);
	}
	for (const id of [..._resolved.keys()]) {
		if (!seen.has(id)) {
			const dev = _resolved.get(id);
			if (dev !== undefined) dev.detachInput();
			_resolved.delete(id);
			_ledQueues.delete(id);
			_initSentFor.delete(id);
			setDeviceShiftHeld(id, false);
			_rearmTakeover(id);
		}
	}
	_publishResolvedDevices();
	// EL-17-F11: the installed Electron shell carries MIDI on WebMIDI, so it makes
	// the topology choice Tauri's native snapshot makes. A browser tab does not.
	if (nativeShellKind() !== 'electron') return;
	const target = _audioProfileRedirectTarget();
	if (target === null) return;
	_djioRedirectIssued = true;
	_access.onstatechange = null;
	for (const device of _resolved.values()) device.detachInput();
	window.location.replace(target);
}

function _nativeOutput(deviceId: string): _MidiOutputPort {
	return {
		send(data: number[]): void {
			void invoke('native_midi_send', { deviceId, data }).catch((exc: unknown) => {
				console.error(`[native-midi] output failed for ${deviceId}`, exc);
			});
		}
	};
}

/** Resolve a native snapshot; returns the djio URL this page must leave for, or null to stay. */
function _applyNativeSnapshot(snapshot: _NativeMidiDevice[]): string | null {
	const seen = new Set(snapshot.map((device) => device.id));
	for (const found of snapshot) {
		const existing = _resolved.get(found.id);
		if (existing !== undefined) {
			existing.name = found.name;
			existing.manufacturer = found.manufacturer;
			existing.output = found.hasOutput ? _nativeOutput(found.id) : null;
			_sendInitHandshake(existing);
			continue;
		}
		const tier = _resolveMap(found.name);
		const map = tier.map;
		const { index, lsbIndex } =
			map !== null
				? _buildIndex(map)
				: { index: new Map<string, MidiBinding>(), lsbIndex: new Map<string, MidiBinding>() };
		const device: _ResolvedDevice = {
			id: found.id,
			name: found.name,
			manufacturer: found.manufacturer,
			detachInput: () => {},
			output: found.hasOutput ? _nativeOutput(found.id) : null,
			map,
			tier,
			index,
			msbValues: new Map(),
			lsbIndex
		};
		_resolved.set(found.id, device);
		_sendInitHandshake(device);
		_rearmTakeover(found.id);
	}
	for (const id of [..._resolved.keys()]) {
		if (seen.has(id)) continue;
		_resolved.get(id)?.detachInput();
		_resolved.delete(id);
		_ledQueues.delete(id);
		_initSentFor.delete(id);
		setDeviceShiftHeld(id, false);
		_rearmTakeover(id);
	}
	_publishResolvedDevices();
	return _audioProfileRedirectTarget();
}

/** The djio URL the connected controllers' maps ask for, or null to stay. Shared by
 * the Tauri native snapshot and the Electron WebMIDI rescan (EL-17-F11). */
function _audioProfileRedirectTarget(): string | null {
	const profiles = new Set(
		[..._resolved.values()].flatMap((device) =>
			device.map?.nativeAudioProfile === undefined ? [] : [device.map.nativeAudioProfile]
		)
	);
	if (profiles.size > 1) {
		console.error('[native-midi] connected controller maps request conflicting audio profiles', [
			...profiles
		]);
	} else if (profiles.size === 1) {
		// IOPIN-12: a page already on djio (a stereo-fallback page keeps its
		// param) or on extroute returns null, so a rescan can never loop the reload.
		// Issue #16021: a saved external Mixer Mode map also keeps the page put.
		return djioRedirectTarget(window.location.href, [...profiles][0], {
			savedExternalRouting: hasSavedExternalRouting({
				mode: uiPrefs.mixer_mode,
				outputs: uiPrefs.external_outputs
			})
		});
	}
	return null;
}

/** True when this page is leaving for djio. Every snapshot until navigation lands
 * answers that, so a later initMidi() never subscribes here, and the flag keeps
 * replace() to one call per page. */
async function _rescanNativePorts(): Promise<boolean> {
	const snapshot = await invoke<_NativeMidiDevice[]>('native_midi_snapshot');
	const target = _applyNativeSnapshot(snapshot);
	if (target === null) return false;
	if (!_djioRedirectIssued) {
		_djioRedirectIssued = true;
		await _releaseNativeMidiThenNavigate(target);
	}
	return true;
}

/** IOPIN-12: a page that subscribed before the Mixtour appeared (a hot-plug, or an
 * in-app navigation that dropped djio) must not reload with its listener live: Tauri
 * keeps it registered across the reload, so every press would arrive twice. The
 * unlisten IPC is awaited because a navigation can cancel one still in flight. */
async function _releaseNativeMidiThenNavigate(target: string): Promise<void> {
	if (_nativePollTimer !== null) {
		clearInterval(_nativePollTimer);
		_nativePollTimer = null;
	}
	const unlisten = _nativeUnlisten;
	_nativeUnlisten = null;
	_transport = 'none';
	try {
		await unlisten?.();
	} finally {
		window.location.replace(target);
	}
}

function _valueFor(binding: MidiBinding, src: MidiSource, status: number, d2: number): MidiInputValue {
	if (src.kind === 'note') {
		const pressed = (status & 0xf0) === 0x90 && d2 > 0;
		return { kind: 'button', pressed, velocity: d2 };
	}
	if (src.kind === 'pitchbend') {
		// 14-bit in one message: d1 = LSB, d2 = MSB (handled by caller raw).
		throw new Error('pitchbend values are built in _dispatch, not _valueFor');
	}
	if (binding.ccButton === true) return { kind: 'button', pressed: d2 > 0, velocity: d2 };
	if (binding.relative === true) {
		const decoded = binding.relativeCentered === true ? decodeRelativeCentered(d2) : decodeRelative(d2);
		const unit = binding.relativeUnit === true && decoded !== 0 ? Math.sign(decoded) : decoded;
		return { kind: 'relative', delta: binding.invert === true ? -unit : unit };
	}
	const value01 = d2 / 127;
	return { kind: 'continuous', value01: binding.invert === true ? 1 - value01 : value01, raw: d2 };
}

function _emit(
	device: _ResolvedDevice,
	nativeBinding: MidiBinding,
	value: MidiInputValue,
	log: Omit<LearnLogEntry, 'mapped' | 'note'>
): void {
	// The device's deck offset (0 or 2) shifts every deck field before the handler and the learn log.
	const offset = _deckOffsetResolution(device).offset;
	const binding =
		offset === 0
			? nativeBinding
			: { ...nativeBinding, action: offsetAction(nativeBinding.action, offset) };
	// Shift modifier is runtime-internal state, not a glue action.
	if (binding.action.type === 'shift_modifier') {
		if (value.kind !== 'button') {
			throw new Error('shift_modifier must be bound to a note (button) source');
		}
		setDeviceShiftHeld(device.id, value.pressed);
		// Layer changes can rebind an identical physical CC to a different
		// scalar. Require a fresh pickup rather than carrying its old position
		// into that layer.
		_rearmTakeover(device.id);
		_pushLearnLog({
			...log,
			mapped: true,
			note: `shift ${value.pressed ? 'held' : 'released'}`,
			action: binding.action
		});
		return;
	}
	if (_actionHandler === null) {
		// Loud, not silent: mapping matched but nothing is wired to act.
		_pushLearnLog({
			...log,
			mapped: false,
			note: `no action handler registered (${binding.action.type})`,
			action: binding.action
		});
		console.error('[midi] action arrived before registerActionHandler()', binding.action);
		return;
	}
	const logHandlerError = (exc: unknown): void => {
		_pushLearnLog({
			...log,
			mapped: false,
			note: `handler error: ${String(exc)}`,
			action: binding.action
		});
		console.error('[midi] action handler threw', binding.action, exc);
	};
	try {
		// `log.ts` is `performance.now()` taken at message RECEIPT, at the top of
		// `_dispatch`, so it is already the controller press stamp on the epoch
		// the perf ring uses. A hardware press is the P0 gesture the latency
		// program exists for; without this it filed a plain schedule row and the
		// primary control surface went unmeasured.
		_activeControlId = _bindingKey(binding.shift === true, binding.source);
		let pending: unknown;
		try {
			pending = _actionHandler(binding.action, value, device.id, log.ts);
		} finally {
			_activeControlId = undefined;
		}
		if (
			pending !== undefined &&
			pending !== null &&
			typeof (pending as { then?: unknown }).then === 'function'
		) {
			void (pending as Promise<unknown>).then(
				() => {
					_pushLearnLog({ ...log, mapped: true, note: binding.action.type, action: binding.action });
				},
				(exc: unknown) => {
					logHandlerError(exc);
				}
			);
			return;
		}
	} catch (exc) {
		// Loud fail-fast: the message still lands in the learn log, the error
		// still propagates (no silent swallow).
		logHandlerError(exc);
		throw exc;
	}
	_pushLearnLog({ ...log, mapped: true, note: binding.action.type, action: binding.action });
}

function _dispatch(device: _ResolvedDevice, ev: { data: Uint8Array | null }): void {
	const data = ev.data;
	if (data === null || data.length === 0) return;
	const status = data[0];
	if (status >= 0xf8) return; // realtime clock ticks: pure noise, not logged
	const d1 = data.length > 1 ? data[1] : 0;
	const d2 = data.length > 2 ? data[2] : 0;
	const src = decodeSource(status, d1);
	const log: Omit<LearnLogEntry, 'mapped' | 'note'> = {
		ts: performance.now(),
		deviceId: device.id,
		deviceName: device.name,
		status,
		data1: d1,
		data2: d2,
		decoded: src
	};
	_notifyInputListeners({ ...log, mapNameMatch: device.map?.nameMatch ?? null });
	if (uiPrefs.midi_ignored_ports.includes(device.name)) {
		_pushLearnLog({ ...log, mapped: false, note: 'port ignored by MIDI preference' });
		return;
	}
	if (src === null) {
		_pushLearnLog({ ...log, mapped: false, note: 'undecoded status family (out of P0 scope)' });
		return;
	}
	if (device.map === null) {
		_pushLearnLog({ ...log, mapped: false, note: 'no device map matched this port name' });
		return;
	}
	// 14-bit LSB leg: pairs with a stored MSB, emits the combined value.
	if (src.kind === 'cc') {
		const lsbBinding = device.lsbIndex.get(_chKey(src.ch, src.id));
		if (lsbBinding !== undefined) {
			const msbKey = _chKey(lsbBinding.source.ch, lsbBinding.source.id);
			const msb = device.msbValues.get(msbKey);
			if (msb === undefined) {
				_pushLearnLog({ ...log, mapped: false, note: 'pitch LSB arrived before any MSB - dropped pair' });
				return;
			}
			const raw = combine14(msb, d2);
			const value01raw = raw / 16383;
			const value: MidiInputValue = {
				kind: 'continuous14',
				value01: lsbBinding.invert === true ? 1 - value01raw : value01raw,
				raw
			};
			_emit(device, lsbBinding, value, log);
			return;
		}
	}
	// Binding lookup: shifted layer first while held, unshifted fallback.
	const binding =
		(midiState.shiftHeldByDevice[device.id] === true
			? device.index.get(_bindingKey(true, src))
			: undefined) ?? device.index.get(_bindingKey(false, src));
	if (binding === undefined) {
		_pushLearnLog({ ...log, mapped: false, note: 'unmapped source' });
		return;
	}
	// 14-bit MSB leg: store and wait for the LSB to complete the pair.
	if (
		binding.action.type === 'deck_pitch' &&
		binding.action.lsbOffset !== null &&
		src.kind === 'cc'
	) {
		device.msbValues.set(_chKey(src.ch, src.id), d2);
		_pushLearnLog({
			...log,
			mapped: true,
			note: 'deck_pitch MSB stored (awaiting LSB)',
			action: offsetAction(binding.action, _deckOffsetResolution(device).offset)
		});
		return;
	}
	if (src.kind === 'pitchbend') {
		const raw = combine14(d2, d1); // pitchbend wire order: d1 = LSB, d2 = MSB
		const value01raw = raw / 16383;
		_emit(
			device,
			binding,
			{
				kind: 'continuous14',
				value01: binding.invert === true ? 1 - value01raw : value01raw,
				raw
			},
			log
		);
		return;
	}
	_emit(device, binding, _valueFor(binding, src, status, d2), log);
}

// ------------------------------------------------------------- public API

/** Drop every cached resolution and rescan, so a registry change reaches the
 * ports that are already plugged in. No-op before initMidi(). */
function _reresolvePorts(): void {
	if (_transport === 'webmidi') {
		for (const dev of _resolved.values()) dev.detachInput();
		_resolved.clear();
		_rescanWebMidiPorts();
		return;
	}
	if (_transport === 'native') {
		for (const device of _resolved.values()) {
			const tier = _resolveMap(device.name);
			const map = tier.map;
			const { index, lsbIndex } =
				map !== null
					? _buildIndex(map)
					: { index: new Map<string, MidiBinding>(), lsbIndex: new Map<string, MidiBinding>() };
			device.map = map;
			device.tier = tier;
			device.index = index;
			device.lsbIndex = lsbIndex;
			device.msbValues.clear();
			_sendInitHandshake(device);
		}
		_publishResolvedDevices();
	}
}

/** Validate a map's static shape WITHOUT registering it: the same fail-fast
 * checks registerDeviceMap performs below, minus the registry-clash check
 * (which depends on what is already registered). Exported so a caller
 * committing a whole batch (loadInstalledDeviceMaps()) can prove every map
 * in the batch is registrable BEFORE mutating the registry - the daemon's
 * nameMatch deny list (routes/midi_maps.py) cannot invoke the browser's own
 * regex engine, so it is necessarily partial, and a document it accepted can
 * still fail here. */
export function validateDeviceMap(map: DeviceMap): void {
	if (map.nameMatch.length === 0) {
		throw new Error(`validateDeviceMap(${map.vendor}): nameMatch must be non-empty`);
	}
	new RegExp(map.nameMatch); // fail fast on an invalid pattern
	_buildIndex(map); // fail fast on duplicate/invalid bindings
	_validateInit(map);
}

/** Same ranges as the daemon (routes/midi_maps.py InitMessageDoc): a
 * channel-voice triple. 0xF0+ is refused: WebMIDI opens with sysex:false. */
function _validateInit(map: DeviceMap): void {
	for (const [at, message] of (map.init ?? []).entries()) {
		const ok =
			Array.isArray(message) &&
			message.length === 3 &&
			message.every((b) => Number.isInteger(b)) &&
			message[0] >= 0x80 &&
			message[0] <= 0xef &&
			message[1] >= 0 &&
			message[1] <= 127 &&
			message[2] >= 0 &&
			message[2] <= 127;
		if (!ok) {
			throw new Error(
				`validateDeviceMap(${map.vendor}): init[${at}] must be a [status 0x80-0xEF, data 0-127, data 0-127] triple, got ${JSON.stringify(message)}`
			);
		}
	}
}

/** Register a device map. Call for each supported controller BEFORE
 * initMidi(); registering after init re-resolves connected devices.
 *
 * tier defaults to 'builtin' (a map compiled into the bundle). Maps onboarded
 * at runtime register as 'installed' and shadow their builtin twin. Two maps
 * on the same nameMatch in the SAME tier is a wiring bug, not a shadow, so it
 * throws. */
export function registerDeviceMap(map: DeviceMap, tier: DeviceMapTier = 'builtin'): void {
	validateDeviceMap(map);
	const clash = _deviceMaps.find((e) => e.tier === tier && e.map.nameMatch === map.nameMatch);
	if (clash !== undefined) {
		throw new Error(
			`registerDeviceMap(${map.vendor}): ${tier} map for '${map.nameMatch}' is already registered (${clash.map.vendor}); unregister it first`
		);
	}
	_deviceMaps.push({ map, tier });
	_reresolvePorts();
}

/** Remove one registered map. Returns false when nothing matched, so an
 * uninstall that hit nothing is visible to the caller rather than a silent
 * no-op. Removing an 'installed' map reveals the 'builtin' it shadowed. */
export function unregisterDeviceMap(nameMatch: string, tier: DeviceMapTier): boolean {
	const at = _deviceMaps.findIndex((e) => e.tier === tier && e.map.nameMatch === nameMatch);
	if (at === -1) return false;
	_deviceMaps.splice(at, 1);
	_reresolvePorts();
	return true;
}

/** Every registered map with its tier, for the UI to name what shadows what. */
export function listDeviceMaps(): readonly RegisteredDeviceMap[] {
	return [..._deviceMaps];
}

/** Which map a given WebMIDI port name would resolve to, tier precedence
 * applied. Exposed for the onboarding UI, which has to answer 'is this
 * controller already known' before a device is even connected. */
export function resolveMapForPort(portName: string): DeviceMap | null {
	return _resolveMap(portName).map;
}

/** Register THE action handler (the glue layer). Exactly one; a second
 * registration is a wiring bug and throws. */
export function registerActionHandler(
	handler: (action: MidiAction, value: MidiInputValue, deviceId: string, pressT0Ms: number) => void | Promise<unknown>
): void {
	if (_actionHandler !== null) {
		throw new Error('registerActionHandler: a handler is already registered');
	}
	_actionHandler = handler;
}

/** Register THE takeover rearm listener (takeover-state, at import). */
export function registerTakeoverRearm(listener: (deviceId: string) => void): void {
	_takeoverRearm = listener;
}

const _inputListeners = new Set<(message: MidiInputMessage) => void>();

/** Subscribe to every inbound message (read-only, sends nothing); returns the unsubscribe. */
export function subscribeMidiInput(listener: (message: MidiInputMessage) => void): () => void {
	_inputListeners.add(listener);
	return () => {
		_inputListeners.delete(listener);
	};
}

function _notifyInputListeners(message: MidiInputMessage): void {
	for (const listener of _inputListeners) {
		try {
			listener(message);
		} catch (exc) {
			console.error('[midi] input listener failed', exc);
		}
	}
}

/** Register THE learn tap (midi-ui-state's learn arm); null detaches it. */
export function registerLearnTap(tap: ((entry: LearnLogEntry) => void) | null): void {
	_learnTap = tap;
}

function _rearmTakeover(deviceId: string): void {
	_takeoverRearm?.(deviceId);
}

/** The physical source of the action currently being synchronously handled.
 * It is intentionally undefined for programmatic action-glue calls. */
export function activeMidiControlId(): string | undefined {
	return _activeControlId;
}

/** Release THE action handler. The glue's teardown calls this: without it a
 * detach left the handler registered, so re-attaching after a /performance
 * remount threw 'a handler is already registered'. */
export function unregisterActionHandler(): void {
	_actionHandler = null;
	_activeControlId = undefined;
}

function _hasNativeMidiBridge(): boolean {
	return (
		typeof window !== 'undefined' &&
		typeof (globalThis as Record<string, unknown>)['__TAURI_INTERNALS__'] === 'object'
	);
}

/** Request WebMIDI access (sysex: false - spike 2a: neither controller
 * needs SysEx) and start dispatching. In the installed macOS shell, where
 * WKWebView has no WebMIDI, use the shell's transport-only CoreMIDI bridge.
 * Mapping and action dispatch remain on this one shared code path. */
export async function initMidi(): Promise<void> {
	// The persisted local choice and the daemon-backed preference can hydrate
	// separately. Both intentionally call the same request path, so make the
	// transport initialization itself idempotent: a second request rescans but
	// must not register a second event listener or hot-plug timer.
	if (_transport === 'webmidi') {
		_rescanWebMidiPorts();
		return;
	}
	if (_transport === 'native') {
		await _rescanNativePorts();
		return;
	}
	if (typeof navigator !== 'undefined' && navigator.requestMIDIAccess !== undefined) {
		midiState.permission = 'prompt';
		try {
			_access = await navigator.requestMIDIAccess({ sysex: false });
		} catch (exc) {
			midiState.permission = 'denied';
			throw new Error(`WebMIDI permission denied: ${String(exc)}`);
		}
		_transport = 'webmidi';
		midiState.permission = 'granted';
		_access.onstatechange = () => _rescanWebMidiPorts();
		_rescanWebMidiPorts();
		return;
	}
	if (!_hasNativeMidiBridge()) {
		midiState.permission = 'unsupported';
		throw new Error(
			'MIDI is not supported here (use Chrome/Edge, or the Open DJ macOS app with its native bridge)'
		);
	}
	midiState.permission = 'prompt';
	try {
		// Discover before subscribing. The first native snapshot may add the
		// controller's required audio profile and navigate this page. Registering
		// a Tauri event listener before that navigation leaves the old webview
		// callback alive and every physical message arrives twice after reload.
		if (await _rescanNativePorts()) return;
		_nativeUnlisten = await listen<_NativeMidiMessage>(
			'opendj-native-midi-message',
			(event) => {
				const device = _resolved.get(event.payload.deviceId);
				if (device === undefined) {
					console.error(
						`[native-midi] input arrived for unknown device ${event.payload.deviceId}; rescanning`
					);
					void _rescanNativePorts();
					return;
				}
				_dispatch(device, { data: new Uint8Array(event.payload.data) });
			}
		);
	} catch (exc) {
		midiState.permission = 'denied';
		_nativeUnlisten?.();
		_nativeUnlisten = null;
		throw new Error(`native MIDI bridge failed: ${String(exc)}`);
	}
	_transport = 'native';
	midiState.permission = 'granted';
	_nativePollTimer = setInterval(() => {
		void _rescanNativePorts().catch((exc: unknown) => {
			console.error('[native-midi] hot-plug rescan failed', exc);
		});
	}, 1000);
}

/** Stop listening to every MIDI input and drop the transport: the user turned
 * MIDI off (settings rb.midi_enabled=false). Covers both transports, WebMIDI
 * (input handlers + statechange) and the native shell bridge (event listener +
 * hot-plug poll). The permission is the platform's own fact and is left
 * untouched; the device list empties because nothing is listening to those
 * ports any more. A later initMidi() requests access again and rescans.
 * No-op before initMidi(). */
export function releaseMidiInputs(): void {
	if (_transport === 'none') return;
	if (_access !== null) _access.onstatechange = null;
	for (const dev of _resolved.values()) dev.detachInput();
	_resolved.clear();
	_ledQueues.clear();
	_initSentFor.clear();
	if (_ledTimer !== null) {
		clearInterval(_ledTimer);
		_ledTimer = null;
	}
	if (_nativePollTimer !== null) {
		clearInterval(_nativePollTimer);
		_nativePollTimer = null;
	}
	const unlisten = _nativeUnlisten;
	_nativeUnlisten = null;
	if (unlisten !== null) {
		void Promise.resolve(unlisten()).catch((exc: unknown) => {
			console.error('[native-midi] releasing the message listener failed', exc);
		});
	}
	_access = null;
	_transport = 'none';
	midiState.devices = [];
	clearAllShiftHeld();
}

/** Queue an LED write (Note On, velocity = colour/state - spike 2a: FLX10
 * pad RGB is Note-On velocity 1..127; Mixtour LEDs are plain Note On/Off).
 * Coalesced per (ch,note) and flushed every LED_THROTTLE_MS. */
export function sendLed(deviceId: string, ch: number, note: number, velocity: number): void {
	if (ch < 1 || ch > 16) throw new RangeError(`sendLed: ch must be 1..16, got ${ch}`);
	if (note < 0 || note > 127) throw new RangeError(`sendLed: note must be 0..127, got ${note}`);
	if (velocity < 0 || velocity > 127) {
		throw new RangeError(`sendLed: velocity must be 0..127, got ${velocity}`);
	}
	const device = _resolved.get(deviceId);
	if (device === undefined) {
		throw new Error(`sendLed: unknown device id ${deviceId}`);
	}
	if (device.output === null) {
		throw new Error(`sendLed: device ${device.name} has no MIDI output port`);
	}
	let queue = _ledQueues.get(deviceId);
	if (queue === undefined) {
		queue = new Map();
		_ledQueues.set(deviceId, queue);
	}
	queue.set(`${MIDI_STATUS_NOTE_ON}:${_chKey(ch, note)}`, velocity);
	if (_ledTimer === null) {
		_ledTimer = setInterval(_flushLedQueues, LED_THROTTLE_MS);
	}
}

/** Queue a Control Change write on the SAME coalescing queue as sendLed.
 *
 * Needed for hardware whose level meters are host-driven rather than
 * self-metering: the DDJ-400's channel VU is a CC stream (Bn 02 hh, [PDF]
 * p.2 M12), not a Note On, so it cannot ride the LedRule path. Coalescing
 * matters MORE here than for LEDs - a meter pump emits continuously, and
 * without it a 30 Hz pump on two channels would flood the port.
 *
 * Same fail-fast contract as sendLed: an out-of-range argument or a device
 * with no output port throws rather than silently dropping the write. */
export function sendCc(deviceId: string, ch: number, cc: number, value: number): void {
	if (ch < 1 || ch > 16) throw new RangeError(`sendCc: ch must be 1..16, got ${ch}`);
	if (cc < 0 || cc > 127) throw new RangeError(`sendCc: cc must be 0..127, got ${cc}`);
	if (value < 0 || value > 127) {
		throw new RangeError(`sendCc: value must be 0..127, got ${value}`);
	}
	const device = _resolved.get(deviceId);
	if (device === undefined) {
		throw new Error(`sendCc: unknown device id ${deviceId}`);
	}
	if (device.output === null) {
		throw new Error(`sendCc: device ${device.name} has no MIDI output port`);
	}
	let queue = _ledQueues.get(deviceId);
	if (queue === undefined) {
		queue = new Map();
		_ledQueues.set(deviceId, queue);
	}
	queue.set(`${MIDI_STATUS_CC}:${_chKey(ch, cc)}`, value);
	if (_ledTimer === null) {
		_ledTimer = setInterval(_flushLedQueues, LED_THROTTLE_MS);
	}
}

function _flushLedQueues(): void {
	let any = false;
	for (const [deviceId, queue] of _ledQueues) {
		const device = _resolved.get(deviceId);
		if (device === undefined || device.output === null) {
			// Device unplugged since queueing: drop ITS queue loudly, keep others.
			console.error(`[midi] dropping ${queue.size} queued LED writes for vanished device ${deviceId}`);
			_ledQueues.delete(deviceId);
			continue;
		}
		for (const [key, value] of queue) {
			const [statusStr, chStr, idStr] = key.split(':');
			const status = Number(statusStr);
			const ch = Number(chStr);
			const id = Number(idStr);
			if (status !== MIDI_STATUS_NOTE_ON && status !== MIDI_STATUS_CC) {
				throw new Error(`_flushLedQueues: unknown queued status 0x${status.toString(16)}`);
			}
			device.output.send([status | (ch - 1), id, value]);
			any = true;
		}
		queue.clear();
	}
	if (!any && _ledTimer !== null) {
		clearInterval(_ledTimer);
		_ledTimer = null;
	}
}

/** The resolved DeviceMap for a connected device (glue needs its LedRules). */
export function getDeviceMap(deviceId: string): DeviceMap | null {
	return _resolved.get(deviceId)?.map ?? null;
}

/** The deck offset applied to a connected device (0 = decks 1-2, 2 = decks 3-4). Returns 0
 * for an id that is not a resolved port (practice replica, test maps) and for a refused
 * request (its map binds deck 3 or 4 natively; see getDeviceDeckOffsetRefusal). */
export function getDeviceDeckOffset(deviceId: string): DeckOffset {
	const device = _resolved.get(deviceId);
	return device === undefined ? 0 : _deckOffsetResolution(device).offset;
}

/** Why a connected device's requested decks 3-4 offset was refused; null when not refused. */
export function getDeviceDeckOffsetRefusal(deviceId: string): string | null {
	const device = _resolved.get(deviceId);
	return device === undefined ? null : _deckOffsetResolution(device).refusal;
}

/** TEST-ONLY: is a handler currently registered? Lets the glue's teardown
 * be asserted on the state webmidi actually holds, rather than only on the
 * absence of a throw from a later attach. */
export function _actionHandlerRegisteredForTests(): boolean {
	return _actionHandler !== null;
}

/** TEST-ONLY: reset all module state between unit tests. */
export function _resetMidiForTests(): void {
	for (const dev of _resolved.values()) dev.detachInput();
	_resolved.clear();
	_deviceMaps.length = 0;
	_ledQueues.clear();
	_initSentFor.clear();
	if (_ledTimer !== null) {
		clearInterval(_ledTimer);
		_ledTimer = null;
	}
	_actionHandler = null;
	_inputListeners.clear();
	_nativeUnlisten?.();
	_nativeUnlisten = null;
	if (_nativePollTimer !== null) {
		clearInterval(_nativePollTimer);
		_nativePollTimer = null;
	}
	_access = null;
	_transport = 'none';
	_djioRedirectIssued = false;
	midiState.permission = 'prompt';
	midiState.devices = [];
	clearAllShiftHeld();
	learnLog.length = 0;
	_learnTap = null;
}
