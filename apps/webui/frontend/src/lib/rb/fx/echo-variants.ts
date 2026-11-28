/**
 * Color ECHO taste variants (#10067): loop feedback, default division, loop tone
 * and TAPE retune glide; color-fx-graph.ts reads them through onVariantChange.
 *
 * Def only, no DSP, so settings/variant-families.ts can register the rows without
 * pulling the echo kernel into the settings chunk (#13727). Every default is
 * today's value on main.
 */
import { defineVariantSetting } from '$lib/settings/variant-setting';

export const ECHO_FEEDBACK_VARIANT = defineVariantSetting({
	id: 'variant_echo_feedback',
	label: 'Echo feedback',
	group: 'advanced',
	keywords: ['echo', 'feedback', 'repeats', 'tail', 'color'],
	detail: 'Loop gain per repeat of the color ECHO.',
	variants: [
		{ value: 'tight', label: 'Tight', summary: 'feedback 0.45' },
		{ value: 'reference', label: 'Reference', summary: 'feedback 0.55 (today)' },
		{ value: 'long', label: 'Long', summary: 'feedback 0.70' }
	],
	defaultValue: 'reference'
});

export const ECHO_DEFAULT_DIVISION_VARIANT = defineVariantSetting({
	id: 'variant_echo_default_division',
	label: 'Echo default division',
	group: 'advanced',
	keywords: ['echo', 'division', 'beat', 'time', 'color'],
	detail:
		'Beat division the color ECHO starts on when none was picked; applies on the next engage.',
	variants: [
		{ value: 'half', label: 'Half', summary: '1/2 beat' },
		{ value: 'dotted', label: 'Dotted', summary: '3/4 beat (today)' }
	],
	defaultValue: 'dotted'
});

export const ECHO_LOOP_TONE_VARIANT = defineVariantSetting({
	id: 'variant_echo_loop_tone',
	label: 'Echo loop tone',
	group: 'advanced',
	keywords: ['echo', 'loop', 'tone', 'filter', 'dark', 'bright', 'color'],
	detail: 'High-pass and low-pass corners inside the color ECHO loop.',
	variants: [
		{ value: 'dark', label: 'Dark', summary: 'HP 120 Hz, LP 2000 Hz' },
		{ value: 'reference', label: 'Reference', summary: 'HP 180 Hz, LP 3000 Hz (today)' },
		{ value: 'bright', label: 'Bright', summary: 'HP 250 Hz, LP 4500 Hz' }
	],
	defaultValue: 'reference'
});

export const ECHO_TAPE_GLIDE_VARIANT = defineVariantSetting({
	id: 'variant_echo_tape_glide',
	label: 'Echo tape glide',
	group: 'advanced',
	keywords: ['echo', 'tape', 'glide', 'retune', 'pitch'],
	detail: 'How a TAPE echo moves to a new time; heard only in TAPE mode.',
	variants: [
		{ value: 'short', label: 'Short', summary: 'glide 80 ms' },
		{ value: 'reference', label: 'Reference', summary: 'glide 120 ms (today)' },
		{ value: 'long', label: 'Long', summary: 'glide 250 ms' },
		{ value: 'crossfade', label: 'Crossfade', summary: 'no glide: retunes crossfade' }
	],
	defaultValue: 'reference'
});

/** Loop gain per feedback voicing. */
export const ECHO_FEEDBACK_VOICING: Readonly<Record<string, number>> = {
	tight: 0.45,
	reference: 0.55,
	long: 0.7
};

/** Beats per default-division voicing (both are COLOR_FX_ECHO_BEATS members). */
export const ECHO_DEFAULT_DIVISION_BEATS: Readonly<Record<string, 0.5 | 0.75>> = {
	half: 0.5,
	dotted: 0.75
};

/** Loop corners (Hz) per loop-tone voicing. */
export const ECHO_LOOP_TONE_HZ: Readonly<Record<string, { hpHz: number; lpHz: number }>> = {
	dark: { hpHz: 120, lpHz: 2000 },
	reference: { hpHz: 180, lpHz: 3000 },
	bright: { hpHz: 250, lpHz: 4500 }
};

/** TAPE glide time constant (seconds) per voicing; null crossfades the retune. */
export const ECHO_TAPE_GLIDE_VOICING: Readonly<Record<string, number | null>> = {
	short: 0.08,
	reference: 0.12,
	long: 0.25,
	crossfade: null
};
