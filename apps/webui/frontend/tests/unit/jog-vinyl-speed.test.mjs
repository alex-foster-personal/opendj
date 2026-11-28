import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const { JOG_BRAKE_STOP_VARIANT, JOG_SPIN_UP_VARIANT, rampSeconds } = await loadTypeScriptModule(
	'src/lib/rb/jog-vinyl-speed.ts'
);

const durations = new Map([
	['off', null],
	['short', 0.25],
	['vinyl', 0.7],
	['long', 1.5]
]);

for (const [def, id, values] of [
	[JOG_BRAKE_STOP_VARIANT, 'variant_jog_brake_stop', ['off', 'short', 'vinyl', 'long']],
	[JOG_SPIN_UP_VARIANT, 'variant_jog_spin_up', ['off', 'short', 'vinyl']]
]) {
	test(`${id} defines developer-only variants with an off default`, () => {
		assert.equal(def.id, id);
		assert.equal(def.defaultValue, 'off');
		assert.equal(def.devOnly, true);
		assert.equal(def.control.kind, 'enum');
		assert.deepEqual(
			def.variants.map((variant) => variant.value),
			values
		);
		assert.deepEqual(
			def.control.options,
			def.variants.map(({ value, label }) => ({ value, label }))
		);
	});

	test(`${id} labels and summarizes every value and maps it to seconds`, () => {
		for (const { value, label, summary } of def.variants) {
			assert.ok(label.trim(), `${value} has a label`);
			assert.ok(summary.trim(), `${value} has a summary`);
			assert.doesNotMatch(summary, /[\r\n]/);
			assert.ok(durations.has(value), `${value} has an expected duration`);
			const seconds = durations.get(value);
			assert.equal(rampSeconds(value), seconds);
			if (seconds === null) assert.match(summary, /instant/i);
			else assert.ok(summary.includes(`${seconds} seconds`), `${value} names its duration`);
		}
	});
}

test('rampSeconds returns the exact duration for every supported value', () => {
	for (const [value, seconds] of durations) assert.equal(rampSeconds(value), seconds);
});

for (const value of ['unknown-speed', 'toString', '__proto__', '']) {
	test(`rampSeconds rejects ${JSON.stringify(value)} with a named RangeError`, () => {
		assert.throws(
			() => rampSeconds(value),
			(error) => {
				assert.ok(error instanceof RangeError);
				assert.ok(error.message.includes(JSON.stringify(value)));
				return true;
			}
		);
	});
}
