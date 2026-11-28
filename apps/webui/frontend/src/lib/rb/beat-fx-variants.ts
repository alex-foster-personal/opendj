/**
 * Beat FX unit taste variants (issue #10070): level law, default depth and trails on OFF.
 *
 * Def only, no DSP, so settings/variant-families.ts can register the rows without
 * pulling beat-fx-unit into the settings chunk (same shape as pitch-fx-variants.ts).
 */
import { defineVariantSetting } from '$lib/settings/variant-setting';

export const BEAT_FX_LEVEL_LAW_VARIANT = defineVariantSetting({
	id: 'variant_beatfx_level_law',
	label: 'Beat FX level law',
	group: 'advanced',
	keywords: ['variant', 'fx', 'beat fx', 'level', 'depth', 'law'],
	detail: 'How the beat FX LEVEL/DEPTH knob trades dry against wet (issue #10070).',
	variants: [
		{ value: 'balance', label: 'Balance', summary: 'dry falls as wet rises' },
		{ value: 'dry_held', label: 'Dry held', summary: 'dry stays full, wet adds on top' }
	],
	defaultValue: 'balance'
});

export const BEAT_FX_DEFAULT_DEPTH_VARIANT = defineVariantSetting({
	id: 'variant_beatfx_default_depth',
	label: 'Beat FX default depth',
	group: 'advanced',
	keywords: ['variant', 'fx', 'beat fx', 'level', 'depth', 'default'],
	detail: 'LEVEL/DEPTH a beat FX unit starts at before it is touched (issue #10070).',
	variants: [
		{ value: '-9', label: '-9 dB', summary: 'subtle, sits under the mix' },
		{ value: '-6', label: '-6 dB', summary: 'balanced' },
		{ value: '-3', label: '-3 dB', summary: 'forward, effect leads' }
	],
	defaultValue: '-6'
});

export const BEAT_FX_TRAILS_VARIANT = defineVariantSetting({
	id: 'variant_beatfx_trails',
	label: 'Beat FX trails on OFF',
	group: 'advanced',
	keywords: ['variant', 'fx', 'beat fx', 'trails', 'off', 'tail'],
	detail: 'What the beat FX tail does when the unit is switched OFF (issue #10070).',
	variants: [
		{ value: 'ring', label: 'Ring out', summary: 'tail decays naturally after OFF' },
		{ value: 'stop', label: 'Stop', summary: 'tail cuts the moment OFF is pressed' }
	],
	defaultValue: 'ring'
});
