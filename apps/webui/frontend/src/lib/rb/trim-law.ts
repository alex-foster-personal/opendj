/**
 * TRIM range (issue #10108): the TRIM knob tops out at +6 dB (default, today's linear law
 * `knob * TRIM_MAX_GAIN`) or +9 dB (mimicked, rekordbox TRIM and DJM-900NXS2 TRIM: silence to
 * +9 dB with unity at the centre detent, https://manualsnet.com/pioneer/djm-900nxs2).
 *
 * Law: below the centre both ranges are linear in gain to silence (`knob * 2`); above it +6 stays
 * linear in gain and +9 is linear in dB, 0 dB at 0.5 to +9 dB at 1. The Rust engine mirrors this
 * in `trim_gain_from_knob` (apps/audio-engine/src/mixer.rs); both read
 * apps/audio-engine/tests/fixtures/trim-law.json.
 *
 * Leaf module (no runes): the engines register their appliers here so the setting row and the
 * command reach the live trim stages without the prefs module importing an engine.
 */
import { TRIM_MAX_GAIN } from '$lib/player/constants';

export const TRIM_RANGE_DB_VALUES = [6, 9] as const;
export type TrimRangeDb = (typeof TRIM_RANGE_DB_VALUES)[number];
export const DEFAULT_TRIM_RANGE_DB: TrimRangeDb = 6;

/** Throws, naming the allowed set, for anything but 6 or 9. */
export function assertTrimRangeDb(value: unknown): asserts value is TrimRangeDb {
	if (!(TRIM_RANGE_DB_VALUES as readonly unknown[]).includes(value)) {
		throw new RangeError(
			`trim_range_db must be one of ${TRIM_RANGE_DB_VALUES.join('|')} dB; got ${String(value)}`
		);
	}
}

function _clamp01(v: number): number {
	return Math.min(1, Math.max(0, v));
}

/** The trim knob (0..1, 0.5 unity) as a linear gain under the given range. */
export function trimGainFromKnob(knob: number, rangeDb: TrimRangeDb): number {
	switch (rangeDb) {
		case 6:
			return knob * TRIM_MAX_GAIN;
		case 9:
			return knob <= 0.5 ? knob * TRIM_MAX_GAIN : 10 ** (((knob - 0.5) * 2 * 9) / 20);
		default: {
			const _exhaustive: never = rangeDb;
			throw new Error(`Unhandled trim range: ${String(_exhaustive)}`);
		}
	}
}

/** The knob position (clamped 0..1) that gives this linear gain under the given range. */
export function trimKnobFromGain(gain: number, rangeDb: TrimRangeDb): number {
	switch (rangeDb) {
		case 6:
			return _clamp01(gain / TRIM_MAX_GAIN);
		case 9:
			return _clamp01(gain <= 1 ? gain / TRIM_MAX_GAIN : 0.5 + (20 * Math.log10(gain)) / (2 * 9));
		default: {
			const _exhaustive: never = rangeDb;
			throw new Error(`Unhandled trim range: ${String(_exhaustive)}`);
		}
	}
}

/** The trim stage gain: the knob's gain times the deck's auto gain (AUTOGAIN-02). */
export function trimStageLinear(
	knob: number,
	autoGainLinear: number,
	rangeDb: TrimRangeDb
): number {
	return trimGainFromKnob(knob, rangeDb) * autoGainLinear;
}

/** The knob's gain in dB as hover text: `TRIM +3.0 dB`, `TRIM 0.0 dB`, `TRIM -∞ dB` at silence. */
export function trimDbLabel(knob: number, rangeDb: TrimRangeDb): string {
	const gain = trimGainFromKnob(knob, rangeDb);
	if (gain <= 0) return 'TRIM -∞ dB';
	const db = 20 * Math.log10(gain);
	const text = Math.abs(db) < 0.05 ? '0.0' : db.toFixed(1);
	return `TRIM ${db >= 0.05 ? '+' : ''}${text} dB`;
}

const _appliers = new Set<() => void>();

/** An engine's live trim stage re-apply; returns its unregister. */
export function registerTrimRangeApplier(applier: () => void): () => void {
	_appliers.add(applier);
	return () => {
		_appliers.delete(applier);
	};
}

/** The range setting changed: re-apply every registered engine's trim stages. */
export function announceTrimRange(): void {
	for (const applier of _appliers) applier();
}
