/**
 * Beat FX ROLL taste variants (issue #10087); roll-fx-kernel.ts reads and re-exports them.
 *
 * Def only, no DSP, so settings/variant-families.ts can register the rows without
 * pulling the kernel into the settings chunk (#13727).
 */
import { defineVariantSetting } from '$lib/settings/variant-setting';

export const ROLL_LEVEL_LAW_VARIANT = defineVariantSetting({
	id: 'variant_roll_level_law',
	label: 'ROLL FX level law',
	group: 'advanced',
	keywords: ['variant', 'fx', 'roll', 'level', 'depth', 'beat fx'],
	detail:
		'How LEVEL/DEPTH blends dry and the ROLL repeat; applies at the next knob move (issue #10087).',
	variants: [
		{ value: 'equal-power', label: 'Equal power', summary: 'dry cos, roll sin across LEVEL/DEPTH' },
		{ value: 'equal-gain', label: 'Linear', summary: 'dry 1 - x, roll x' },
		{ value: 'dry-held', label: 'Dry held', summary: 'dry stays full to the centre, roll adds' }
	],
	defaultValue: 'equal-power'
});

export const ROLL_SEAM_EDGE_VARIANT = defineVariantSetting({
	id: 'variant_roll_seam_edge',
	label: 'ROLL FX seam edge',
	group: 'advanced',
	keywords: ['variant', 'fx', 'roll', 'seam', 'click', 'beat fx'],
	detail:
		'Edge at each beat FX ROLL repeat seam, from the next repeat (issue #10087). Deck rolls keep the stretcher seam until #16980.',
	variants: [
		{ value: 'hard', label: 'Hard', summary: 'no fade at the seam' },
		{ value: 'edge-1ms', label: '1 ms', summary: '1 ms raised-cosine at each seam' },
		{ value: 'edge-3ms', label: '3 ms', summary: '3 ms raised-cosine at each seam' }
	],
	defaultValue: 'edge-1ms'
});

export const ROLL_SEAM_EDGE_MS = { hard: 0, 'edge-1ms': 1, 'edge-3ms': 3 } as const;
export type RollSeamEdge = keyof typeof ROLL_SEAM_EDGE_MS;
