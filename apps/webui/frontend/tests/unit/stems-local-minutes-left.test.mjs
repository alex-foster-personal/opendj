/**
 * The local stems title says how many minutes are left, from the job row's
 * own `started_at` and `progress` (#15544).
 *
 * Regression lines:
 *  - if the estimate stops reading the real row then the title shows a time
 *    the engine never reported
 *  - if a row with no start time or no progress gets a time then the title
 *    invents one
 *  - if the Modal title picks up the local suffix then a paid run reads as
 *    on-device
 *  - if an unparseable start time, finished progress or NaN progress gets a
 *    time then the title shows a number from nothing
 *  - if a nearly finished job reads 0 min left then the floor of 1 minute is
 *    gone
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const NOW_MS = Date.parse('2026-11-16T10:10:00.000Z');
const TEN_MIN_AGO = '2026-11-16T10:00:00.000Z';

let mod;

function job(overrides = {}) {
	return {
		id: 'job-1',
		kind: 'stems.separate',
		payload: {},
		status: 'running',
		progress: 0.5,
		message: null,
		error: null,
		attempt: 1,
		created_at: TEN_MIN_AGO,
		started_at: TEN_MIN_AGO,
		finished_at: null,
		owner_pid: 4242,
		owner_boot_id: 'boot-1',
		worker_pid: null,
		worker_pgid: null,
		worker_argv: null,
		worker_started_at: null,
		external_ref: null,
		...overrides
	};
}

function localJob(overrides = {}) {
	return job({ payload: { tier: 'LOCAL', executor: 'local' }, ...overrides });
}

before(async () => {
	mod = await loadTypeScriptModule('tests/unit/fixtures/stems-jobs-entry.ts', {
		viteApiBase: 'https://stems.example.test'
	});
});

test('a local job half done after ten minutes has about ten minutes left', () => {
	const jobs = [localJob({ progress: 0.5 })];
	assert.equal(mod.localStemsMinutesLeft(jobs, NOW_MS), 10);
	const title = mod.stemsProgressTitle(mod.stemsProgress(jobs), jobs, NOW_MS);
	assert.ok(
		title.startsWith('Generating stems locally 50%, about 10 min left'),
		`title was: ${title}`
	);
});

test('a local job with no start time or no progress gets no time left', () => {
	for (const jobs of [[localJob({ started_at: null, progress: 0 })], [localJob({ progress: 0 })]]) {
		assert.equal(mod.localStemsMinutesLeft(jobs, NOW_MS), null);
		const title = mod.stemsProgressTitle(mod.stemsProgress(jobs), jobs, NOW_MS);
		assert.ok(title.startsWith('Generating stems locally 0%. '), `title was: ${title}`);
		assert.doesNotMatch(title, /min left/);
	}
	assert.equal(mod.localStemsMinutesLeft([localJob({ started_at: null })], NOW_MS), null);
});

test('only Modal jobs active leaves the Modal title unchanged', () => {
	const jobs = [job({ payload: { tier: 'M' }, progress: 0.5 })];
	assert.equal(mod.localStemsMinutesLeft(jobs, NOW_MS), null);
	const title = mod.stemsProgressTitle(mod.stemsProgress(jobs), jobs, NOW_MS);
	assert.equal(
		title,
		'Stems separation 50% across 1 job(s). 1 running, 0 queued. Separation runs on Modal GPUs and costs real money; see JOBS for per-job detail.'
	);
});

test('an unparseable start time, finished progress or NaN progress gets no time left', () => {
	for (const jobs of [
		[localJob({ started_at: 'not-a-date', progress: 0.5 })],
		[localJob({ progress: 1 })],
		[localJob({ progress: Number.NaN })]
	]) {
		assert.equal(mod.localStemsMinutesLeft(jobs, NOW_MS), null);
		const title = mod.stemsProgressTitle(mod.stemsProgress(jobs), jobs, NOW_MS);
		assert.doesNotMatch(title, /min left/, `title was: ${title}`);
	}
});

test('a nearly finished local job reads about 1 min left, never 0', () => {
	const jobs = [localJob({ started_at: new Date(NOW_MS - 5_000).toISOString(), progress: 0.99 })];
	assert.equal(mod.localStemsMinutesLeft(jobs, NOW_MS), 1);
	const title = mod.stemsProgressTitle(mod.stemsProgress(jobs), jobs, NOW_MS);
	assert.match(title, /about 1 min left/, `title was: ${title}`);
});
