/**
 * Beat FX SHIMMER taste variants (issue #15524, parent #10228).
 *
 * Def only, no DSP, so settings/variant-families.ts can register the row without
 * pulling the kernel into the settings chunk (#13727).
 */
import { defineVariantSetting } from '$lib/settings/variant-setting';

export const SHIMMER_FX_INTERVAL_VARIANT = defineVariantSetting({
	id: 'variant_fx_shimmer_interval',
	label: 'SHIMMER FX interval',
	group: 'advanced',
	keywords: ['variant', 'fx', 'shimmer', 'interval', 'beat fx'],
	detail: 'Pitch shift in the feedback of the beat FX SHIMMER reverb (issue #15524).',
	variants: [
		{ value: '12', label: '+12 st', summary: 'octave up, classic shimmer' },
		{ value: '7', label: '+7 st', summary: 'fifth up, harmonic sparkle' }
	],
	defaultValue: '12'
});
