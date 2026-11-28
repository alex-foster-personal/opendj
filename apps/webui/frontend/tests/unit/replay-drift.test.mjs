/**
 * SETREC hosted replay A/V drift checker (issue #12616, private-path-redacted sections 9 and 11).
 *
 * [if] dispatch timestamps remain within 20 ms of audio targets [then ⛔] the report passes its p95 threshold.
 * [if] one dispatch is more than 100 ms late [then ⛔] the report fails with that sample index.
 * [if] later drift windows grow relative to earlier windows [then ⛔] the report flags drift growth.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let drift;

before(async () => {
	drift = await loadTypeScriptModule('src/lib/sets/replay-drift.ts');
});

function run(latenessAt, seconds = 240) {
	return Array.from({ length: seconds }, (_, i) => ({
		targetMs: i * 1000,
		dispatchMs: i * 1000 + latenessAt(i)
	}));
}

test('dispatch within 20 ms of audio targets passes p95', () => {
	const report = drift.scoreReplayDrift(run((i) => ((i * 7) % 31) - 15));
	assert.ok(report.p95Ms < 20, `p95 ${report.p95Ms}`);
	assert.equal(report.lateIndex, null);
	assert.equal(report.driftGrowth, false);
	assert.equal(report.passed, true);
});

test('one dispatch over 100 ms late fails with its sample index', () => {
	const report = drift.scoreReplayDrift(run((i) => (i === 137 ? 101 : 2)));
	assert.equal(report.lateIndex, 137);
	assert.equal(report.passed, false);
});

test('growing drift across windows is flagged with every sample under 100 ms', () => {
	const report = drift.scoreReplayDrift(run((i) => i / 4));
	assert.equal(report.lateIndex, null);
	assert.ok(report.p95Ms < 100);
	assert.equal(report.driftGrowth, true);
	assert.equal(report.passed, false);
});
