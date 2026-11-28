/**
 * Edit a slot's own mix in the edit modal: three-band EQ and stems on or off (item 7, owner
 * Mon 16 Nov 2026: "The edit modal doesn't have stems / EQ for the track").
 *
 * Requirements (mini-PRD):
 *   ✔︎ an EQ change saves a whole vector with only that band changed, inside the deck's EQ range
 *     [if] a neutral slot's low band is set to -12 [then] eq_db is {low -12, mid 0, high 0} [else ⛔️]
 *     [if] a band is set to -40 or +9 [then] it is held to -26 or +6, the deck's own range [else ⛔️]
 *   ✔︎ a stem toggle mutes or unmutes one part and keeps the others as they were
 *     [if] vocals are turned off on a slot with no stems in its vector [then] all four parts are
 *         unity and only vocals are muted [else ⛔️]
 *   ✔︎ every other vector field (trim, filter, key shift, master tempo) is kept as it was
 * Pure: the component passes the slot's vector in and saves what comes back.
 */

import { EQ_MAX_DB, EQ_MIN_DB } from '$lib/player/constants';
import type { VectorStemPart, VectorStems } from './sampler-stem-mix';
import type { SamplerVector } from './sampler-types';

export type EqBand = 'low' | 'mid' | 'high';
export const EQ_BANDS: readonly EqBand[] = ['low', 'mid', 'high'];

/** The mix a slot with no vector plays: flat, all parts at unity. */
export const NEUTRAL_VECTOR: SamplerVector = {
	trim_db: 0,
	eq_db: { low: 0, mid: 0, high: 0 },
	filter: 0,
	stems: null,
	key_shift_st: 0,
	master_tempo: true
};

const UNITY_STEMS = (): VectorStems => ({
	vocals: { gain_db: 0, mute: false, solo: false },
	drums: { gain_db: 0, mute: false, solo: false },
	bass: { gain_db: 0, mute: false, solo: false },
	inst: { gain_db: 0, mute: false, solo: false }
});

const clampEq = (db: number): number => Math.min(EQ_MAX_DB, Math.max(EQ_MIN_DB, Math.round(db)));

/** The vector with one EQ band set to `db` (held to the deck's EQ range, whole dB). */
export function vectorWithEq(v: SamplerVector | null, band: EqBand, db: number): SamplerVector {
	if (!Number.isFinite(db))
		throw new RangeError(`vectorWithEq: ${band} must be a number, got ${db}`);
	const base = v ?? NEUTRAL_VECTOR;
	return { ...base, eq_db: { ...base.eq_db, [band]: clampEq(db) } };
}

/** True when the part sounds in this vector (not muted). */
export const stemOn = (v: SamplerVector | null, part: VectorStemPart): boolean =>
	!(v?.stems?.[part].mute ?? false);

/** The vector with one stem part turned on or off; the other parts keep their state. */
export function vectorWithStem(
	v: SamplerVector | null,
	part: VectorStemPart,
	on: boolean
): SamplerVector {
	const base = v ?? NEUTRAL_VECTOR;
	const stems = base.stems ? structuredClone(base.stems) : UNITY_STEMS();
	stems[part] = { ...stems[part], mute: !on, solo: on ? stems[part].solo : false };
	return { ...base, stems };
}

/** "+3 dB", "0 dB", "-12 dB" for a band's readout. */
export const eqText = (db: number): string => `${db > 0 ? '+' : ''}${db} dB`;

/** The vector with its colour filter set (bipolar -1..1, 0 = off), the deck's filter law. */
export function vectorWithFilter(v: SamplerVector | null, filter: number): SamplerVector {
	if (!Number.isFinite(filter)) throw new RangeError(`vectorWithFilter: got ${filter}`);
	const base = v ?? NEUTRAL_VECTOR;
	return { ...base, filter: Math.min(1, Math.max(-1, filter)) };
}

/** Knob position (0..1, 0.5 flat) for a band's dB: the inverse of the deck's eqDbFromKnob. */
export function eqKnobFromDb(db: number): number {
	return db <= 0 ? (1 - db / EQ_MIN_DB) / 2 : (db / EQ_MAX_DB + 1) / 2;
}
