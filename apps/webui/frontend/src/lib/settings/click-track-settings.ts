import type { SettingDef } from './catalog-types';

// Master click track toggles (DECKUX-16564), split out like vocal-lane-setting.ts.
export const CLICK_TRACK_BEATS_SETTING: SettingDef = {
	id: 'wave_click_beats',
	label: 'Show master beat lines',
	group: 'performance',
	keywords: ['click', 'track', 'master', 'beat', 'beats', 'lines', 'grid', 'white', 'waveform'],
	title: 'Paint the MASTER deck beats as dim white lines behind every deck waveform',
	detail:
		"When on (default), the MASTER deck's beats paint as dim white lines behind every deck waveform. Off hides them. Also settable with PUT /api/v1/ui-prefs (wave_click_beats) and opendj set_waveform_overlay click_beats on|off.",
	implemented: true,
	control: { kind: 'boolean' }
};

export const CLICK_TRACK_PHRASES_SETTING: SettingDef = {
	id: 'wave_click_phrases',
	label: 'Show master phrase lines',
	group: 'performance',
	keywords: ['click', 'track', 'master', 'phrase', 'phrases', 'red', 'lines', 'bars', 'waveform'],
	title: 'Paint the MASTER deck phrase starts as red lines behind every deck waveform',
	detail:
		"When on (default), the MASTER deck's phrase starts (4 bars) paint as red lines behind every deck waveform. Off hides them. Also settable with PUT /api/v1/ui-prefs (wave_click_phrases) and opendj set_waveform_overlay click_phrases on|off.",
	implemented: true,
	control: { kind: 'boolean' }
};
