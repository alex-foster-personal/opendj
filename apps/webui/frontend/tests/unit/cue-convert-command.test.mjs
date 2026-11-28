/**
 * requirement: CUES-16920
 *
 * Hot cue <-> memory cue convert (issue #9978): [if] hot_cue_to_memory or memory_cue_to_hot_cue is not accepted by the parser, does not reach its convert route under the right revision, or does not refresh the deck's cues [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'http://rb.test';
const originalFetch = globalThis.fetch;

let m;
let requests = [];

before(async () => {
	m = await loadTypeScriptModule('tests/unit/fixtures/cue-convert-entry.ts', {
		viteApiBase: API_BASE
	});
});

after(() => {
	globalThis.fetch = originalFetch;
});

const CONVERTED = {
	slot: 'A',
	cue: { kind: 'memory', slot: null, in_ms: 9000, out_ms: null, is_loop: false },
	revision: 'slot-rev-2',
	memory_revision: 'mem-rev-2',
	reversal: { reversal_id: 'scope.A.token' }
};

function convertRoutes() {
	requests = [];
	globalThis.fetch = async (url, init = {}) => {
		const method = init.method ?? 'GET';
		requests.push({
			method,
			url: String(url),
			ifMatch: init.headers?.['If-Match'] ?? null,
			body: init.body === undefined ? null : JSON.parse(init.body)
		});
		const payload =
			method === 'GET' ? { cues: [], revision: 'mem-rev-1', active: null } : CONVERTED;
		return new Response(JSON.stringify(payload), {
			status: 200,
			headers: { 'Content-Type': 'application/json' }
		});
	};
}

test('the parser accepts both convert commands and refuses bad shapes', () => {
	for (const command of [
		{ type: 'hot_cue_to_memory', deck: 1, slot: 'A', revision: 'r' },
		{ type: 'memory_cue_to_hot_cue', deck: 2, in_ms: 9000, slot: 'H' },
		{ type: 'memory_cue_to_hot_cue', deck: 3, in_ms: 0, slot: 'C', replace: true }
	]) {
		assert.deepEqual(m.parsePerformanceCommandForTest(command), command);
	}
	for (const bad of [
		{ type: 'hot_cue_to_memory', deck: 1, slot: 'A' },
		{ type: 'hot_cue_to_memory', deck: 1, slot: 'Z', revision: 'r' },
		{ type: 'hot_cue_to_memory', deck: 1, slot: 'A', revision: 'r', extra: 1 },
		{ type: 'memory_cue_to_hot_cue', deck: 1, in_ms: -1, slot: 'A' },
		{ type: 'memory_cue_to_hot_cue', deck: 1, in_ms: 1.5, slot: 'A' },
		{ type: 'memory_cue_to_hot_cue', deck: 1, in_ms: 9000, slot: 'I' },
		{ type: 'memory_cue_to_hot_cue', deck: 1, in_ms: 9000, slot: 'A', replace: 'yes' },
		{ type: 'memory_cue_to_hot_cue', deck: 1, in_ms: 9000, slot: 'A', extra: true }
	]) {
		assert.throws(() => m.parsePerformanceCommandForTest(bad), undefined, JSON.stringify(bad));
	}
	assert.deepEqual(
		m.performanceCommandQueueScopes({
			type: 'hot_cue_to_memory',
			deck: 2,
			slot: 'A',
			revision: 'r'
		}),
		m.performanceCommandQueueScopes({ type: 'memory_cue_delete', deck: 2, in_ms: 0 })
	);
});

test('agent parity: the commands post the convert routes under the right revision and refresh', async () => {
	convertRoutes();
	let refreshed = 0;
	globalThis.window = {};
	const resetDriver = m.installPerformanceHotCueDriverForTest({
		stableId: () => 'track-1',
		refresh: async () => {
			refreshed += 1;
		},
		hasRbMapping: () => false
	});
	const uninstall = m.installPerformanceBrowserIpc();
	try {
		const dispatch = (command) => window.musicDjToolsPerformance.dispatch(command);
		await dispatch({ type: 'hot_cue_to_memory', deck: 1, slot: 'A', revision: 'slot-rev-1' });
		await dispatch({ type: 'memory_cue_to_hot_cue', deck: 1, in_ms: 9000, slot: 'C' });
		await dispatch({
			type: 'memory_cue_to_hot_cue',
			deck: 1,
			in_ms: 9000,
			slot: 'B',
			replace: true
		});
		assert.deepEqual(
			requests.map((r) => [r.method, new URL(r.url).pathname, r.ifMatch, r.body]),
			[
				['POST', '/api/v1/tracks/track-1/hot-cues/A/to-memory', 'slot-rev-1', null],
				['GET', '/api/v1/tracks/track-1/memory-cues', null, null],
				[
					'POST',
					'/api/v1/tracks/track-1/memory-cues/9000/to-hot-cue',
					'mem-rev-1',
					{ slot: 'C', replace: false }
				],
				['GET', '/api/v1/tracks/track-1/memory-cues', null, null],
				[
					'POST',
					'/api/v1/tracks/track-1/memory-cues/9000/to-hot-cue',
					'mem-rev-1',
					{ slot: 'B', replace: true }
				]
			]
		);
		assert.equal(
			refreshed,
			3,
			'each convert re-reads the deck cues so the mirror updates without a reload'
		);
	} finally {
		uninstall();
		resetDriver();
		delete globalThis.window;
	}
});
