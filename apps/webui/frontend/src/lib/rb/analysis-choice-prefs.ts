/**
 * Settings > Analysis choices (#10256): the global BPM range preset and the
 * fixed or dynamic grid mode the own beatgrid producer reads from ui-prefs.json
 * (apps/analysis/backends/analysis_prefs.py) at the start of each analysis job.
 */
export const ANALYSIS_BPM_RANGES = ['70-180', '70-140', '78-156', '85-170', '93-186'] as const;
export type AnalysisBpmRange = (typeof ANALYSIS_BPM_RANGES)[number];

export const ANALYSIS_GRID_MODES = ['auto', 'fixed', 'dynamic'] as const;
export type AnalysisGridMode = (typeof ANALYSIS_GRID_MODES)[number];

export interface AnalysisChoicePrefsState {
	analysis_bpm_range: AnalysisBpmRange;
	analysis_grid_mode: AnalysisGridMode;
}

export const ANALYSIS_CHOICE_PREF_DEFAULTS: AnalysisChoicePrefsState = {
	analysis_bpm_range: '70-180',
	analysis_grid_mode: 'auto'
};

export function parseAnalysisBpmRange(value: unknown): AnalysisBpmRange | undefined {
	return (ANALYSIS_BPM_RANGES as readonly unknown[]).includes(value)
		? (value as AnalysisBpmRange)
		: undefined;
}

export function parseAnalysisGridMode(value: unknown): AnalysisGridMode | undefined {
	return (ANALYSIS_GRID_MODES as readonly unknown[]).includes(value)
		? (value as AnalysisGridMode)
		: undefined;
}

export function requireAnalysisBpmRange(value: unknown, key: string): AnalysisBpmRange {
	const parsed = parseAnalysisBpmRange(value);
	if (parsed === undefined)
		throw new Error(`${key} must be ${ANALYSIS_BPM_RANGES.join('|')}, got ${String(value)}`);
	return parsed;
}

export function requireAnalysisGridMode(value: unknown, key: string): AnalysisGridMode {
	const parsed = parseAnalysisGridMode(value);
	if (parsed === undefined)
		throw new Error(`${key} must be ${ANALYSIS_GRID_MODES.join('|')}, got ${String(value)}`);
	return parsed;
}

/** The two fields from a stored localStorage blob; a present but unknown value throws, naming the blob. */
export function validateAnalysisChoicePrefFields(
	parsed: Partial<Record<keyof AnalysisChoicePrefsState, unknown>>,
	storageKey: string
): Partial<AnalysisChoicePrefsState> {
	const out: Partial<AnalysisChoicePrefsState> = {};
	if (parsed.analysis_bpm_range !== undefined) {
		out.analysis_bpm_range = requireAnalysisBpmRange(
			parsed.analysis_bpm_range,
			`${storageKey}: analysis_bpm_range`
		);
	}
	if (parsed.analysis_grid_mode !== undefined) {
		out.analysis_grid_mode = requireAnalysisGridMode(
			parsed.analysis_grid_mode,
			`${storageKey}: analysis_grid_mode`
		);
	}
	return out;
}

/** Copy the server's values into `state` (GET /api/v1/ui-prefs hydrate); unknown values are left alone. */
export function hydrateAnalysisChoicePrefs(
	state: AnalysisChoicePrefsState,
	body: Partial<Record<keyof AnalysisChoicePrefsState, unknown>>
): void {
	const range = parseAnalysisBpmRange(body.analysis_bpm_range);
	if (range !== undefined) state.analysis_bpm_range = range;
	const mode = parseAnalysisGridMode(body.analysis_grid_mode);
	if (mode !== undefined) state.analysis_grid_mode = mode;
}

export interface AnalysisChoiceSetters {
	setAnalysisBpmRange(next: AnalysisBpmRange): void;
	setAnalysisGridMode(next: AnalysisGridMode): void;
}

export function makeAnalysisChoiceSetters(
	state: AnalysisChoicePrefsState,
	persist: () => void,
	syncDiskPrefs: (patch: Partial<AnalysisChoicePrefsState>) => void
): AnalysisChoiceSetters {
	return {
		setAnalysisBpmRange(next) {
			state.analysis_bpm_range = next;
			persist();
			syncDiskPrefs({ analysis_bpm_range: next });
		},
		setAnalysisGridMode(next) {
			state.analysis_grid_mode = next;
			persist();
			syncDiskPrefs({ analysis_grid_mode: next });
		}
	};
}
