/**
 * SPACE reverb taste variants (#10078): the tail length, the full-wet level and
 * the engine (convolver or the #9817 FDN); color-fx-graph.ts reads them through
 * onVariantChange.
 *
 * Def only, no DSP, so settings/variant-families.ts can register the rows without
 * pulling the color graph into the settings chunk (#13727).
 */
import { defineVariantSetting } from '$lib/settings/variant-setting';

export const REVERB_RT60_MID_VARIANT = defineVariantSetting({
	id: 'variant_reverb_rt60_mid',
	label: 'SPACE reverb decay',
	group: 'advanced',
	keywords: ['reverb', 'space', 'rt60', 'decay', 'tail', 'length'],
	detail: 'RT60 of the color knob SPACE tail (the half-amount position of the reverb law).',
	variants: [
		{ value: 'short', label: 'Short', summary: 'RT60 1.2 s' },
		{ value: 'reference', label: 'Reference', summary: 'RT60 2.6 s (today)' },
		{ value: 'long', label: 'Long', summary: 'RT60 4.0 s' }
	],
	defaultValue: 'reference'
});

export const REVERB_FULL_WET_VARIANT = defineVariantSetting({
	id: 'variant_reverb_full_wet',
	label: 'SPACE reverb full wet',
	group: 'advanced',
	keywords: ['reverb', 'space', 'wet', 'level', 'return', 'loudness'],
	detail: "SPACE wet level at full send, as a step on the ladder around today's return.",
	variants: [
		{ value: 'lower', label: '-9 dB', summary: "today's return -3 dB" },
		{ value: 'reference', label: '-6 dB', summary: "today's return (today)" },
		{ value: 'higher', label: '-3 dB', summary: "today's return +3 dB" }
	],
	defaultValue: 'reference'
});

export const REVERB_ENGINE_VARIANT = defineVariantSetting({
	id: 'variant_reverb_engine',
	label: 'SPACE reverb engine',
	group: 'advanced',
	keywords: ['reverb', 'space', 'engine', 'fdn', 'convolver'],
	detail: 'Which engine renders SPACE; a switch waits for the current tail to ring out.',
	variants: [
		{ value: 'convolver', label: 'Convolver', summary: "today's SPACE impulse (today)" },
		{ value: 'fdn', label: 'FDN', summary: '#9817 kernel at matched RT60 and level' }
	],
	defaultValue: 'convolver'
});

/** SPACE RT60 (seconds) per decay voicing; `reference` is SPACE_RT60_SEC. */
export const REVERB_RT60_MID_SEC: Readonly<Record<string, number>> = {
	short: 1.2,
	reference: 2.6,
	long: 4.0
};

/** SPACE full-wet offset (dB) on today's return, per full-wet voicing. */
export const REVERB_FULL_WET_OFFSET_DB: Readonly<Record<string, number>> = {
	lower: -3,
	reference: 0,
	higher: 3
};

export type SpaceEngine = 'convolver' | 'fdn';
export const REVERB_ENGINES: readonly SpaceEngine[] = ['convolver', 'fdn'];
