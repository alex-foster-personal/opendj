/**
 * requirement: CUES-15649
 *
 * Memory cue MEMORY and DELETE (issue #9762): [if] memory_cue_add or memory_cue_delete does not reach the memory-cue route under the read revision and refresh the deck's cues, MEMORY does not store the engaged loop or the playhead, or the deck has no MEMORY button [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'http://rb.test';
const read = (path) => readFileSync(new URL(`../../src/lib/${path}`, import.meta.url), 'utf8');
const transportSvelte = read('components/rb/deck/TransportCluster.svelte');
const deckSvelte = read('components/rb/Deck.svelte');
const originalFetch = globalThis.fetch;

let m;
let requests = [];

before(async () => {
	m = await loadTypeScriptModule('tests/unit/fixtures/memory-cue-store-entry.ts', {
		viteApiBase: API_BASE
	});
});

after(() => {
	globalThis.fetch = originalFetch;
});

function memoryRoutes() {
	requests = [];
	globalThis.fetch = async (url, init = {}) => {
		const method = init.method ?? 'GET';
		requests.push({
			method,
			url: String(url),
			ifMatch: init.headers?.['If-Match'] ?? null,
			body: init.body === undefined ? null : JSON.parse(init.body)
		});
		return new Response(JSON.stringify({ cues: [], revision: 'rev-1', active: null }), {
			status: 200,
			headers: { 'Content-Type': 'application/json' }
		});
	};
}

const deckAt = (overrides) => ({
	stable_id: 'track-1',
	position_ms: 12_345.4,
	loop: null,
	quantize_enabled: false,
	anlz: null,
	...overrides
});

test('MEMORY stores the engaged loop as a memory loop, else the playhead', () => {
	assert.deepEqual(m.memoryCueTarget(deckAt({})), { in_ms: 12_345, out_ms: null });
	assert.deepEqual(
		m.memoryCueTarget(
			deckAt({ loop: { in_ms: 1000, out_ms: 3000, engaged: true, beat_length: 4 } })
		),
		{ in_ms: 1000, out_ms: 3000 }
	);
	assert.deepEqual(
		m.memoryCueTarget(
			deckAt({ loop: { in_ms: 1000, out_ms: 3000, engaged: false, beat_length: 4 } })
		),
		{ in_ms: 12_345, out_ms: null }
	);
	assert.throws(() => m.memoryCueTarget(deckAt({ stable_id: null })), /not loaded/);
});

test('the parser accepts memory_cue_add and memory_cue_delete and refuses bad shapes', () => {
	for (const command of [
		{ type: 'memory_cue_add', deck: 1 },
		{ type: 'memory_cue_add', deck: 2, in_ms: 500 },
		{ type: 'memory_cue_add', deck: 3, in_ms: 500, out_ms: 900 },
		{ type: 'memory_cue_delete', deck: 4, in_ms: 500 }
	]) {
		assert.deepEqual(m.parsePerformanceCommandForTest(command), command);
	}
	for (const bad of [
		{ type: 'memory_cue_add', deck: 1, out_ms: 900 },
		{ type: 'memory_cue_add', deck: 1, in_ms: -1 },
		{ type: 'memory_cue_add', deck: 1, in_ms: 900, out_ms: 900 },
		{ type: 'memory_cue_add', deck: 1, extra: true },
		{ type: 'memory_cue_delete', deck: 1 },
		{ type: 'memory_cue_delete', deck: 1, in_ms: 1.5 }
	]) {
		assert.throws(() => m.parsePerformanceCommandForTest(bad), undefined, JSON.stringify(bad));
	}
	assert.deepEqual(
		m.performanceCommandQueueScopes({ type: 'memory_cue_add', deck: 2 }),
		m.performanceCommandQueueScopes({
			type: 'active_memory_loop',
			deck: 2,
			in_ms: 0,
			out_ms: 1,
			active: true
		})
	);
});

test('agent parity: the commands write the memory-cue route under the read revision and refresh', async () => {
	memoryRoutes();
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
		await dispatch({ type: 'memory_cue_add', deck: 1, in_ms: 4000, out_ms: 6000 });
		await dispatch({ type: 'memory_cue_delete', deck: 1, in_ms: 4000 });
		const writes = requests.filter((r) => r.method !== 'GET');
		assert.deepEqual(
			writes.map((r) => [r.method, new URL(r.url).pathname, r.ifMatch, r.body]),
			[
				['POST', '/api/v1/tracks/track-1/memory-cues', 'rev-1', { in_ms: 4000, out_ms: 6000 }],
				['DELETE', '/api/v1/tracks/track-1/memory-cues/4000', 'rev-1', null]
			]
		);
		assert.equal(refreshed, 2, 'each write re-reads the deck cues so the marker shows');
	} finally {
		uninstall();
		resetDriver();
		delete globalThis.window;
	}
});

test('the deck MEMORY button sends memory_cue_add for its deck', () => {
	assert.match(transportSvelte, /data-testid=\{`memory-cue-store-deck-\$\{deck\.deck_id\}`\}/);
	assert.match(transportSvelte, /onclick=\{async \(\) => await onMemoryCue\?\.\(\)\}/);
	assert.match(deckSvelte, /onMemoryCue=\{storeMemoryCue\}/);
	assert.match(
		deckSvelte,
		/runPerformanceCommandFromUi\(\{ type: 'memory_cue_add', deck: deckId \}\)/
	);
});
