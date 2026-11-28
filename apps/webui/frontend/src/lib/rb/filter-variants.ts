/**
 * Channel FILTER taste variants (#10081, spec 06 Features B and C): how the
 * corner follows a fast knob turn (glide domain and time constant) and the
 * resonance ceiling. color-fx-graph.ts reads the glide pair through its voicing
 * patches; filter-resonance.ts maps the ceiling.
 *
 * Def only, no DSP, so settings/variant-families.ts can register the rows without
 * pulling the FILTER graph into the settings chunk (#13727). Web engine only: the
 * Rust engine keeps the shipped law, so the mirror reports these `active: false`
 * while it plays.
 */
import type { FilterGlideDomain } from '$lib/player/constants';
import { defineVariantSetting } from '$lib/settings/variant-setting';

export const FILTER_GLIDE_DOMAIN_VARIANT = defineVariantSetting({
	id: 'variant_filter_glide_domain',
	label: 'FILTER glide domain',
	group: 'advanced',
	keywords: ['filter', 'glide', 'hz', 'octave', 'fast', 'turn', 'sweep'],
	detail: 'How the FILTER corner follows a fast knob turn.',
	variants: [
		{ value: 'hz', label: 'Hertz', summary: 'one-pole on the corner in Hz (today)' },
		{ value: 'octave', label: 'Octave', summary: 'one-pole on log2 of the corner' }
	],
	defaultValue: 'hz'
});

export const FILTER_GLIDE_TIME_VARIANT = defineVariantSetting({
	id: 'variant_filter_glide_time',
	label: 'FILTER glide time',
	group: 'advanced',
	keywords: ['filter', 'glide', 'time', 'fast', 'smooth', 'turn', 'sweep'],
	detail: 'Time constant of the FILTER corner glide.',
	variants: [
		{ value: 'fast', label: 'Fast', summary: '5 ms' },
		{ value: 'reference', label: 'Reference', summary: '10 ms (today)' },
		{ value: 'smooth', label: 'Smooth', summary: '20 ms' }
	],
	defaultValue: 'reference'
});

export const FILTER_RESONANCE_CEILING_VARIANT = defineVariantSetting({
	id: 'variant_filter_resonance_ceiling',
	label: 'FILTER resonance ceiling',
	group: 'advanced',
	keywords: ['filter', 'resonance', 'parameter', 'q', 'peak', 'scream'],
	detail: 'Linear Q of the FILTER at full PARAMETER.',
	variants: [
		{ value: 'mild', label: 'Mild', summary: 'Q 2' },
		{ value: 'reference', label: 'Reference', summary: 'Q 4 (today)' },
		{ value: 'screaming', label: 'Screaming', summary: 'Q 8' }
	],
	defaultValue: 'reference'
});

/** Glide domain per glide-domain value. */
export const FILTER_GLIDE_DOMAIN_BY_VARIANT: Readonly<Record<string, FilterGlideDomain>> = {
	hz: 'hz',
	octave: 'octave'
};

/** Glide time constant (s) per glide-time value; reference equals FILTER_GLIDE_S. */
export const FILTER_GLIDE_SEC_BY_VARIANT: Readonly<Record<string, number>> = {
	fast: 0.005,
	reference: 0.01,
	smooth: 0.02
};

/** Resonance ceiling as linear Q at full PARAMETER; reference equals FILTER_RES_Q_MAX_LINEAR. */
export const FILTER_RES_CEILING_Q_BY_VARIANT: Readonly<Record<string, number>> = {
	mild: 2,
	reference: 4,
	screaming: 8
};
