// requirement: MIXUX-16899 (issue #9773, channel fader curve)
// [if] a curve's gain at 0, 0.25, 0.5, 0.75 or 1 drifts from the table [then] fail
// [if] linear (the default) is not the identity, so today's fader law changes [then] fail
// [if] the Settings row, the pref or the ui_pref agent path cannot set the curve [then] fail
// [if] the engine writes fader position instead of the curved gain, or a change does not re-apply [then] fail
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const STORAGE_KEY = 'mdt.rb.ui-prefs.v1';
const API_BASE = 'https://channel-fader-curve.example.test';

function _fakeEnv(raw) {
	const store = new Map();
	if (raw !== undefined) store.set(STORAGE_KEY, raw);
	globalThis.window = {
		localStorage: {
			getItem: (k) => (store.has(k) ? store.get(k) : null),
			setItem: (k, v) => store.set(k, v)
		}
	};
	globalThis.document = { documentElement: { dataset: {}, style: {} } };
	return store;
}

/** A full stored blob (today's defaults) with `overrides` on top, so only the field under test is off. */
async function _blobWith(overrides) {
	_fakeEnv();
	const prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts', { viteApiBase: API_BASE });
	return JSON.stringify({ ...JSON.parse(JSON.stringify(prefs.uiPrefs)), ...overrides });
}

afterEach(() => {
	delete globalThis.window;
	delete globalThis.document;
});

const TABLE = {
	slow: [0, 0.0625, 0.25, 0.5625, 1],
	linear: [0, 0.25, 0.5, 0.75, 1],
	fast: [0, 0.4375, 0.75, 0.9375, 1]
};
const POSITIONS = [0, 0.25, 0.5, 0.75, 1];

test('gain table at 0, 0.25, 0.5, 0.75 and 1 for slow, linear and fast', async () => {
	const law = await loadTypeScriptModule('src/lib/rb/channel-fader-gain-law.ts');
	for (const [curve, expected] of Object.entries(TABLE)) {
		POSITIONS.forEach((x, i) => {
			const gain = law.channelFaderGainFor(curve, x);
			assert.ok(
				Math.abs(gain - expected[i]) < 1e-12,
				`${curve}(${x}) = ${gain}, want ${expected[i]}`
			);
		});
	}
	assert.throws(() => law.channelFaderGainFor('bogus', 0.5), /Unhandled channel fader curve/);
});

test('linear is the default and reproduces the old law (gain = position) exactly', async () => {
	const law = await loadTypeScriptModule('src/lib/rb/channel-fader-gain-law.ts');
	for (let i = 0; i <= 100; i++) {
		const x = i / 100;
		assert.equal(law.channelFaderGainFor('linear', x), x);
		assert.equal(law.liveChannelFaderGainFor(x), x, 'linear before any setter runs');
	}
	_fakeEnv();
	const prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts', { viteApiBase: API_BASE });
	assert.equal(prefs.uiPrefs.channel_fader_curve, 'linear');
});

test('the live law follows the selected curve and fires listeners only on a change', async () => {
	const law = await loadTypeScriptModule('src/lib/rb/channel-fader-gain-law.ts');
	let applied = 0;
	const off = law.onChannelFaderCurveLawChange(() => (applied += 1));
	law.setChannelFaderCurveLaw('fast');
	assert.equal(applied, 1);
	assert.equal(law.liveChannelFaderGainFor(0.5), 0.75);
	law.setChannelFaderCurveLaw('fast');
	assert.equal(applied, 1, 'the same curve again re-applies nothing');
	law.setChannelFaderCurveLaw('slow');
	assert.equal(law.liveChannelFaderGainFor(0.5), 0.25);
	law.setChannelFaderCurveLaw('linear');
	assert.equal(applied, 3);
	off();
});

test('the pref setter and the stored blob refuse an unknown curve', async () => {
	_fakeEnv();
	const prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts', { viteApiBase: API_BASE });
	assert.throws(
		() => prefs.setChannelFaderCurve('bogus'),
		/channel_fader_curve must be slow, linear or fast/
	);
	_fakeEnv(await _blobWith({ channel_fader_curve: 'bogus' }));
	await assert.rejects(
		loadTypeScriptModule('src/lib/rb/prefs.svelte.ts', { viteApiBase: API_BASE }),
		/channel_fader_curve must be slow\|linear\|fast/
	);
});

test('a stored curve loads and drives the live law', async () => {
	const store = _fakeEnv(await _blobWith({ channel_fader_curve: 'slow' }));
	const prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts', { viteApiBase: API_BASE });
	assert.equal(prefs.uiPrefs.channel_fader_curve, 'slow');
	prefs.setChannelFaderCurve('fast');
	assert.equal(JSON.parse(store.get(STORAGE_KEY)).channel_fader_curve, 'fast');
});

test('the Settings catalog row exists in the mixer group with slow, linear and fast', async () => {
	const { SETTINGS_CATALOG } = await loadTypeScriptModule('src/lib/settings/catalog.ts');
	const row = SETTINGS_CATALOG.find((s) => s.id === 'channel_fader_curve');
	assert.ok(row, 'channel_fader_curve is in the catalog');
	assert.equal(row.group, 'mixer');
	assert.equal(row.implemented, true);
	assert.deepEqual(
		row.control.options.map((o) => o.value),
		['slow', 'linear', 'fast']
	);
});

test('agent parity: ui_pref channel_fader_curve fast reaches apply, and bogus is refused', async () => {
	const { SETTINGS_CATALOG } = await loadTypeScriptModule('src/lib/settings/catalog.ts');
	const uiPref = await loadTypeScriptModule('src/lib/settings/ui-pref-command.ts');
	const calls = [];
	const apply = (id, value) => calls.push([id, value]);
	uiPref.runUiPrefCommand(
		{ id: 'channel_fader_curve', value: 'fast' },
		{ catalog: SETTINGS_CATALOG, apply }
	);
	assert.deepEqual(calls, [['channel_fader_curve', 'fast']]);
	assert.throws(
		() =>
			uiPref.runUiPrefCommand(
				{ id: 'channel_fader_curve', value: 'bogus' },
				{ catalog: SETTINGS_CATALOG, apply }
			),
		/must be one of slow\|linear\|fast/
	);
});

test('agent parity: applySettingChange sets and reads back the curve', async () => {
	_fakeEnv();
	const apply = await loadTypeScriptModule('src/lib/settings/apply.ts', { viteApiBase: API_BASE });
	assert.ok(apply.ALLOWED_SETTING_KEYS.includes('channel_fader_curve'));
	assert.equal(apply.readSettingValue('channel_fader_curve'), 'linear');
	apply.applySettingChange('channel_fader_curve', 'slow');
	assert.equal(apply.readSettingValue('channel_fader_curve'), 'slow');
	assert.throws(
		() => apply.applySettingChange('channel_fader_curve', 'bogus'),
		/slow, linear or fast/
	);
	apply.applySettingChange('channel_fader_curve', 'linear');
});

test('engine wiring: every fader gain write goes through the curve, and a change re-applies', async () => {
	const engine = await readFile('src/lib/rb/audio-engine.svelte.ts', 'utf8');
	assert.match(
		engine,
		/_setParam\(nodes\.fader\.gain, liveChannelFaderGainFor\(value\)\)/,
		'setFader'
	);
	assert.match(
		engine,
		/param\.setTargetAtTime\(liveChannelFaderGainFor\(value\), at, PARAM_SMOOTH_S\)/,
		'scheduleStep'
	);
	assert.match(
		engine,
		/const gain = liveChannelFaderGainFor\(level\);[\s\S]*handoverCurves\(gain\)/,
		'handover'
	);
	assert.match(engine, /onChannelFaderCurveLawChange\(\(\) => _applyChannelFaders\(\)\)/);
	assert.match(
		engine,
		/_setParam\(nodes\.fader\.gain, liveChannelFaderGainFor\(mixerState\.channels\[deck\]\.fader\)\)/,
		're-apply goes through the smoothed _setParam path'
	);
	const core = await readFile('src/lib/rb/deck-channel-graph-core.ts', 'utf8');
	assert.match(core, /fader\.gain\.value = faderGainFor\(ch\.fader\)/);
	const graph = await readFile('src/lib/rb/deck-channel-graph.ts', 'utf8');
	assert.match(graph, /faderGainFor: liveChannelFaderGainFor/);
});
