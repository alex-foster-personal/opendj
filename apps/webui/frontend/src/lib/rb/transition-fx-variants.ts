/**
 * Transition move taste variants (issue #10091 / #15777).
 *
 * Def only, no DSP: echo_out (#9847), deck_brake (#9851) and deck_backspin (#9852) read
 * their default here when they land, and an explicit command argument always wins.
 */
import { defineVariantSetting } from '$lib/settings/variant-setting';

export const ECHO_OUT_TAIL_VARIANT = defineVariantSetting({
	id: 'variant_echo_out_tail',
	label: 'Echo out tail target',
	group: 'advanced',
	keywords: ['variant', 'transition', 'echo out', 'tail'],
	detail: 'Level the echo out tail settles to under the next track (issue #10091).',
	variants: [
		{ value: 'clean', label: '-20 dB', summary: 'tail fades well under the next track' },
		{ value: 'reference', label: '-12 dB', summary: 'reference tail level' },
		{ value: 'long', label: '-6 dB', summary: 'long, loud tail that hangs over the mix' }
	],
	defaultValue: 'reference'
});

export const BRAKE_CURVE_VARIANT = defineVariantSetting({
	id: 'variant_brake_curve',
	label: 'Brake curve',
	group: 'advanced',
	keywords: ['variant', 'transition', 'brake', 'curve'],
	detail: 'Shape of the deck brake slow-down (issue #10091).',
	variants: [
		{ value: '0.5', label: '0.5', summary: 'fast early drop, long crawl to stop' },
		{ value: '1', label: '1 (linear)', summary: 'linear slow-down' },
		{ value: '2', label: '2', summary: 'holds speed, then stops hard' }
	],
	defaultValue: '1'
});

export const BACKSPIN_PEAK_VARIANT = defineVariantSetting({
	id: 'variant_backspin_peak',
	label: 'Backspin peak',
	group: 'advanced',
	keywords: ['variant', 'transition', 'backspin', 'peak'],
	detail: 'Peak reverse speed of the deck backspin (issue #10091).',
	variants: [
		{ value: '-2', label: '-2x', summary: 'moderate reverse spin' },
		{ value: '-4', label: '-4x', summary: 'fast, aggressive reverse spin' }
	],
	defaultValue: '-2'
});

/** An explicit command argument always wins; otherwise the variant's value (issue #10091). */
export function resolveMoveDefault<T>(explicit: T | undefined, variantValue: T): T {
	return explicit !== undefined ? explicit : variantValue;
}
