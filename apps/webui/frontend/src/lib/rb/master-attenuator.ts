/**
 * Master attenuator (issue #10098): a fixed 0, -6 or -12 dB under the master volume and the
 * calibrated ceiling, for a hot amplifier, so the master slider keeps its resolution (mimicked,
 * XDJ-XZ / DJM utility settings, https://docs.pioneerdj.com/Manuals/XDJ_XZ_DRI1625B_manual/?Page=125).
 *
 * `masterGainValue` is the single source for the master gain the engine writes. The engine
 * registers its applier here so the setting row and the command reach the live gain without the
 * prefs module importing the engine.
 */

export const MASTER_ATTENUATOR_DB_VALUES = [0, -6, -12] as const;
export type MasterAttenuatorDb = (typeof MASTER_ATTENUATOR_DB_VALUES)[number];

/** Throws, naming the allowed set, for anything but 0, -6 or -12. */
export function assertMasterAttenuatorDb(value: unknown): asserts value is MasterAttenuatorDb {
	if (!(MASTER_ATTENUATOR_DB_VALUES as readonly unknown[]).includes(value)) {
		throw new RangeError(
			`master_attenuator_db must be one of ${MASTER_ATTENUATOR_DB_VALUES.join('|')} dB; got ${String(value)}`
		);
	}
}

/** The attenuator as a linear gain: 1, 0.501, 0.251. */
export function masterAttenuatorLinear(db: MasterAttenuatorDb): number {
	return db === 0 ? 1 : 10 ** (db / 20);
}

/** The master gain value: master volume times the ceiling multiplier times the attenuator. */
export function masterGainValue(
	master: number,
	ceilingMultiplier: number,
	attenuatorDb: MasterAttenuatorDb
): number {
	return master * ceilingMultiplier * masterAttenuatorLinear(attenuatorDb);
}

/**
 * #1475 M enforcement: a static gain ceiling, not a limiter. `_ceilingDbfs` is
 * the level captured by the M control at some tap; enabling it attenuates
 * the engine's master gain by a fixed amount so 0 dBFS (full scale) lands at that
 * captured level instead. It never boosts, and it never reads the current
 * signal, so there is no attack/release and nothing here colors the sound -
 * disabling removes the attenuation exactly. See audio-engine-types.ts for
 * the rationale against a look-ahead limiter.
 */
let _ceilingDbfs: number | null = null;
let _ceilingEnabled = false;

/** The engine's setLevelCeiling: the calibrated ceiling the M control pushes in. */
export function setMasterCeiling(dbfs: number | null, enabled: boolean): void {
	_ceilingDbfs = dbfs;
	_ceilingEnabled = enabled;
}

/** Everything under the master volume: the #1475 ceiling times the attenuator. */
export function masterCeilingMultiplier(attenuatorDb: MasterAttenuatorDb): number {
	const ceiling =
		!_ceilingEnabled || _ceilingDbfs === null ? 1 : Math.min(1, 10 ** (_ceilingDbfs / 20));
	return masterGainValue(1, ceiling, attenuatorDb);
}

/** The master meter's hover note, or '' at 0 dB. */
export function masterAttenuatorNote(db: MasterAttenuatorDb): string {
	return db === 0 ? '' : ` The master attenuator is at ${db} dB, under the master volume.`;
}

let _applier: (() => void) | null = null;

/** The engine's live master-gain re-apply; null unplugs it. */
export function registerMasterAttenuatorApplier(applier: (() => void) | null): void {
	_applier = applier;
}

/** The attenuator setting changed: re-apply the live master gain, if a graph is built. */
export function announceMasterAttenuator(): void {
	_applier?.();
}
