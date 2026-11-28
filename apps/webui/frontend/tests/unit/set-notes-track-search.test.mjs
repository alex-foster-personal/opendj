/**
 * SETNOTE-15071: right-click track search retries once after an empty or failed first hit.
 */

import assert from 'node:assert/strict';
import { before, mock, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let trackSearch;

before(async () => {
	trackSearch = await loadTypeScriptModule('src/lib/set-notes/track-search.svelte.ts');
});

const HIT = { stable_id: 't1', artist: 'A', title: 'B' };

function stubSearch(...steps) {
	const queue = steps.map((step) => (typeof step === 'function' ? step : () => step));
	const calls = [];
	const fn = async (q, limit) => {
		calls.push({ q, limit });
		const step = queue.shift();
		if (step === undefined) return [];
		const raw = step(q, limit);
		return Array.isArray(raw) ? raw : (raw.hits ?? []);
	};
	fn.calls = calls;
	return fn;
}

async function flushMicrotasks() {
	await Promise.resolve();
	await Promise.resolve();
}

/** An async dependency with real pending requests, controlled by each test. */
function deferredSearch() {
	const calls = [];
	const searchFn = (q, limit) =>
		new Promise((resolve, reject) => {
			calls.push({ q, limit, resolve, reject });
		});
	return { calls, searchFn };
}

test('[if] empty query is sent [then] hits clear with no /api search call, [else stop]', () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	const searchFn = stubSearch({ hits: [HIT] });
	const search = trackSearch.createTrackSearch(5, searchFn);
	search.query('  ');
	mock.timers.tick(200);
	assert.deepEqual(search.state.hits, []);
	assert.equal(searchFn.calls.length, 0);
	mock.timers.reset();
});

test('[if] first search is empty and retry returns a hit [then] hits populate, [else stop]', async () => {
	const searchFn = stubSearch({ hits: [] }, { hits: [HIT] });
	const search = trackSearch.createTrackSearch(5, searchFn);
	search.query('webkit', true);
	await flushMicrotasks();
	assert.deepEqual(search.state.hits, [HIT]);
	assert.equal(searchFn.calls.length, 2);
	assert.deepEqual(
		searchFn.calls.map((c) => c.q),
		['webkit', 'webkit']
	);
});

test('[if] first search rejects and retry returns a hit [then] hits populate, [else stop]', async () => {
	const searchFn = stubSearch(
		() => {
			throw new Error('network');
		},
		{ hits: [HIT] }
	);
	const search = trackSearch.createTrackSearch(5, searchFn);
	search.query('webkit', true);
	await flushMicrotasks();
	assert.deepEqual(search.state.hits, [HIT]);
	assert.equal(search.state.error, null);
	assert.equal(searchFn.calls.length, 2);
});

test('[if] mount calls query once on empty first hit [then] only createTrackSearch retries, [else stop]', async () => {
	const searchFn = stubSearch({ hits: [] }, { hits: [HIT] });
	const search = trackSearch.createTrackSearch(5, searchFn);
	search.query('webkit', true);
	await flushMicrotasks();
	assert.equal(searchFn.calls.length, 2, 'one menu query, one internal retry');
	search.query('webkit', true);
	await flushMicrotasks();
	assert.equal(searchFn.calls.length, 4, 'each query is at most two search calls');
});

test('a changed query clears visible hits immediately and rejects reverse-order results', async () => {
	const { calls, searchFn } = deferredSearch();
	const search = trackSearch.createTrackSearch(5, searchFn);
	search.query('seed', true);
	calls[0].resolve([HIT]);
	await flushMicrotasks();
	assert.deepEqual(search.state.hits, [HIT]);
	search.query('obsolete', true);
	assert.deepEqual(search.state.hits, [], 'old hits clear before the request settles');
	assert.equal(search.state.searched, false);
	search.query('current', true);
	const currentHit = { ...HIT, stable_id: 't2', title: 'Synthetic Current Teapot' };
	calls[2].resolve([currentHit]);
	await flushMicrotasks();
	calls[1].resolve([HIT]);
	await flushMicrotasks();
	assert.deepEqual(search.state.hits, [currentHit]);
	assert.equal(search.state.error, null);
	assert.equal(search.state.searched, true);
	assert.deepEqual(
		calls.map(({ q, limit }) => ({ q, limit })),
		[
			{ q: 'seed', limit: 5 },
			{ q: 'obsolete', limit: 5 },
			{ q: 'current', limit: 5 }
		]
	);
});

for (const obsoleteResult of ['rejection', 'empty']) {
	test(`an obsolete ${obsoleteResult} cannot publish an error or start a retry`, async () => {
		const { calls, searchFn } = deferredSearch();
		const search = trackSearch.createTrackSearch(5, searchFn);
		search.query('obsolete', true);
		search.query('current', true);
		if (obsoleteResult === 'rejection') calls[0].reject(new Error('obsolete lookup failed'));
		else calls[0].resolve([]);
		await flushMicrotasks();
		assert.equal(calls.length, 2, 'obsolete work never retries');
		assert.deepEqual(search.state.hits, []);
		assert.equal(search.state.error, null);
		assert.equal(search.state.searched, false);
		calls[1].resolve([HIT]);
		await flushMicrotasks();
		assert.deepEqual(search.state.hits, [HIT], 'the current lookup can still finish');
		assert.equal(calls.length, 2);
	});
}

for (const emptyQuery of ['', '   ']) {
	test(`emptying a pending query to ${JSON.stringify(emptyQuery)} invalidates its result`, async () => {
		const { calls, searchFn } = deferredSearch();
		const search = trackSearch.createTrackSearch(5, searchFn);
		search.query('obsolete', true);
		search.query(emptyQuery, true);
		assert.deepEqual(search.state.hits, []);
		assert.equal(search.state.error, null);
		assert.equal(search.state.searched, false);
		calls[0].resolve([HIT]);
		await flushMicrotasks();
		assert.deepEqual(search.state.hits, []);
		assert.equal(search.state.searched, false);
		assert.equal(calls.length, 1, 'empty input issues no new lookup');
	});
}

for (const nextQuery of ['current', '   ']) {
	test(`changing the query to ${JSON.stringify(nextQuery)} immediately clears a prior error`, async () => {
		const { calls, searchFn } = deferredSearch();
		const search = trackSearch.createTrackSearch(5, searchFn);
		search.query('failed', true);
		calls[0].reject(new Error('first lookup failed'));
		await flushMicrotasks();
		assert.equal(calls.length, 2, 'a current failed lookup retries once');
		calls[1].reject(new Error('retry failed'));
		await flushMicrotasks();
		assert.equal(search.state.error, 'retry failed');
		assert.equal(search.state.searched, true);
		search.query(nextQuery, true);
		assert.equal(search.state.error, null);
		assert.equal(search.state.searched, false);
		assert.deepEqual(search.state.hits, []);
		if (nextQuery.trim()) {
			calls[2].resolve([HIT]);
			await flushMicrotasks();
			assert.deepEqual(search.state.hits, [HIT]);
			assert.equal(search.state.error, null);
			assert.equal(calls.length, 3);
		} else {
			assert.equal(calls.length, 2, 'empty input issues no lookup after clearing the error');
		}
	});
}
