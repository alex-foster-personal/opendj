// ENGINE-SUPERVISE-BACKOFF: the restart pacing policy, pure.
import * as assert from 'node:assert/strict';
import { test } from 'node:test';

import { RESTART_BACKOFF, RestartBackoff, restartDelayMs } from '../src/restart-backoff';

test('if restart delays stop doubling from 1 s or pass the 60 s cap then broken', () => {
	const delays = Array.from({ length: 10 }, (_, attempt) => restartDelayMs(attempt));
	assert.deepEqual(delays, [1_000, 2_000, 4_000, 8_000, 16_000, 32_000, 60_000, 60_000, 60_000, 60_000]);
});

test('if a negative or fractional attempt is accepted silently then broken', () => {
	assert.throws(() => restartDelayMs(-1), /non-negative integer/);
	assert.throws(() => restartDelayMs(1.5), /non-negative integer/);
});

test('if a death does not schedule the first attempt 1 s out then broken', () => {
	const backoff = new RestartBackoff();
	backoff.scheduleAfterDeath(10_000);
	assert.equal(backoff.nextAttemptAt, 11_000);
	assert.equal(backoff.due(10_999), false);
	assert.equal(backoff.due(11_000), true);
});

test('if failed attempts do not back off 2 s, 4 s, 8 s then broken', () => {
	const backoff = new RestartBackoff();
	let now = 0;
	backoff.scheduleAfterDeath(now);
	const gaps: number[] = [];
	for (let i = 0; i < 4; i += 1) {
		now = backoff.nextAttemptAt ?? now;
		backoff.recordAttempt();
		backoff.recordFailure(now);
		gaps.push((backoff.nextAttemptAt ?? 0) - now);
	}
	assert.deepEqual(gaps, [2_000, 4_000, 8_000, 16_000]);
	assert.equal(backoff.failures, 4);
});

test('if a crash loop (restart succeeds, dies at once) does not keep backing off then broken', () => {
	const backoff = new RestartBackoff();
	let now = 0;
	const waits: number[] = [];
	for (let i = 0; i < 4; i += 1) {
		backoff.scheduleAfterDeath(now);
		waits.push((backoff.nextAttemptAt ?? 0) - now);
		now = backoff.nextAttemptAt ?? now;
		backoff.recordAttempt();
		backoff.recordSuccess(now);
		now += 5_000; // healthy for 5 s, then dies again
		backoff.noteHealthy(now);
	}
	assert.deepEqual(waits, [1_000, 2_000, 4_000, 8_000]);
});

test('if the count does not reset after 60 s of stable running then broken', () => {
	const backoff = new RestartBackoff();
	backoff.scheduleAfterDeath(0);
	backoff.recordAttempt();
	backoff.recordSuccess(1_000);
	backoff.noteHealthy(60_999);
	assert.equal(backoff.attempts, 1, 'not stable yet');
	backoff.noteHealthy(61_000);
	assert.equal(backoff.attempts, 0);
	backoff.scheduleAfterDeath(100_000);
	assert.equal(backoff.nextAttemptAt, 101_000, 'back to the 1 s first delay');
});

test('if the user is told before eight failures, or more than once per streak, then broken', () => {
	const backoff = new RestartBackoff();
	backoff.scheduleAfterDeath(0);
	const told: boolean[] = [];
	for (let i = 0; i < 10; i += 1) {
		backoff.recordAttempt();
		backoff.recordFailure(0);
		told.push(backoff.shouldTellUser());
	}
	assert.deepEqual(told, [false, false, false, false, false, false, false, true, false, false]);
	assert.equal(RESTART_BACKOFF.dialogAfterFailures, 8);
	backoff.recordSuccess(0);
	for (let i = 0; i < 8; i += 1) backoff.recordFailure(0);
	assert.equal(backoff.shouldTellUser(), true, 'a new streak is told again');
});

test('if expedite does not make the next attempt due now then broken', () => {
	const backoff = new RestartBackoff();
	backoff.scheduleAfterDeath(0);
	backoff.recordAttempt();
	backoff.recordFailure(0);
	assert.equal(backoff.due(500), false);
	backoff.expedite(500);
	assert.equal(backoff.due(500), true);
});
