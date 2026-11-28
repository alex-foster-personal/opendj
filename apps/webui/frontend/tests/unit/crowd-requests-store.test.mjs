/**
 * Crowd requests polling store (issue #15753). Fake timers and a fake
 * fetchJson drive createCrowdRequestsStore with no network or real clock.
 *
 * Regression lines:
 * - if open() does not schedule the next poll at 2000 ms then the panel
 *   shows stale requests while the DJ is looking at it
 * - if close() does not reschedule at 10000 ms then the badge polls at the
 *   open rate (or never) while the panel is shut
 * - if visibilityChanged() leaves a timer while hidden then a background tab
 *   keeps hitting the engine
 * - if markLoaded sends twice for a double click or drops the row before
 *   the POST resolves then a failed load silently loses the request
 * - if a rejected POST does not name the id in error then the DJ cannot tell
 *   which request failed
 */

import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/crowd-requests-store.ts');
});

function row(id) {
	return {
		id,
		created_at: '2026-11-24T16:00:00Z',
		kind: 'text',
		stable_id: null,
		text: `play ${id}`,
		requester_name: 'Guest',
		requester_key: `key-${id}`,
		votes: 0,
		status: 'new',
		status_at: '2026-11-24T16:00:00Z',
		title: '',
		artist: ''
	};
}

function deferred() {
	let resolve;
	let reject;
	const promise = new Promise((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

const flush = () => new Promise((resolve) => setImmediate(resolve));

function harness({ rows = [row('r1'), row('r2')] } = {}) {
	const timers = [];
	const calls = [];
	const state = { hidden: false, listBody: { requests: rows }, listError: null, post: {} };
	const deps = {
		fetchJson: (path, init) => {
			const method = init?.method ?? 'GET';
			calls.push({ path, method });
			if (method === 'GET') {
				return state.listError ? Promise.reject(state.listError) : Promise.resolve(state.listBody);
			}
			const responder = state.post[path];
			if (!responder) return Promise.reject(new Error(`unexpected ${method} ${path}`));
			return responder();
		},
		setTimer: (fn, ms) => {
			const entry = { fn, ms, cleared: false };
			timers.push(entry);
			return entry;
		},
		clearTimer: (entry) => {
			entry.cleared = true;
		},
		isHidden: () => state.hidden
	};
	const store = mod.createCrowdRequestsStore(deps);
	const pending = () => timers.filter((t) => !t.cleared && !t.fired);
	const gets = () => calls.filter((c) => c.method === 'GET');
	const posts = () => calls.filter((c) => c.method === 'POST');
	async function fire() {
		const [only] = pending();
		assert.equal(pending().length, 1, 'exactly one pending timer');
		only.fired = true;
		only.fn();
		await flush();
	}
	return { store, state, pending, gets, posts, fire };
}

test('open with two new requests: snapshot has both, badge 2, next poll at 2000, close moves it to 10000', async () => {
	const h = harness();
	h.store.open();
	await flush();
	const snap = h.store.snapshot();
	assert.deepEqual(
		snap.requests.map((r) => r.id),
		['r1', 'r2']
	);
	assert.equal(snap.badge, 2);
	assert.equal(snap.error, null);
	assert.deepEqual(h.gets(), [{ path: '/api/v1/requests?status=new', method: 'GET' }]);
	assert.deepEqual(
		h.pending().map((t) => t.ms),
		[2000]
	);

	h.store.close();
	assert.deepEqual(
		h.pending().map((t) => t.ms),
		[10000]
	);

	await h.fire();
	assert.equal(h.gets().length, 2);
	assert.deepEqual(
		h.pending().map((t) => t.ms),
		[10000]
	);
});

test('hidden page schedules nothing until visible again', async () => {
	const h = harness();
	h.store.open();
	await flush();
	h.state.hidden = true;
	h.store.visibilityChanged();
	assert.equal(h.pending().length, 0);
	h.store.close();
	h.store.open();
	await flush();
	assert.equal(h.pending().length, 0);
	assert.equal(h.gets().length, 1);

	h.state.hidden = false;
	h.store.visibilityChanged();
	await flush();
	assert.equal(h.gets().length, 2);
	assert.deepEqual(
		h.pending().map((t) => t.ms),
		[2000]
	);
});

test('markLoaded posts exactly once and drops the row only after it resolves', async () => {
	const h = harness();
	h.store.open();
	await flush();
	const post = deferred();
	h.state.post['/api/v1/requests/r1:loaded'] = () => post.promise;

	const first = h.store.markLoaded('r1');
	const second = h.store.markLoaded('r1');
	await flush();
	assert.deepEqual(h.posts(), [{ path: '/api/v1/requests/r1:loaded', method: 'POST' }]);
	assert.deepEqual(
		h.store.snapshot().requests.map((r) => r.id),
		['r1', 'r2']
	);

	post.resolve({ ...row('r1'), status: 'loaded' });
	await Promise.all([first, second]);
	const snap = h.store.snapshot();
	assert.deepEqual(
		snap.requests.map((r) => r.id),
		['r2']
	);
	assert.equal(snap.badge, 1);
	assert.equal(snap.error, null);
	assert.equal(h.posts().length, 1);
});

test('markLoaded rejection keeps the row and names it in error', async () => {
	const h = harness();
	h.store.open();
	await flush();
	h.state.post['/api/v1/requests/r1:loaded'] = () => Promise.reject(new Error('request_not_found'));

	await h.store.markLoaded('r1');
	const snap = h.store.snapshot();
	assert.deepEqual(
		snap.requests.map((r) => r.id),
		['r1', 'r2']
	);
	assert.match(snap.error, /r1/);
	assert.match(snap.error, /loaded/);
});

test('dismiss posts once to :dismiss and removes the row on resolve', async () => {
	const h = harness();
	h.store.open();
	await flush();
	h.state.post['/api/v1/requests/r2:dismiss'] = () => Promise.resolve(row('r2'));

	await h.store.dismiss('r2');
	assert.deepEqual(h.posts(), [{ path: '/api/v1/requests/r2:dismiss', method: 'POST' }]);
	assert.deepEqual(
		h.store.snapshot().requests.map((r) => r.id),
		['r1']
	);
});

test('poll failure and malformed body keep prior rows and set error', async () => {
	const h = harness();
	h.store.open();
	await flush();

	h.state.listError = new Error('engine down');
	await h.fire();
	let snap = h.store.snapshot();
	assert.equal(snap.badge, 2);
	assert.match(snap.error, /engine down/);
	assert.equal(h.pending().length, 1, 'poll keeps running after a failure');

	h.state.listError = null;
	h.state.listBody = { rows: [] };
	await h.fire();
	snap = h.store.snapshot();
	assert.equal(snap.badge, 2);
	assert.match(snap.error, /no requests array/);
});

test('open twice and subscribe never leave more than one pending timer', async () => {
	const h = harness();
	const seen = [];
	const unsubscribe = h.store.subscribe((s) => seen.push(s.badge));
	h.store.open();
	h.store.open();
	await flush();
	h.store.open();
	await flush();
	assert.equal(h.pending().length, 1);
	assert.deepEqual(seen, [2, 2]);
	unsubscribe();
	h.store.stop();
	assert.equal(h.pending().length, 0);
});
