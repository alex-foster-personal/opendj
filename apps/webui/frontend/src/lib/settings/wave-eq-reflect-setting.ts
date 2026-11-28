import type { SettingDef } from './catalog-types';

/** WAVE-EQ-5230: deck waveforms follow the live EQ and filter (Serato/rekordbox). */
export const WAVE_EQ_REFLECT_SETTING: SettingDef = {
	id: 'wave_eq_reflect',
	label: 'Waveforms follow EQ',
	group: 'performance',
	keywords: [
		'waveform',
		'eq',
		'equalizer',
		'filter',
		'kill',
		'low',
		'mid',
		'high',
		'bass',
		'serato',
		'rekordbox'
	],
	title: "Deck waveforms shrink and grow with each deck's EQ and filter",
	detail:
		"When on (default), cutting a deck's low, mid or high EQ, or sweeping its filter, shrinks that band on the deck's wavestack row and overview strip, as Serato and rekordbox do. The gains come from whichever audio engine is playing: the Rust engine reports the strip it runs, and the Web Audio engine reads its own EQ and filter nodes. FILTER and CRUSH's high-pass reshape the bands too; SPACE and ECHO leave them as they are. Same path as the wave_eq_reflect performance command.",
	implemented: true,
	control: { kind: 'boolean' }
};
