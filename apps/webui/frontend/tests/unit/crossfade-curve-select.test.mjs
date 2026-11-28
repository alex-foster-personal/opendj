// requirement: MIXUX-08
// requirement: MIXUX-16170 (issue #9771, linear curve)
// requirement: MIXUX-16174 (issue #9772, sharp cut curve)
// [if] crossfade curve pref defaults [then] magic is selected and tbd curves cannot be set
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

test('default crossfade curve is magic', async () => {
	const prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts');
	assert.equal(prefs.uiPrefs.crossfade_curve, 'magic');
});

test('tbd crossfade curves are disabled in the dropdown markup', async () => {
	const src = await readFile('src/lib/components/rb/mixer/CrossfadeCurveSelect.svelte', 'utf8');
	assert.match(src, /bass swap \(tbd\)/);
	assert.match(src, /disabled=\{option\.disabled\}/);
});

test('setCrossfadeCurve rejects unbuilt curves', async () => {
	const prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts');
	assert.throws(() => prefs.setCrossfadeCurve('bass_swap'), /not implemented/i);
});

// Issue #9771: linear (constant-voltage) curve.
// [if] linear cannot be picked, or its gain is not 1 / 0.5 / 0 at own side / centre / far side [then] fail
// [if] magic's equal-power values change, or a THRU channel follows the crossfader [then] fail
const POSITIONS = [0, 0.25, 0.5, 0.75, 1];

test('linear is selectable in the select, the Settings row and the setter, and persists in the pref', async () => {
	const src = await readFile('src/lib/components/rb/mixer/CrossfadeCurveSelect.svelte', 'utf8');
	assert.match(src, /\{ value: 'linear', label: 'linear' \}/);
	const { SETTINGS_CATALOG } = await loadTypeScriptModule('src/lib/settings/catalog.ts');
	const row = SETTINGS_CATALOG.find((s) => s.id === 'crossfade_curve');
	assert.deepEqual(
		row.control.options.map((o) => o.value),
		['magic', 'linear', 'sharp_cut']
	);
	const prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts');
	prefs.setCrossfadeCurve('linear');
	assert.equal(prefs.uiPrefs.crossfade_curve, 'linear');
	prefs.setCrossfadeCurve('magic');
	const prefsSrc = await readFile('src/lib/rb/prefs.svelte.ts', 'utf8');
	assert.match(prefsSrc, /_persist\(\);\s*setCrossfaderCurveLaw\(next\);/);
});

test('gain table at 0, 0.25, 0.5, 0.75 and 1 for magic and linear', async () => {
	const law = await loadTypeScriptModule('src/lib/rb/crossfader-gain-law.ts');
	const round = (v) => Math.round(v * 1e6) / 1e6;
	const magic = POSITIONS.map((x) => [
		round(law.crossfaderGainFor('A', x)),
		round(law.crossfaderGainFor('B', x))
	]);
	assert.deepEqual(magic, [
		[1, 0],
		[0.92388, 0.382683],
		[0.707107, 0.707107],
		[0.382683, 0.92388],
		[0, 1]
	]);
	const linear = POSITIONS.map((x) => [
		law.linearCrossfaderGainFor('A', x),
		law.linearCrossfaderGainFor('B', x)
	]);
	assert.deepEqual(linear, [
		[1, 0],
		[0.75, 0.25],
		[0.5, 0.5],
		[0.25, 0.75],
		[0, 1]
	]);
});

test('the engine law follows the selected curve, re-applies on a change, and THRU ignores the crossfader', async () => {
	const law = await loadTypeScriptModule('src/lib/rb/crossfader-gain-law.ts');
	let applied = 0;
	const off = law.onCrossfaderCurveLawChange(() => (applied += 1));
	assert.equal(law.liveCrossfaderGainFor('A', 0.5), Math.cos(Math.PI / 4), 'magic by default');
	law.setCrossfaderCurveLaw('linear');
	assert.equal(applied, 1);
	assert.equal(law.liveCrossfaderGainFor('A', 0.5), 0.5);
	assert.equal(law.liveCrossfaderGainFor('B', 0), 0);
	for (const curve of ['linear', 'sharp_cut', 'magic']) {
		law.setCrossfaderCurveLaw(curve);
		for (const x of POSITIONS)
			assert.equal(law.liveCrossfaderGainFor('THRU', x), 1, `${curve} THRU at ${x}`);
	}
	off();
	const engine = await readFile('src/lib/rb/audio-engine.svelte.ts', 'utf8');
	assert.match(engine, /onCrossfaderCurveLawChange\(\(\) => _applyCrossfader\(\)\)/);
	assert.match(
		engine,
		/const gain = liveCrossfaderGainFor\(mixerState\.channels\[deck\]\.assign, x\)/
	);
});

test('agent parity: the ui_pref command (opendj ui-pref crossfade_curve linear) reaches the Settings write path', async () => {
	const { SETTINGS_CATALOG } = await loadTypeScriptModule('src/lib/settings/catalog.ts');
	const { runUiPrefCommand } = await loadTypeScriptModule('src/lib/settings/ui-pref-command.ts');
	const calls = [];
	runUiPrefCommand(
		{ id: 'crossfade_curve', value: 'linear' },
		{ catalog: SETTINGS_CATALOG, apply: (id, v) => calls.push([id, v]) }
	);
	assert.deepEqual(calls, [['crossfade_curve', 'linear']]);
	assert.throws(() =>
		runUiPrefCommand(
			{ id: 'crossfade_curve', value: 'bass_swap' },
			{ catalog: SETTINGS_CATALOG, apply: () => {} }
		)
	);
	const apply = await readFile('src/lib/settings/apply.ts', 'utf8');
	assert.match(
		apply,
		/if \(value !== 'magic' && value !== 'linear' && value !== 'sharp_cut'\)[\s\S]{0,180}setCrossfadeCurve\(value\);/
	);
});

test('the select itself carries the explainer, since a disabled option may never show its own tooltip', async () => {
	const src = await readFile('src/lib/components/rb/mixer/CrossfadeCurveSelect.svelte', 'utf8');
	const select = src.slice(src.indexOf('<select'), src.indexOf('>', src.indexOf('<select')));
	assert.match(select, /title=\{`\$\{selectedLabel\}\. \$\{plannedTitle\('crossfade-curve'\)\}`\}/);
});

// Issue #9772: sharp cut (scratch) curve.
// [if] sharp cut cannot be picked, or its gain is not 1 to 97 percent of travel then 0 by the end [then] fail
test('sharp cut gain table at 0, 0.5, 0.96, 0.985 and 1', async () => {
	const law = await loadTypeScriptModule('src/lib/rb/crossfader-gain-law.ts');
	const at = (assign, x) => Math.round(law.sharpCutCrossfaderGainFor(assign, x) * 1e9) / 1e9;
	assert.deepEqual(
		[0, 0.5, 0.96, 0.985, 1].map((x) => at('A', x)),
		[1, 1, 1, 0.5, 0]
	);
	assert.deepEqual(
		[1, 0.5, 0.04, 0.015, 0].map((x) => at('B', x)),
		[1, 1, 1, 0.5, 0],
		'B mirrors A'
	);
	assert.equal(at('THRU', 1), 1);
	law.setCrossfaderCurveLaw('sharp_cut');
	assert.equal(
		law.liveCrossfaderGainFor('A', 0.985),
		at('A', 0.985),
		'the engine law follows sharp cut'
	);
	law.setCrossfaderCurveLaw('magic');
});

test('sharp cut is selectable in the select and the setter, and the ui_pref path accepts it', async () => {
	const src = await readFile('src/lib/components/rb/mixer/CrossfadeCurveSelect.svelte', 'utf8');
	assert.match(src, /\{ value: 'sharp_cut', label: 'sharp cut' \}/);
	const prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts');
	prefs.setCrossfadeCurve('sharp_cut');
	assert.equal(prefs.uiPrefs.crossfade_curve, 'sharp_cut');
	prefs.setCrossfadeCurve('magic');
	const { SETTINGS_CATALOG } = await loadTypeScriptModule('src/lib/settings/catalog.ts');
	const { runUiPrefCommand } = await loadTypeScriptModule('src/lib/settings/ui-pref-command.ts');
	const calls = [];
	runUiPrefCommand(
		{ id: 'crossfade_curve', value: 'sharp_cut' },
		{ catalog: SETTINGS_CATALOG, apply: (id, v) => calls.push([id, v]) }
	);
	assert.deepEqual(calls, [['crossfade_curve', 'sharp_cut']]);
});
