// requirement: VARIANT-15847
// Issue #10057: taste variants on the performance bus. set_variant flips a variant as the settings
// row does; the query mirror lists every registered variant with value, default and options.
// [if] set_variant names a registered id and one of its options [then] readVariant and the mirror read it back, and the settings row sees it
// [if] set_variant names an unknown id or a value outside the options [then] it is refused naming both and nothing changes
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let ipc, variants, prefs, rust, VARIANT_REGISTRY;
let uninstall;

before(async () => {
	({ ipc, variants, prefs, rust, VARIANT_REGISTRY } = await loadTypeScriptModule(
		'tests/unit/fixtures/variant-ipc-entry.ts',
		{ viteApiBase: 'http://127.0.0.1:9' }
	));
	globalThis.window = {};
	uninstall = ipc.installPerformanceBrowserIpc();
});

after(() => {
	uninstall();
	delete globalThis.window;
});

test('the mirror lists every registered variant with value, default and options', () => {
	const view = ipc.queryPerformanceState().variants;
	assert.ok(VARIANT_REGISTRY.length > 0, 'families register through the settings catalogue');
	assert.deepEqual(Object.keys(view).sort(), VARIANT_REGISTRY.map((def) => def.id).sort());
	const pitch = view.variant_fx_pitch_window;
	const def = VARIANT_REGISTRY.find((entry) => entry.id === 'variant_fx_pitch_window');
	assert.equal(pitch.default, def.defaultValue);
	assert.deepEqual(
		pitch.options,
		def.variants.map((v) => v.value)
	);
	assert.equal(pitch.engine, 'webaudio');
	assert.equal(pitch.active, true);
});

test('set_variant flips a variant the settings row reads, and refuses unknown ids and values naming both', async () => {
	const def = VARIANT_REGISTRY.find((entry) => entry.id === 'variant_fx_pitch_window');
	const other = def.variants
		.map((v) => v.value)
		.find((value) => value !== prefs.readVariant(def.id));
	await window.musicDjToolsPerformance.dispatch({ type: 'set_variant', id: def.id, value: other });
	assert.equal(prefs.readVariant(def.id), other, 'the settings row reads the same store');
	assert.equal(ipc.queryPerformanceState().variants[def.id].value, other);
	const before = JSON.stringify(ipc.queryPerformanceState().variants);
	await assert.rejects(
		window.musicDjToolsPerformance.dispatch({
			type: 'set_variant',
			id: 'variant_fx_nope',
			value: 'a'
		}),
		/unknown variant variant_fx_nope \(value a\)/
	);
	await assert.rejects(
		window.musicDjToolsPerformance.dispatch({ type: 'set_variant', id: def.id, value: 'nope' }),
		new RegExp(`variant ${def.id} has no value nope`)
	);
	assert.equal(
		JSON.stringify(ipc.queryPerformanceState().variants),
		before,
		'a refusal changes nothing'
	);
	prefs.setVariant(def.id, def.defaultValue);
});

test('a sound variant set while the Rust engine plays is kept and reads active false; animation stays active', () => {
	const view = variants.variantsView(prefs.readVariant, true);
	assert.equal(view.variant_fx_pitch_window.active, false);
	assert.equal(view.variant_fx_pitch_window.engine, 'webaudio');
	assert.equal(view.variant_anim_oj_mood.active, true);
	assert.equal(view.variant_anim_oj_mood.engine, 'page');
	assert.equal(
		rust.WEB_AUDIO_ONLY.has('set_variant'),
		false,
		'accepted as a preference in Rust mode'
	);
});
