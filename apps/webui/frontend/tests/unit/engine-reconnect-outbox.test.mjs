/**
 * ENGINE-RECONNECT-WEBUI: "backend restarting" state and the comment outbox.
 * the maintainer, Mon 23 Nov 2026: "Comments aren't working in odj - I think BE is down?"
 */

import assert from 'node:assert/strict';
import { after, afterEach, before, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'https://engine-reconnect.example.test';

let conn;
let store;
let originalFetch;
let originalStorage;

class MemoryStorage {
	#map = new Map();
	getItem(key) {
		return this.#map.has(key) ? this.#map.get(key) : null;
	}
	setItem(key, value) {
		this.#map.set(key, String(value));
	}
	removeItem(key) {
		this.#map.delete(key);
	}
}

function jsonResponse(body, status = 200) {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json' }
	});
}

const PIN = { text: 'kick too loud', x_pct: 10, y_pct: 20, page: '/performance' };
const SAVED = (id, text = 'kick too loud') => ({
	id,
	text,
	x_pct: 10,
	y_pct: 20,
	page: '/performance',
	created_at: '2026-11-23T18:00:00Z',
	build: { git_sha: 'sha' },
	replies: []
});

before(async () => {
	conn = await loadTypeScriptModule('src/lib/rb/engine-connection.svelte.ts', {
		viteApiBase: API_BASE
	});
	store = await loadTypeScriptModule('src/lib/rb/feedback-store.svelte.ts', {
		viteApiBase: API_BASE
	});
	originalFetch = globalThis.fetch;
	originalStorage = globalThis.localStorage;
});

beforeEach(() => {
	Object.defineProperty(globalThis, 'localStorage', {
		value: new MemoryStorage(),
		configurable: true,
		writable: true
	});
});

afterEach(() => {
	conn.resetEngineConnectionForTests();
	store.resetFeedbackOutboxForTests();
	store.feedbackState.pins = [];
	store.feedbackState.error = null;
});

after(() => {
	globalThis.fetch = originalFetch;
	Object.defineProperty(globalThis, 'localStorage', {
		value: originalStorage,
		configurable: true,
		writable: true
	});
});

// ----- engine connection ----------------------------------------------------------
test('if the health probe does not back off 1 s, 2 s, 4 s ... capped at 30 s then broken', () => {
	const delays = Array.from({ length: 8 }, (_, attempt) => conn.probeDelayMs(attempt));
	assert.deepEqual(delays, [1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]);
});

test('if a connection refusal or 503 is not a network failure, or a 400 is, then broken', () => {
	assert.equal(conn.isNetworkFailure(new TypeError('Failed to fetch')), true);
	assert.equal(conn.isNetworkFailure(new Error('x'), 503), true);
	assert.equal(conn.isNetworkFailure(new Error('x'), 400), false);
	assert.equal(conn.isNetworkFailure(new Error('x')), false);
});

test('if a shell "restarting" push does not show reconnecting, or "running" does not run onEngineBack, then broken', () => {
	let back = 0;
	conn.onEngineBack(() => back++);
	conn.applyShellEngineState({
		phase: 'restarting',
		attempt: 2,
		nextRetryAt: 123,
		reason: 'exit code 1',
		failedAttempts: 2
	});
	assert.equal(conn.engineConnection.status, 'reconnecting');
	assert.equal(conn.engineConnection.source, 'shell');
	assert.equal(conn.engineConnection.attempt, 3);
	assert.equal(conn.engineConnection.nextRetryAt, 123);
	conn.applyShellEngineState({
		phase: 'running',
		attempt: 0,
		nextRetryAt: null,
		reason: null,
		failedAttempts: 0
	});
	assert.equal(conn.engineConnection.status, 'ok');
	assert.equal(back, 1);
});

test('if connectShellEngineState ignores the bridge or crashes without one then broken', async () => {
	let listener;
	const scope = {
		opendjShell: {
			engine: {
				current: async () => ({
					phase: 'restarting',
					attempt: 0,
					nextRetryAt: 5,
					reason: 'r',
					failedAttempts: 0
				}),
				onState: (fn) => {
					listener = fn;
					return () => {};
				}
			}
		}
	};
	conn.connectShellEngineState(scope);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(conn.engineConnection.status, 'reconnecting');
	listener({ phase: 'running', attempt: 0, nextRetryAt: null, reason: null, failedAttempts: 0 });
	assert.equal(conn.engineConnection.status, 'ok');
	assert.equal(typeof conn.connectShellEngineState({}), 'function');
});

test('if noteEngineUnreachable does not probe health until it answers, then call onEngineBack, then broken', async () => {
	let calls = 0;
	globalThis.fetch = async (url) => {
		assert.equal(String(url), `${API_BASE}/api/v1/health`);
		calls++;
		if (calls === 1) throw new TypeError('Failed to fetch');
		return jsonResponse({ status: 'ok' });
	};
	let back = 0;
	conn.onEngineBack(() => back++);
	const realSetTimeout = globalThis.setTimeout;
	globalThis.setTimeout = (fn, _ms) => realSetTimeout(fn, 0); // no real waiting in the test
	try {
		conn.noteEngineUnreachable();
		assert.equal(conn.engineConnection.status, 'reconnecting');
		for (let i = 0; i < 20 && back === 0; i++)
			await new Promise((resolve) => realSetTimeout(resolve, 5));
	} finally {
		globalThis.setTimeout = realSetTimeout;
	}
	assert.equal(calls, 2);
	assert.equal(back, 1);
	assert.equal(conn.engineConnection.status, 'ok');
});

// ----- comment outbox -------------------------------------------------------------
test('if a comment saved while the backend refuses the connection is lost then broken', async () => {
	globalThis.fetch = async () => {
		throw new TypeError('Failed to fetch');
	};
	const result = await store.addPin(PIN);
	assert.equal(result, 'queued');
	assert.equal(store.feedbackState.queued, 1);
	assert.match(store.feedbackState.notice, /1 comment kept on this computer/);
	assert.equal(store.feedbackState.error, null);
	assert.equal(store.feedbackState.pins.length, 0, 'not drawn as a saved pin');
	const [entry] = store.readOutbox();
	assert.equal(entry.kind, 'create');
	const { perf_snapshot: perfSnapshot, ...rest } = entry.payload;
	assert.deepEqual(rest, PIN);
	assert.equal(typeof perfSnapshot?.surface, 'string', 'the queued create carries a perf snapshot');
});

test('if a 503 reply is not queued, or a 400 is, then broken', async () => {
	globalThis.fetch = async () => jsonResponse({ detail: 'engine restarting' }, 503);
	assert.equal(await store.addReply('p1', 'again'), 'queued');
	globalThis.fetch = async () => jsonResponse({ detail: 'text too long' }, 400);
	assert.equal(await store.addReply('p1', 'x'.repeat(5)), null);
	assert.equal(store.feedbackState.error, 'text too long');
	assert.equal(store.readOutbox().length, 1);
});

test('if the outbox does not send in order, remove each on success and draw the pins, then broken', async () => {
	globalThis.fetch = async () => {
		throw new TypeError('Failed to fetch');
	};
	await store.addPin({ ...PIN, text: 'first' });
	await store.addPin({ ...PIN, text: 'second' });
	const sent = [];
	globalThis.fetch = async (request, init) => {
		const url = typeof request === 'string' ? request : request.url;
		const path = new URL(url).pathname;
		if (path === '/api/v1/feedback/comments' && (init?.method ?? 'GET') === 'POST') {
			const body = JSON.parse(init.body);
			sent.push(body.text);
			return jsonResponse(SAVED(`id-${body.text}`, body.text));
		}
		return jsonResponse({}, 404);
	};
	await store.flushFeedbackOutbox();
	assert.deepEqual(sent, ['first', 'second']);
	assert.deepEqual(store.readOutbox(), []);
	assert.equal(store.feedbackState.queued, 0);
	assert.equal(store.feedbackState.notice, null);
	assert.deepEqual(
		store.feedbackState.pins.map((p) => p.id),
		['id-first', 'id-second']
	);
});

test('if a refused queued comment is kept forever or dropped silently then broken', async () => {
	globalThis.fetch = async () => {
		throw new TypeError('Failed to fetch');
	};
	await store.addPin({ ...PIN, text: 'bad' });
	globalThis.fetch = async () => jsonResponse({ detail: 'page is required' }, 422);
	await store.flushFeedbackOutbox();
	assert.deepEqual(store.readOutbox(), []);
	assert.match(
		store.feedbackState.error,
		/queued comment was refused and dropped: page is required/
	);
});

test('if a flush that still gets no answer drops the queue then broken', async () => {
	globalThis.fetch = async () => {
		throw new TypeError('Failed to fetch');
	};
	await store.addPin({ ...PIN, text: 'one' });
	await store.addPin({ ...PIN, text: 'two' });
	await store.flushFeedbackOutbox();
	assert.equal(store.readOutbox().length, 2);
	assert.equal(store.feedbackState.queued, 2);
});

test('if a pin with a screenshot is queued (the image cannot wait) then broken', async () => {
	globalThis.fetch = async () => {
		throw new TypeError('Failed to fetch');
	};
	const file = new File([new Uint8Array([1, 2, 3])], 'shot.png', { type: 'image/png' });
	const result = await store.addPinWithAttachment(PIN, file);
	assert.equal(result.kind, 'create-failed');
	assert.deepEqual(store.readOutbox(), []);
});

test('if storage is unusable and the comment still claims to be queued then broken', async () => {
	Object.defineProperty(globalThis, 'localStorage', {
		value: {
			getItem: () => null,
			setItem: () => {
				throw new Error('QuotaExceededError');
			},
			removeItem: () => {}
		},
		configurable: true,
		writable: true
	});
	globalThis.fetch = async () => {
		throw new TypeError('Failed to fetch');
	};
	assert.equal(await store.addPin(PIN), null);
	assert.match(store.feedbackState.error, /Failed to fetch/);
});
