/**
 * ION Discover DJ: practice-only, layout-only map entry (issue #10935, ADR-0137).
 *
 * NO WIRE HERE. ION never published a MIDI implementation chart for this unit
 * (docs/controller/research/ION-DISCOVER-DJ-MIDI-sources.md, requirement MIDI-11953), so
 * nothing in this file is a transcription of a wire.
 *
 * The panel (tools/deck-diagrams/devices/ion-discover-dj/panel.json) declares every control's
 * wire unavailable (`midi: null`); `resolveControl` returns `unwired` for those without
 * consulting the map. This map exists so the practice registry can name the device.
 * `bindings` is empty and there are no `hints`: nothing fires and nothing lights.
 *
 * NOT IN DEVICE_MAP_REGISTRY, on purpose, and never exported to the engine (`live: false`).
 * `nameMatch` is `(?!)`, which matches no port, so this map can never claim a Discover DJ
 * (or a Discover DJ Pro). If ION ever publishes wires or a hardware capture exists, put them
 * in the panel builder, bind them here and narrow midi-map-ion-discover-dj.test.mjs again.
 */

import type { DeviceMap, DeviceMapEntry } from '$lib/rb/midi/midi-types';

export const ION_DISCOVER_DJ_MAP: DeviceMap = {
	vendor: 'ION Audio',
	// Matches no port name: the map is practice-only and must never claim hardware.
	nameMatch: '(?!)',
	bindings: []
};

/** Self-registration: maps/entries.ts discovers this export, so no shared list names this map. */
export const DEVICE_MAP_ENTRIES: readonly DeviceMapEntry[] = [
	{ key: 'ION_DISCOVER_DJ_MAP', map: ION_DISCOVER_DJ_MAP, live: false }
];
