// requirement: LINK-115
// [if] the session runs at 106 BPM [then] an armed play's bound is two bars plus 1 s (5.53 s) and its grid wait one bar (2.26 s)
// [if] the session tempo is not a positive number [then] the bound refuses loudly, never a default
// [if] a scheduled start's confirm instant would fall past the bound [then] it is capped at the bound
// [if] the Link clock read is older than the stale limit or never came [then] the arm is refused with the age
// [if] a deck reads playing but its playhead never moved [then] it has not started [else a stalled clock reads as playing]
// [if] a finished track restarts from 0 [then] the backwards move counts as started
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let policy;

before(async () => {
	policy = await loadTypeScriptModule('src/lib/rb/link/link-arm-policy.ts');
});

describe('LINK-115 arm bound', () => {
	test('two bars plus 1 s, grid wait one bar, at 106 BPM', () => {
		assert.ok(Math.abs(policy.armBoundMs(106, 4) - ((2 * 240_000) / 106 + 1000)) < 1e-9);
		assert.ok(
			Math.abs(policy.armBoundMs(106, 4) - 5528.3) < 0.1,
			String(policy.armBoundMs(106, 4))
		);
		assert.ok(Math.abs(policy.armGridWaitMs(106, 4) - 2264.15) < 0.01);
	});

	test('a tempo or quantum that is not positive is refused, never defaulted', () => {
		assert.throws(() => policy.armBoundMs(0, 4), /session tempo must be > 0/);
		assert.throws(() => policy.armBoundMs(Number.NaN, 4), /session tempo must be > 0/);
		assert.throws(() => policy.armGridWaitMs(120, 0), /quantum must be > 0/);
	});

	test('the confirm instant is the planned start plus slack, capped at the bound', () => {
		assert.equal(policy.armConfirmAtMs(1000, 9000), 1000 + policy.ARM_CONFIRM_SLACK_MS);
		assert.equal(policy.armConfirmAtMs(8800, 9000), 9000);
	});

	test('a stale or missing Link clock read refuses with its age', () => {
		assert.equal(policy.armClockRefusal(1000, 2500, 2000), null);
		assert.match(policy.armClockRefusal(1000, 3500, 2000), /has not answered for 2\.5 s/);
		assert.match(policy.armClockRefusal(null, 3500, 2000), /has not given a session timeline/);
	});

	test('started means playing AND moved, either direction', () => {
		assert.equal(
			policy.armDeckStarted({ playing: true, armedCursorSec: 10, positionNowSec: 10 }),
			false,
			'stalled: playing but never moved'
		);
		assert.equal(
			policy.armDeckStarted({ playing: false, armedCursorSec: 10, positionNowSec: 11 }),
			false,
			'moved but not playing'
		);
		assert.equal(
			policy.armDeckStarted({ playing: true, armedCursorSec: 10, positionNowSec: 10.5 }),
			true
		);
		assert.equal(
			policy.armDeckStarted({ playing: true, armedCursorSec: 300, positionNowSec: 0.3 }),
			true,
			'a finished track restarts from 0'
		);
	});

	test('the played-now words name the deck and the reason', () => {
		assert.equal(
			policy.armPlayedNowText(1, 'no beat grid yet, played unsynced'),
			'Deck 1 played off the Link bar: no beat grid yet, played unsynced.'
		);
	});
});
