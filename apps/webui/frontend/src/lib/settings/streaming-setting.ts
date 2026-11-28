import type { SettingDef } from './catalog-types';

// NOWP issue #15401. Split out of catalog.ts, which sits at the frontend file-size gate.
export const STREAMING_SETTING: SettingDef = {
	id: 'streaming',
	label: 'Streaming',
	group: 'performance',
	keywords: [
		'stream',
		'streaming',
		'obs',
		'overlay',
		'browser source',
		'now playing',
		'websocket',
		'twitch',
		'text file'
	],
	title: 'Show the track you are playing on a stream through OBS',
	detail:
		'Copy the overlay URL into an OBS browser source, or point OBS at the now-playing text file or WebSocket input. The OBS password is stored but never shown again.',
	implemented: true,
	control: { kind: 'streaming' }
};
