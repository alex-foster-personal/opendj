/**
 * @pytest.mark.requirement WAVEQS-14740
 * Issue #13026: grid-line preference recovery must not invent overlay state.
 *
 * [if] persisted grid-lines preference is invalid [then] load throws naming recovery, [else stop]
 * [if] persisted grid-lines preference is absent [then] the documented default is beats_bars, [else stop]
 * [if] bars is saved and reloaded [then] the renderer grid mode is bars not beats_bars, [else stop]
 */
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const STORAGE_KEY = 'mdt.rb.ui-prefs.v1';
const API_BASE = 'https://wave-grid-lines-setting.example.test';

const REAL_PQTZ_BEATS = [
	{ n: 1, bpm: 127, t: 0.135 },
	{ n: 2, bpm: 127, t: 0.608 },
	{ n: 3, bpm: 127, t: 1.08 },
	{ n: 4, bpm: 127, t: 1.553 },
	{ n: 1, bpm: 127, t: 2.025 },
	{ n: 2, bpm: 127, t: 2.497 },
	{ n: 3, bpm: 127, t: 2.97 },
	{ n: 4, bpm: 127, t: 3.442 }
];

function _fakeEnv(raw) {
	const store = new Map();
	if (raw !== undefined) store.set(STORAGE_KEY, raw);
	globalThis.window = {
		localStorage: {
			getItem: (k) => (store.has(k) ? store.get(k) : null),
			setItem: (k, v) => store.set(k, v),
			removeItem: (k) => store.delete(k)
		},
		addEventListener() {},
		removeEventListener() {}
	};
	globalThis.document = { documentElement: { dataset: {}, style: {} } };
	return { store };
}

async function _loadPrefs() {
	return loadTypeScriptModule('src/lib/rb/prefs.svelte.ts', { viteApiBase: API_BASE });
}

afterEach(() => {
	delete globalThis.window;
	delete globalThis.document;
});

test('WAVEQS-14740 a junk stored wave_grid_lines throws instead of defaulting beats_bars', async () => {
	_fakeEnv(JSON.stringify({ hide_broken_links: false, wave_grid_lines: 'dots' }));
	await assert.rejects(() => _loadPrefs(), /clear the localStorage key to recover/);
	const grid = await loadTypeScriptModule('src/lib/rb/wave-grid-lines.ts');
	assert.equal(grid.parseWaveGridLines('dots'), undefined);
	assert.equal(grid.parseWaveGridLines('beats'), undefined);
});

test('WAVEQS-14740 a blob without the key boots on beats_bars', async () => {
	_fakeEnv(JSON.stringify({ hide_broken_links: false, theme: 'dark' }));
	const { uiPrefs } = await _loadPrefs();
	assert.equal(uiPrefs.wave_grid_lines, 'beats_bars');
	const apply = await loadTypeScriptModule('src/lib/settings/apply.ts', { viteApiBase: API_BASE });
	assert.equal(apply.readSettingValue('wave_grid_lines'), 'beats_bars');
});

test('WAVEQS-14740 bars saved through Settings drives bars-only beat lines, not every beat', async () => {
	_fakeEnv();
	const apply = await loadTypeScriptModule('src/lib/settings/apply.ts', { viteApiBase: API_BASE });
	const { visibleBeatLines } = await loadTypeScriptModule(
		'src/lib/components/rb/wave/wave-math.ts'
	);
	apply.applySettingChange('wave_grid_lines', 'bars');
	assert.equal(apply.readSettingValue('wave_grid_lines'), 'bars');
	const { uiPrefs } = await _loadPrefs();
	assert.equal(uiPrefs.wave_grid_lines, 'bars');
	const bars = visibleBeatLines(
		REAL_PQTZ_BEATS,
		0,
		100,
		360,
		40,
		false,
		undefined,
		undefined,
		'bars'
	);
	const beatsBars = visibleBeatLines(
		REAL_PQTZ_BEATS,
		0,
		100,
		360,
		40,
		false,
		undefined,
		undefined,
		'beats_bars'
	);
	assert.ok(bars.length < beatsBars.length, 'bars must drop non-downbeat lines');
	assert.deepEqual(
		bars.map((line) => line.x),
		[14, 203]
	);
});

test('WAVEQS-14740 the settings catalog row declares the three enum values', async () => {
	const catalog = await loadTypeScriptModule('src/lib/settings/catalog.ts', {
		viteApiBase: API_BASE
	});
	const def = catalog.SETTINGS_CATALOG.find((row) => row.id === 'wave_grid_lines');
	assert.ok(def);
	assert.equal(def.implemented, true);
	assert.equal(def.group, 'performance');
	assert.deepEqual(
		def.control.options.map((option) => option.value),
		['beats_bars', 'bars', 'off']
	);
});
