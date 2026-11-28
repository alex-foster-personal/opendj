// requirement: BEATFX-16430
// [if] shimmerRt60 over 1, 10, 25, 50, 75, 90, 100 is not strictly increasing, leaves 0.3..10 s, or step 50 is not the FDN default [then] broken
// [if] sparkleFeedbackGain(0), (1), (2) is not 0, the clamp, the clamp, or the clamp exceeds 0.95 [then] broken
// [if] variant_fx_shimmer_interval is missing, or its values are not 12 and 7 with default 12 [then] broken
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let params;
let variants;
let reverb;

before(async () => {
	params = await loadTypeScriptModule('src/lib/rb/shimmer-fx-params.ts');
	variants = await loadTypeScriptModule('src/lib/rb/shimmer-fx-variants.ts');
	reverb = await loadTypeScriptModule('src/lib/rb/reverb-fdn.ts');
});

describe('SHIMMER amount law', () => {
	test('shimmerRt60 is strictly increasing inside the FDN rt60 range with step 50 at the default', () => {
		const { min, max, default: pivot } = reverb.REVERB_FDN_PARAMS.rt60;
		assert.deepEqual([...params.SHIMMER_AMOUNT_STEPS], [1, 10, 25, 50, 75, 90, 100]);
		const rt60s = params.SHIMMER_AMOUNT_STEPS.map((step) => params.shimmerRt60(step));
		for (let i = 1; i < rt60s.length; i++)
			assert.ok(rt60s[i] > rt60s[i - 1], `rt60 not increasing at ${i}: ${rt60s}`);
		for (const rt60 of rt60s)
			assert.ok(rt60 >= min && rt60 <= max, `rt60 ${rt60} outside ${min}..${max}`);
		assert.strictEqual(params.shimmerRt60(50), pivot);
		assert.strictEqual(params.shimmerRt60(1), min);
		assert.ok(Math.abs(params.shimmerRt60(100) - max) < 1e-9);
	});

	test('snapShimmerAmount snaps to the nearest step and fails fast on bad input', () => {
		assert.strictEqual(params.snapShimmerAmount(33), 25);
		for (const step of params.SHIMMER_AMOUNT_STEPS)
			assert.strictEqual(params.snapShimmerAmount(step), step);
		assert.strictEqual(params.snapShimmerAmount(0), 1);
		assert.strictEqual(params.snapShimmerAmount(1000), 100);
		assert.strictEqual(params.snapShimmerAmount(37.5), 25);
		assert.throws(() => params.snapShimmerAmount(Number.NaN), RangeError);
		assert.throws(() => params.shimmerRt60(33), RangeError);
	});
});

describe('SHIMMER sparkle clamp', () => {
	test('sparkleFeedbackGain maps 0, 1, 2 to 0, the clamp, the clamp', () => {
		assert.ok(params.SHIMMER_LOOP_GAIN_MAX <= 0.95);
		assert.strictEqual(params.sparkleFeedbackGain(0), 0);
		assert.strictEqual(params.sparkleFeedbackGain(1), params.SHIMMER_LOOP_GAIN_MAX);
		assert.strictEqual(params.sparkleFeedbackGain(2), params.SHIMMER_LOOP_GAIN_MAX);
		assert.strictEqual(params.sparkleFeedbackGain(-1), 0);
		assert.throws(() => params.sparkleFeedbackGain(Number.NaN), RangeError);
	});
});

describe('SHIMMER interval variant', () => {
	test('variant_fx_shimmer_interval offers 12 and 7 with default 12', () => {
		const def = variants.SHIMMER_FX_INTERVAL_VARIANT;
		assert.strictEqual(def.id, 'variant_fx_shimmer_interval');
		assert.deepEqual(
			def.variants.map((v) => v.value),
			['12', '7']
		);
		assert.strictEqual(def.defaultValue, '12');
	});
});
