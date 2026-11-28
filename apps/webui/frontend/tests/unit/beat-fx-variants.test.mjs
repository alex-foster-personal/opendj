// requirement: BEATFX-16995
// [if] the module is loaded [then] it exports exactly the three variant settings with the ids, values and defaults of issue #15774, each value carrying a label and a one-line summary, [else stop]
// [if] the module's import graph is read from source [then] it imports only $lib/settings/variant-setting, never beat-fx-unit or any kernel, [else stop]
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { readFrontendSource } from './engine-source.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const MODULE_PATH = 'src/lib/rb/beat-fx-variants.ts';

const EXPECTED = {
	BEAT_FX_LEVEL_LAW_VARIANT: {
		id: 'variant_beatfx_level_law',
		values: ['balance', 'dry_held'],
		defaultValue: 'balance'
	},
	BEAT_FX_DEFAULT_DEPTH_VARIANT: {
		id: 'variant_beatfx_default_depth',
		values: ['-9', '-6', '-3'],
		defaultValue: '-6'
	},
	BEAT_FX_TRAILS_VARIANT: {
		id: 'variant_beatfx_trails',
		values: ['ring', 'stop'],
		defaultValue: 'ring'
	}
};

let mod;

before(async () => {
	mod = await loadTypeScriptModule(MODULE_PATH);
});

describe('beat FX variant defs', () => {
	test('exports exactly the three variant settings', () => {
		assert.deepEqual(Object.keys(mod).sort(), Object.keys(EXPECTED).sort());
	});

	for (const [name, want] of Object.entries(EXPECTED)) {
		test(`${name} has its id, values, default and labelled values`, () => {
			const def = mod[name];
			assert.equal(def.id, want.id);
			assert.equal(def.group, 'advanced');
			assert.equal(def.devOnly, true);
			assert.equal(def.defaultValue, want.defaultValue);
			assert.deepEqual(
				def.variants.map((v) => v.value),
				want.values
			);
			for (const v of def.variants) {
				assert.ok(v.label.trim(), `${want.id}=${v.value} has no label`);
				assert.ok(v.summary.trim(), `${want.id}=${v.value} has no summary`);
				assert.ok(!v.summary.includes('\n'), `${want.id}=${v.value} summary is not one line`);
			}
		});
	}

	test('imports only $lib/settings/variant-setting', () => {
		const source = readFrontendSource(MODULE_PATH);
		const specifiers = [
			...source.matchAll(/\bfrom\s+['"]([^'"]+)['"]|\bimport\s*\(\s*['"]([^'"]+)['"]/g)
		].map((m) => m[1] ?? m[2]);
		assert.deepEqual(specifiers, ['$lib/settings/variant-setting']);
		assert.doesNotMatch(source, /['"][^'"]*(beat-fx-unit|kernel)[^'"]*['"]/);
	});
});
