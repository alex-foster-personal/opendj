/**
 * Master click track toggles (DECKUX-16564), persisted beside show_vocal_lane
 * and plumbed the same way (vocal-lane-prefs.ts).
 *
 * - wave_click_beats: dim white line on each MASTER beat behind every deck row.
 * - wave_click_phrases: red line on each MASTER phrase start behind every deck row.
 * Both default ON.
 */
export interface ClickTrackPrefsState {
	wave_click_beats: boolean;
	wave_click_phrases: boolean;
}

export const CLICK_TRACK_PREF_DEFAULTS: ClickTrackPrefsState = {
	wave_click_beats: true,
	wave_click_phrases: true
};

const CLICK_TRACK_KEYS = ['wave_click_beats', 'wave_click_phrases'] as const;

/** Absent keys keep the default; a present non-boolean throws naming the storage key. */
export function validateClickTrackPrefFields(
	parsed: Partial<Record<keyof ClickTrackPrefsState, unknown>>,
	storageKey: string
): Partial<ClickTrackPrefsState> {
	const out: Partial<ClickTrackPrefsState> = {};
	for (const key of CLICK_TRACK_KEYS) {
		const value = parsed[key];
		if (value === undefined) continue;
		if (typeof value !== 'boolean') {
			throw new Error(
				`${storageKey}: malformed prefs blob (${key} is not a boolean) - ` +
					'clear the localStorage key to recover'
			);
		}
		out[key] = value;
	}
	return out;
}

export interface ClickTrackSetters {
	setWaveClickBeats(next: boolean): void;
	setWaveClickPhrases(next: boolean): void;
}

/** Every setter writes localStorage AND PUTs /api/v1/ui-prefs (agent parity). */
export function makeClickTrackSetters(
	state: ClickTrackPrefsState,
	persist: () => void,
	syncDiskPrefs: (patch: Partial<ClickTrackPrefsState>) => void
): ClickTrackSetters {
	const setter = (key: keyof ClickTrackPrefsState) => (next: boolean) => {
		state[key] = next;
		persist();
		syncDiskPrefs({ [key]: next });
	};
	return {
		setWaveClickBeats: setter('wave_click_beats'),
		setWaveClickPhrases: setter('wave_click_phrases')
	};
}
