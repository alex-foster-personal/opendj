/**
 * The reactive WebMIDI surface state, with no MIDI runtime attached.
 *
 * Why a leaf module: the headphone cluster's MIDI status glyph is on the
 * /performance first paint and reads only this state. Importing it from
 * webmidi.svelte.ts made the whole WebMIDI/native transport (port scanning,
 * dispatch, LED queue, the Tauri event bridge) first-paint weight on every
 * boot, controller or not. webmidi writes this object and re-exports it, so
 * every existing import path keeps reading the one instance.
 *
 * Requirements (mini-PRD):
 *   ✔︎ this module imports nothing at runtime.
 *     [if] webmidi.svelte.ts lands in the performance bundle again [then ⛔️] broken
 *   ✔︎ per-device shift never bleeds across controller ids.
 *     [if] SHIFT held on device A makes device B fire shifted bindings [then ⛔️] broken
 *   ✔︎ unplug clears only that device's shift entry.
 *     [if] one device disconnects while others still hold shift [then ⛔️] broken
 *   ✔︎ release and test reset clear the whole record.
 *     [if] clearAllShiftHeld or _resetMidiForTests runs with stale entries [then ⛔️] broken
 */

import type { DeckId } from '$lib/rb/deck-id';

export type MidiPermission = 'unsupported' | 'prompt' | 'granted' | 'denied';

/** One connected MIDI device as the UI + glue see it. */
export interface MidiDeviceInfo {
	/** WebMIDI input port id (primary identity for dispatch + LEDs). */
	id: string;
	name: string;
	manufacturer: string;
	/** vendor of the resolved DeviceMap; null = no map matched (learn-log
	 * only device). */
	mapVendor: string | null;
	/** True when a same-named output port exists (LED feedback possible). */
	hasOutput: boolean;
	/** Tier of the resolved map; null when no map matched. */
	mapTier: 'builtin' | 'installed' | null;
	/** True only when an installed map resolved and a builtin map would also have matched. */
	shadowsBuiltin: boolean;
	/** Vendor of the builtin map an installed one shadows; null when none is shadowed. */
	shadowedVendor: string | null;
	/** Highest deck the resolved map binds natively; null = no map, or a map with no deck.
	 * The device row reads it to refuse a decks 3-4 offset (CTRL deck offset, #10105). */
	maxDeck: DeckId | null;
}

/** Reactive WebMIDI surface state. */
export const midiState: {
	permission: MidiPermission;
	devices: MidiDeviceInfo[];
	/** Shift layer per connected device id (CTRL: one controller never shifts another). */
	shiftHeldByDevice: Record<string, boolean>;
	/** Derived: any device holds shift. Read-only display state for the TopBar and panel. */
	shiftHeld: boolean;
} = $state({
	permission: 'prompt',
	devices: [],
	shiftHeldByDevice: {},
	shiftHeld: false
});

function _recomputeShiftHeld(): void {
	midiState.shiftHeld = Object.values(midiState.shiftHeldByDevice).some(Boolean);
}

/** Set one device's shift layer; released entries are dropped. */
export function setDeviceShiftHeld(deviceId: string, held: boolean): void {
	const next = { ...midiState.shiftHeldByDevice };
	if (held) next[deviceId] = true;
	else delete next[deviceId];
	midiState.shiftHeldByDevice = next;
	_recomputeShiftHeld();
}

/** Clear every device's shift layer (release / reset). */
export function clearAllShiftHeld(): void {
	midiState.shiftHeldByDevice = {};
	midiState.shiftHeld = false;
}
