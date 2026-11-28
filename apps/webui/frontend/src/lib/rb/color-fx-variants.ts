/**
 * Color knob taste variants (#10063): the SPACE / ECHO wet return and the send
 * tone end points; color-fx-graph.ts reads them through onVariantChange.
 *
 * Def only, no DSP, so settings/variant-families.ts can register the rows without
 * pulling the color graph into the settings chunk (#13727).
 */
import { defineVariantSetting } from '$lib/settings/variant-setting';

export const COLORFX_WET_RETURN_VARIANT = defineVariantSetting({
	id: 'variant_colorfx_wet_return',
	label: 'Color FX wet return',
	group: 'advanced',
	keywords: ['color', 'colour', 'space', 'echo', 'wet', 'return', 'level'],
	detail: 'Return gain of the SPACE and ECHO color effects.',
	variants: [
		{ value: 'soft', label: 'Soft', summary: 'return gain 0.6' },
		{ value: 'reference', label: 'Reference', summary: 'return gain 0.8 (today)' },
		{ value: 'full', label: 'Full', summary: 'return gain 1.0' }
	],
	defaultValue: 'reference'
});

export const COLORFX_SEND_TONE_VARIANT = defineVariantSetting({
	id: 'variant_colorfx_send_tone',
	label: 'Color FX send tone',
	group: 'advanced',
	keywords: ['color', 'colour', 'space', 'echo', 'send', 'tone', 'dark', 'bright'],
	detail: 'Far end points of the dark and bright SPACE / ECHO send filters.',
	variants: [
		{ value: 'narrow', label: 'Narrow', summary: 'dark end 1000 Hz, bright end 1600 Hz' },
		{
			value: 'reference',
			label: 'Reference',
			summary: 'dark end 700 Hz, bright end 2400 Hz (today)'
		},
		{ value: 'wide', label: 'Wide', summary: 'dark end 500 Hz, bright end 3600 Hz' }
	],
	defaultValue: 'reference'
});

/** Return gain per wet-return voicing (applies to both ECHO and SPACE). */
export const COLORFX_WET_RETURN_GAIN: Readonly<Record<string, number>> = {
	soft: 0.6,
	reference: 0.8,
	full: 1.0
};

/** Far end points (Hz) of the dark lowpass and bright highpass sends, per send-tone voicing. */
export const COLORFX_SEND_TONE_ENDS: Readonly<
	Record<string, { darkHzFar: number; brightHzFar: number }>
> = {
	narrow: { darkHzFar: 1000, brightHzFar: 1600 },
	reference: { darkHzFar: 700, brightHzFar: 2400 },
	wide: { darkHzFar: 500, brightHzFar: 3600 }
};
