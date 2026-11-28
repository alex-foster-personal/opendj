// requirement: VARIANT-16996
// [if] the module is loaded [then] it exports variant_echo_out_tail (clean/reference/long, default reference), variant_brake_curve (0.5/1/2, default 1) and variant_backspin_peak (-2/-4, default -2), each value with a one-line summary, [else stop]
// [if] resolveMoveDefault gets 1.5 or undefined with variant 2, or 0 with variant 2 [then] it returns 1.5, 2 and 0, [else stop]
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/transition-fx-variants.ts');
});

describe('transition move variant defs', () => {
	const expected = [
		['ECHO_OUT_TAIL_VARIANT', 'variant_echo_out_tail', ['clean', 'reference', 'long'], 'reference'],
		['BRAKE_CURVE_VARIANT', 'variant_brake_curve', ['0.5', '1', '2'], '1'],
		['BACKSPIN_PEAK_VARIANT', 'variant_backspin_peak', ['-2', '-4'], '-2']
	];

	for (const [name, id, values, defaultValue] of expected) {
		test(`${name} has id ${id}, values ${values.join('/')} and default ${defaultValue}`, () => {
			const def = mod[name];
			assert.equal(def.id, id);
			assert.equal(def.defaultValue, defaultValue);
			assert.deepEqual(
				def.variants.map((v) => v.value),
				values
			);
			for (const v of def.variants) {
				assert.equal(typeof v.summary, 'string');
				assert.ok(v.summary.length > 0, `${id}/${v.value} has an empty summary`);
				assert.ok(!v.summary.includes('\n'), `${id}/${v.value} summary is not one line`);
			}
		});
	}

	test('echo out tail labels carry the dB targets', () => {
		assert.deepEqual(
			mod.ECHO_OUT_TAIL_VARIANT.variants.map((v) => v.label),
			['-20 dB', '-12 dB', '-6 dB']
		);
	});
});

describe('resolveMoveDefault', () => {
	test('an explicit argument wins, undefined falls through to the variant', () => {
		assert.equal(mod.resolveMoveDefault(1.5, 2), 1.5);
		assert.equal(mod.resolveMoveDefault(undefined, 2), 2);
	});

	test('a falsy explicit argument still wins', () => {
		assert.equal(mod.resolveMoveDefault(0, 2), 0);
		assert.equal(mod.resolveMoveDefault('', 'x'), '');
	});
});
