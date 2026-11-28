// requirement: STEM-16757
/**
 * The sample-helper stem client keeps queued jobs distinct from playable
 * bundle parts and preserves structured server refusals.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const BASE = 'https://daemon.example.test';
let api;

before(async () => {
	api = await loadTypeScriptModule('src/lib/rb/api-sample-helper.ts', { viteApiBase: BASE });
});

function recorder(status, body) {
	const calls = [];
	const fetchFn = async (url, init = {}) => {
		calls.push({ url, method: init.method ?? 'GET', body: init.body });
		return new Response(JSON.stringify(body), {
			status,
			headers: { 'Content-Type': 'application/json' }
		});
	};
	return { calls, fetchFn };
}

test('requestSampleStem sends materialized identity and distinguishes ready from queued', async () => {
	/** [if] a validated part is ready or a real job is queued [then] the client preserves the discriminated result, [else stop]. */
	const ready = recorder(200, {
		status: 'ready',
		stable_id: 'sample-1',
		part: 'vocals',
		preview_url: '/api/v1/tracks/sample-1/stems/vocals'
	});
	assert.deepEqual(await api.requestSampleStem('sample-1', 'vocals', false, ready.fetchFn), {
		status: 'ready',
		stable_id: 'sample-1',
		part: 'vocals',
		preview_url: '/api/v1/tracks/sample-1/stems/vocals'
	});
	assert.deepEqual(ready.calls, [
		{
			url: `${BASE}/api/v1/sample-helper/stems`,
			method: 'POST',
			body: JSON.stringify({ stable_id: 'sample-1', part: 'vocals', enqueue_if_missing: false })
		}
	]);

	const queued = recorder(202, {
		status: 'queued',
		stable_id: 'sample-1',
		part: 'drums',
		job_id: 'job-1'
	});
	const result = await api.requestSampleStem('sample-1', 'drums', true, queued.fetchFn);
	assert.equal(result.status, 'queued');
	assert.equal(result.job_id, 'job-1');
});

test('getSampleStemJob reads the exact engine job and refusal preserves its code', async () => {
	/** [if] the job is polled or the route refuses [then] the exact id and structured code reach the caller, [else stop]. */
	const job = recorder(200, {
		id: 'job/1',
		status: 'cancelling',
		progress: 0.5,
		message: 'stopping',
		error: null
	});
	assert.equal((await api.getSampleStemJob('job/1', job.fetchFn)).status, 'cancelling');
	assert.equal(job.calls[0].url, `${BASE}/api/v1/jobs/job%2F1`);

	const refusal = recorder(503, {
		detail: { code: 'STEMS_UNAVAILABLE', message: 'no worker' }
	});
	await assert.rejects(
		api.requestSampleStem('sample-1', 'vocals', true, refusal.fetchFn),
		(error) => {
			assert.equal(error.status, 503);
			assert.equal(error.code, 'STEMS_UNAVAILABLE');
			assert.match(error.message, /no worker/);
			return true;
		}
	);
});

test('samplePreviewSrc makes relative bundle URLs same-origin and leaves absolute URLs alone', () => {
	/** [if] a route returns a relative or absolute preview URL [then] playback uses the API origin without rewriting a complete URL, [else stop]. */
	assert.equal(
		api.samplePreviewSrc('/api/v1/tracks/sample-1/stems/vocals'),
		`${BASE}/api/v1/tracks/sample-1/stems/vocals`
	);
	assert.equal(
		api.samplePreviewSrc('https://cdn.example.test/stem.wav'),
		'https://cdn.example.test/stem.wav'
	);
});
