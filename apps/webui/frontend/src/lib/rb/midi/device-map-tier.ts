/**
 * Which registered DeviceMap a MIDI port resolves to, and from which tier
 * (#15311). Pure: no WebMIDI, no runes, so the device row and its tests read
 * the same answer the dispatcher acts on.
 */

import type { DeviceMap } from '$lib/rb/midi/midi-types';

/** Where a registered map came from. Precedence is TIERED, not array order:
 * an 'installed' map (onboarded at runtime and persisted by the daemon) always
 * beats the 'builtin' map compiled into the bundle, whichever registered
 * first. Order-dependent precedence would make resolution depend on module
 * evaluation order, which nothing here controls. */
export type DeviceMapTier = 'builtin' | 'installed';

export interface RegisteredDeviceMap {
	map: DeviceMap;
	tier: DeviceMapTier;
}

export interface MapTierResolution {
	map: DeviceMap | null;
	mapTier: DeviceMapTier | null;
	/** True only when an installed map won and a builtin map would also have matched. */
	shadowsBuiltin: boolean;
	/** Vendor of the first builtin map the installed one shadows; null when none. */
	shadowedVendor: string | null;
}

function _firstMatch(
	entries: readonly RegisteredDeviceMap[],
	tier: DeviceMapTier,
	portName: string
): DeviceMap | null {
	for (const entry of entries) {
		if (entry.tier === tier && new RegExp(entry.map.nameMatch, 'i').test(portName))
			return entry.map;
	}
	return null;
}

/** Installed first, then builtin: see DeviceMapTier. */
export function resolveMapTier(
	entries: readonly RegisteredDeviceMap[],
	portName: string
): MapTierResolution {
	const installed = _firstMatch(entries, 'installed', portName);
	const builtin = _firstMatch(entries, 'builtin', portName);
	if (installed !== null) {
		return {
			map: installed,
			mapTier: 'installed',
			shadowsBuiltin: builtin !== null,
			shadowedVendor: builtin?.vendor ?? null
		};
	}
	return {
		map: builtin,
		mapTier: builtin === null ? null : 'builtin',
		shadowsBuiltin: false,
		shadowedVendor: null
	};
}
