import type { SettingDef } from './catalog-types';

const SHARED_ANALYZER_DETAIL =
	'Runs in the same analyzer pass as the other grid/key/sections lanes; the pass runs when any of them is on. Manual per-track orders ignore this toggle. Also via PUT /api/v1/ui-prefs.';

export const AUTO_ANALYZE_SETTINGS: SettingDef[] = [
	{
		id: 'auto_analyze_grid',
		label: 'Analyze grid on import',
		group: 'analysis',
		keywords: ['analyze', 'analyse', 'import', 'auto', 'bpm', 'beatgrid', 'grid'],
		title: 'Run beatgrid analysis automatically on newly imported tracks',
		detail: `Default on. ${SHARED_ANALYZER_DETAIL} Example: PUT /api/v1/ui-prefs {"auto_analyze_grid": true}.`,
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'auto_analyze_key',
		label: 'Analyze key on import',
		group: 'analysis',
		keywords: ['analyze', 'analyse', 'import', 'auto', 'key', 'camelot'],
		title: 'Run key analysis automatically on newly imported tracks',
		detail: `Default on. ${SHARED_ANALYZER_DETAIL}`,
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'auto_analyze_sections',
		label: 'Analyze sections on import',
		group: 'analysis',
		keywords: ['analyze', 'analyse', 'import', 'auto', 'phrase', 'sections', 'structure'],
		title: 'Run section/phrase analysis automatically on newly imported tracks',
		detail: `Default on. ${SHARED_ANALYZER_DETAIL}`,
		implemented: true,
		control: { kind: 'boolean' }
	},
	{
		id: 'auto_analyze_vocals',
		label: 'Analyze vocals on import',
		group: 'analysis',
		keywords: ['analyze', 'analyse', 'import', 'auto', 'vocal', 'vocals'],
		title: 'Fill vocal cache automatically when stems exist (slow lane)',
		detail:
			'Default off. Derived from stem bundles only; import never makes stems. Manual per-track vocals orders ignore this toggle. PUT /api/v1/ui-prefs {"auto_analyze_vocals": true}.',
		implemented: true,
		control: { kind: 'boolean' }
	}
];

/** #10256: the global BPM range and grid mode the own beatgrid producer reads at the start of each job. */
export const ANALYSIS_CHOICE_SETTINGS: SettingDef[] = [
	{
		id: 'analysis_bpm_range',
		label: 'BPM range',
		group: 'analysis',
		keywords: [
			'analyze',
			'analyse',
			'bpm',
			'range',
			'tempo',
			'octave',
			'double',
			'half',
			'rekordbox'
		],
		title: 'BPM range the beatgrid analysis picks the tempo octave in',
		detail:
			'Default 70-180. A track whose tempo could read at half or double speed is analysed inside this range, as in rekordbox Preferences > Analysis; a range set on the track itself still wins. Applies to tracks analysed after the change; re-analyse a track to use it. Also via PUT /api/v1/ui-prefs {"analysis_bpm_range": "85-170"}.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: '70-180', label: '70-180 (default)' },
				{ value: '70-140', label: '70-140' },
				{ value: '78-156', label: '78-156' },
				{ value: '85-170', label: '85-170' },
				{ value: '93-186', label: '93-186' }
			]
		}
	},
	{
		id: 'analysis_grid_mode',
		label: 'Grid mode',
		group: 'analysis',
		keywords: ['analyze', 'analyse', 'grid', 'beatgrid', 'fixed', 'dynamic', 'tempo', 'rekordbox'],
		title: 'Fixed tempo or dynamic tempo map for beatgrid analysis',
		detail:
			'Auto (default) uses the configured grid fitter. Fixed fits one tempo for the whole track; Dynamic allows a tempo map with constant regions. Applies to tracks analysed after the change. Also via PUT /api/v1/ui-prefs {"analysis_grid_mode": "fixed"}.',
		implemented: true,
		control: {
			kind: 'enum',
			options: [
				{ value: 'auto', label: 'Auto (default)' },
				{ value: 'fixed', label: 'Fixed' },
				{ value: 'dynamic', label: 'Dynamic' }
			]
		}
	}
];

/** Every Settings > Analysis row, in display order. */
export const ANALYSIS_SETTINGS: SettingDef[] = [
	...AUTO_ANALYZE_SETTINGS,
	...ANALYSIS_CHOICE_SETTINGS
];
