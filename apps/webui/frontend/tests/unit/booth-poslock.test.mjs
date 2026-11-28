// requirement: B2BBOOTH-26
// [if] the local cue render is within 2 ms of the audio laptop [then] nothing is corrected (2.0 none, 2.01 trims)
// [if] it is 2 to 40 ms off [then] a rate trim of at most 0.5% pulls it back (40.0 trims, 40.01 seeks)
// [if] it is more than 40 ms off [then] one positioned seek to the audio laptop's position
// [if] a jog is active (last jog under 150 ms ago) [then] the lock holds; at 150 ms after the last jog one seek re-locks (149 holds)
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let p;
before(async () => {
	p = await loadTypeScriptModule('src/lib/rb/link/booth/booth-poslock.ts');
});

const decide = (errorMs, msSinceJog = null) => p.decidePositionLock({ errorMs, msSinceJog });

describe('B2BBOOTH-26 position lock bands', () => {
	test('constants are the contract values', () => {
		assert.equal(p.POSLOCK_DEADBAND_MS, 2);
		assert.equal(p.POSLOCK_SEEK_MS, 40);
		assert.equal(p.POSLOCK_MAX_TRIM, 0.005);
		assert.equal(p.POSLOCK_SCRATCH_QUIET_MS, 150);
	});

	test('deadband: |error| <= 2 ms is left alone, in both directions', () => {
		for (const e of [0, 1, 2, -2, -1.999]) assert.deepEqual(decide(e), { kind: 'none' }, String(e));
	});

	test('just past the deadband trims (2.01 and -2.01)', () => {
		assert.equal(decide(2.01).kind, 'trim');
		assert.equal(decide(-2.01).kind, 'trim');
	});

	test('a local render AHEAD slows down, BEHIND speeds up', () => {
		const ahead = decide(3);
		const behind = decide(-3);
		assert.ok(ahead.offset < 1, `ahead ${ahead.offset}`);
		assert.ok(behind.offset > 1, `behind ${behind.offset}`);
	});

	test('the trim never exceeds 0.5% (and is proportional below the cap)', () => {
		assert.equal(decide(40).offset, 0.995);
		assert.equal(decide(-40).offset, 1.005);
		assert.equal(decide(30).offset, 0.995);
		const small = decide(2.5);
		assert.ok(small.offset > 0.995 && small.offset < 1, `small ${small.offset}`);
		assert.ok(Math.abs(small.offset - (1 - 2.5 / p.POSLOCK_TRIM_HORIZON_MS)) < 1e-12);
	});

	test('40 ms still trims; 40.01 seeks (both signs)', () => {
		assert.equal(decide(40).kind, 'trim');
		assert.equal(decide(-40).kind, 'trim');
		assert.deepEqual(decide(40.01), { kind: 'seek', reason: 'error' });
		assert.deepEqual(decide(-40.01), { kind: 'seek', reason: 'error' });
	});

	test('during a jog the lock holds whatever the error', () => {
		assert.deepEqual(decide(500, 0), { kind: 'hold', reason: 'jog' });
		assert.deepEqual(decide(1, 149), { kind: 'hold', reason: 'jog' });
	});

	test('150 ms after the last jog: one seek re-locks, even inside the deadband', () => {
		assert.deepEqual(decide(1, 150), { kind: 'seek', reason: 'scratch_end' });
		assert.deepEqual(decide(30, 400), { kind: 'seek', reason: 'scratch_end' });
	});

	test('non-finite inputs throw loudly', () => {
		assert.throws(() => decide(Number.NaN), /error/);
		assert.throws(() => decide(1, -1), /jog/);
	});
});

describe('B2BBOOTH-26 lock error measurement', () => {
	test('error = local minus remote at the same Link instant, in ms', () => {
		assert.equal(p.positionLockErrorMs(10_005, 10_000), 5);
		assert.equal(p.positionLockErrorMs(9_990, 10_000), -10);
	});
});
