import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

/** @type {typeof import('../../src/lib/rb/beat-fx-variant-gains.ts').dryGainFor} */
let dryGainFor;
/** @type {typeof import('../../src/lib/rb/beat-fx-variant-gains.ts').initialKnobForDepth} */
let initialKnobForDepth;
/** @type {typeof import('../../src/lib/rb/beat-fx-variant-gains.ts').wetReturnAfterOff} */
let wetReturnAfterOff;

before(async () => {
	({ dryGainFor, initialKnobForDepth, wetReturnAfterOff } = await loadTypeScriptModule(
		'src/lib/rb/beat-fx-variant-gains.ts'
	));
});

test('[if] the level changes [then] dry-held stays at unity and balance decreases', () => {
	for (const level of [0, 0.5, 1]) assert.equal(dryGainFor('dry_held', level), 1);
	assert.equal(dryGainFor('balance', 0), 1);
	assert.equal(dryGainFor('balance', 0.5), 0.5);
	assert.equal(dryGainFor('balance', 1), 0);

	let previous = Infinity;
	for (let step = 0; step <= 100; step++) {
		const level = step / 100;
		assert.equal(dryGainFor('dry_held', level), 1);
		const gain = dryGainFor('balance', level);
		assert.ok(Number.isFinite(gain) && gain >= 0 && gain <= 1);
		assert.ok(gain < previous);
		previous = gain;
	}
});

test('[if] depth is -9, -6 or -3 dB [then] increasing knobs recover each wet-to-dry target', () => {
	let previous = 0;
	for (const depthDb of [-9, -6, -3]) {
		const knob = initialKnobForDepth(depthDb);
		assert.ok(Number.isFinite(knob) && knob > previous && knob < 1);
		const measuredDb = 20 * Math.log10(knob / dryGainFor('balance', knob));
		assert.ok(Math.abs(measuredDb - depthDb) <= 1.5, `${depthDb}: measured ${measuredDb}`);
		previous = knob;
	}
});

test('[if] Stop follows OFF [then] wet return ramps linearly to zero over 12 ms', () => {
	for (const [time, gain] of [
		[0, 1],
		[3, 0.75],
		[6, 0.5],
		[9, 0.25],
		[12, 0]
	]) {
		assert.equal(wetReturnAfterOff('stop', time), gain);
	}
	assert.ok(Math.abs(wetReturnAfterOff('stop', 0.5) - 23 / 24) < 1e-12);
	assert.ok(wetReturnAfterOff('stop', 11.999) > 0);
	for (const time of [12, 13, Number.MAX_VALUE]) {
		assert.equal(wetReturnAfterOff('stop', time), 0);
	}
	for (const time of [-Number.MAX_VALUE, -1, -0.001]) {
		assert.equal(wetReturnAfterOff('stop', time), 1);
	}
	let previous = 1;
	for (let step = 0; step <= 130; step++) {
		const gain = wetReturnAfterOff('stop', step / 10);
		assert.ok(Number.isFinite(gain) && gain >= 0 && gain <= 1);
		assert.ok(gain <= previous);
		previous = gain;
	}
});

test('[if] Ring follows OFF [then] the wet return remains at unity', () => {
	for (const time of [-Number.MAX_VALUE, -1, 0, 0.5, 6, 11.999, 12, 13, Number.MAX_VALUE]) {
		assert.equal(wetReturnAfterOff('ring', time), 1);
	}
});

test('[if] levels are non-finite or out of range [then] both laws refuse them by name', () => {
	for (const law of ['balance', 'dry_held']) {
		for (const level of [NaN, Infinity, -Infinity, -0.001, 1.001]) {
			assert.throws(() => dryGainFor(law, level), { name: 'RangeError', message: /level/ });
		}
	}
});

test('[if] a depth is unsupported [then] it is refused by name', () => {
	for (const depthDb of [NaN, Infinity, -Infinity, -12, -4, 0, 3]) {
		assert.throws(() => initialKnobForDepth(depthDb), {
			name: 'RangeError',
			message: /depthDb/
		});
	}
});

test('[if] elapsed time is non-finite [then] both trails modes refuse it by name', () => {
	for (const trails of ['ring', 'stop']) {
		for (const time of [NaN, Infinity, -Infinity]) {
			assert.throws(() => wetReturnAfterOff(trails, time), {
				name: 'RangeError',
				message: /msSinceOff/
			});
		}
	}
});

test('[if] a runtime law or trails mode is unsupported [then] it is refused by name', () => {
	assert.throws(() => dryGainFor('unknown', 0.5), { name: 'TypeError', message: /law/ });
	assert.throws(() => wetReturnAfterOff('unknown', 6), { name: 'TypeError', message: /trails/ });
});
