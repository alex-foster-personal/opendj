// requirement: ANALYSIS-15581
// [if] the BPM range or grid mode Analysis setting (#10256) is absent from the catalog or loses a preset [then] broken
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let catalog;
let prefs;

before(async () => {
	catalog = await loadTypeScriptModule('src/lib/settings/catalog.ts');
	prefs = await loadTypeScriptModule('src/lib/rb/analysis-choice-prefs.ts');
});

const ROWS = {
	analysis_bpm_range: ['70-180', '70-140', '78-156', '85-170', '93-186'],
	analysis_grid_mode: ['auto', 'fixed', 'dynamic']
};

test('the BPM range and grid mode settings live in group analysis with their presets', () => {
	for (const [id, values] of Object.entries(ROWS)) {
		const row = catalog.SETTINGS_CATALOG.find((s) => s.id === id);
		assert.ok(row, `${id} is in SETTINGS_CATALOG`);
		assert.equal(row.group, 'analysis');
		assert.equal(row.implemented, true);
		assert.ok(row.detail.length > 0, `${id} explains itself`);
		assert.equal(row.control.kind, 'enum');
		assert.deepEqual(
			row.control.options.map((o) => o.value),
			values
		);
	}
});

test('the defaults are the first preset and an unknown value is refused', () => {
	assert.deepEqual(prefs.ANALYSIS_CHOICE_PREF_DEFAULTS, {
		analysis_bpm_range: '70-180',
		analysis_grid_mode: 'auto'
	});
	assert.equal(prefs.parseAnalysisBpmRange('85-170'), '85-170');
	assert.equal(prefs.parseAnalysisBpmRange('60-120'), undefined);
	assert.throws(
		() => prefs.requireAnalysisGridMode('tempo_map', 'analysis_grid_mode'),
		/analysis_grid_mode/
	);
});

test('a setter updates state, persists and syncs only its own key', () => {
	const state = { ...prefs.ANALYSIS_CHOICE_PREF_DEFAULTS };
	let persisted = 0;
	const patches = [];
	const setters = prefs.makeAnalysisChoiceSetters(
		state,
		() => persisted++,
		(p) => patches.push(p)
	);
	setters.setAnalysisBpmRange('93-186');
	setters.setAnalysisGridMode('fixed');
	assert.deepEqual(state, { analysis_bpm_range: '93-186', analysis_grid_mode: 'fixed' });
	assert.equal(persisted, 2);
	assert.deepEqual(patches, [{ analysis_bpm_range: '93-186' }, { analysis_grid_mode: 'fixed' }]);
});
