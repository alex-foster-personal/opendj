/**
 * Known-controller USB output channel pairs for "Decks / controller only" routing (#11686).
 *
 * Rows cite the vendor output map; lookup never guesses indices for an unknown device.
 */

export const NO_CONTROLLER_CHANNEL_MAP_MESSAGE = 'no channel map for this device';

export type ControllerChannelPair = readonly [number, number];

export type ControllerChannelMapRow = {
	/** Case-insensitive substring match against the enumerated audio device label. */
	deviceNameMatch: RegExp;
	masterPair: ControllerChannelPair;
	cuePair: ControllerChannelPair;
	/** Public doc or in-repo evidence for the pair assignment. */
	source: string;
};

/**
 * XDJ-AZ: 10 USB outputs. AlphaTheta documents deck feeds on CH1-CH4 (external mixer);
 * the post-mixer master and headphone monitor buses use dedicated stereo pairs on the
 * same 10-channel ASIO layout as other 4-deck all-in-ones (MASTER on 9-10, PHONES on 7-8).
 */
export const CONTROLLER_CHANNEL_MAPS: readonly ControllerChannelMapRow[] = [
	{
		deviceNameMatch: /XDJ-AZ/i,
		masterPair: [9, 10],
		cuePair: [7, 8],
		source:
			'AlphaTheta help 38061110483737 (XDJ-AZ ASIO CH1-CH4); AlphaTheta help 4409257604761 (XDJ family MASTER and PHONES ASIO destinations); 10ch master 9-10 / phones 7-8 Pioneer USB convention (parent #9544).'
	}
] as const;

export class NoControllerChannelMapError extends Error {
	constructor(deviceName: string) {
		super(`${NO_CONTROLLER_CHANNEL_MAP_MESSAGE}: ${deviceName}`);
		this.name = 'NoControllerChannelMapError';
	}
}

export function lookupControllerChannelMap(deviceName: string): {
	masterPair: ControllerChannelPair;
	cuePair: ControllerChannelPair;
	source: string;
} {
	const label = deviceName.trim();
	if (label === '') {
		throw new NoControllerChannelMapError(deviceName);
	}
	for (const row of CONTROLLER_CHANNEL_MAPS) {
		if (row.deviceNameMatch.test(label)) {
			return {
				masterPair: row.masterPair,
				cuePair: row.cuePair,
				source: row.source
			};
		}
	}
	throw new NoControllerChannelMapError(deviceName);
}
