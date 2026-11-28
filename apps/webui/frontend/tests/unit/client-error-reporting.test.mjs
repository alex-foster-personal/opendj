/**
 * Durable client-error queue after conversion onto the generated OpenAPI client.
 * 2xx drains; non-2xx leaves the head item queued for the next report.
 */
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { after, afterEach, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'https://client-errors.example.test';
const QUEUE_KEY = 'music-dj-tools:client-errors:v1';

let reporting;
let originalFetch;
let store;
let listeners;
let addEventListenerImpl;

function defineGlobal(name, value) {
	Object.defineProperty(globalThis, name, {
		value,
		configurable: true,
		writable: true,
		enumerable: true
	});
}

function makeLocalStorage() {
	const map = new Map();
	return {
		getItem: (key) => (map.has(key) ? map.get(key) : null),
		setItem: (key, value) => {
			map.set(key, String(value));
		},
		removeItem: (key) => {
			map.delete(key);
		},
		_map: map
	};
}

function installBrowserGlobals() {
	store = makeLocalStorage();
	listeners = new Map();
	addEventListenerImpl = (type, handler, options) => {
		const capture = options === true || options?.capture === true;
		const key = `${type}:${capture ? 'capture' : 'bubble'}`;
		const bucket = listeners.get(key) ?? [];
		bucket.push(handler);
		listeners.set(key, bucket);
	};
	defineGlobal('window', {
		location: { href: 'https://app.example.test/performance' },
		isSecureContext: true,
		localStorage: store,
		addEventListener: addEventListenerImpl
	});
	defineGlobal('localStorage', store);
	defineGlobal('navigator', { userAgent: 'error-reporting-test-agent' });
	// UNIQUE PER CALL, as the real one is. A constant id would let a queue bug
	// that conflates two distinct reports pass unnoticed here.
	let uuid = 0;
	defineGlobal('crypto', {
		randomUUID: () => `aaaaaaaa-bbbb-cccc-dddd-${String(++uuid).padStart(12, '0')}`
	});
	defineGlobal('AudioWorkletNode', function AudioWorkletNode() {});
}

before(async () => {
	originalFetch = globalThis.fetch;
	installBrowserGlobals();
	reporting = await loadTypeScriptModule('src/lib/client-error-reporting.ts', {
		viteApiBase: API_BASE
	});
});

afterEach(() => {
	installBrowserGlobals();
	reporting.__resetClientErrorReportingForTests();
});

function fire(type, event, capture = false) {
	const key = `${type}:${capture ? 'capture' : 'bubble'}`;
	for (const handler of listeners.get(key) ?? []) {
		handler(event);
	}
}

const ARTWORK_404_MARK = 'artwork-404';
const MARKED_ARTWORK_URL =
	'http://127.0.0.1:5273/api/v1/tracks/8025marked/artwork?size=orig&online=true';
const UNMARKED_ARTWORK_URL =
	'http://127.0.0.1:5273/api/v1/tracks/8025unmarked/artwork?size=orig&online=true';

function markedArtworkImg(src) {
	return {
		tagName: 'IMG',
		src,
		getAttribute: (name) => (name === 'data-expected-resource-error' ? ARTWORK_404_MARK : null)
	};
}

function fetchWithArtworkConfirm(posted, artworkGet) {
	return async (input, init) => {
		const req = typeof input === 'string' ? new Request(input, init) : input;
		if (req.method === 'GET' && req.url.includes('/artwork')) {
			return artworkGet(req.url);
		}
		posted.push(await req.clone().json());
		return new Response(JSON.stringify({ event_id: 'e8025', stored: true }), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
}

after(() => {
	globalThis.fetch = originalFetch;
});

function waitFor(predicate, label, attempts = 80) {
	return new Promise((resolve, reject) => {
		let left = attempts;
		const tick = () => {
			if (predicate()) return resolve();
			left -= 1;
			if (left <= 0) return reject(new Error(`timed out waiting for ${label}`));
			setTimeout(tick, 5);
		};
		tick();
	});
}

test('reportClientError POSTs payload fields to client-errors', async () => {
	let request;
	let body;
	globalThis.fetch = async (input) => {
		request = input;
		body = await input.clone().json();
		return new Response(JSON.stringify({ event_id: 'e1', stored: true }), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};

	reporting.reportClientError(new Error('boom-visible'), { source: 'unit' }, 'ui-error');
	await waitFor(() => body !== undefined, 'POST body');

	assert.equal(request.url, `${API_BASE}/api/v1/client-errors`);
	assert.equal(request.method, 'POST');
	assert.equal(body.kind, 'ui-error');
	assert.equal(body.message, 'boom-visible');
	assert.equal(typeof body.client_event_id, 'string');
	assert.ok(body.client_event_id.length > 0);
	if (typeof request.keepalive === 'boolean') {
		assert.equal(request.keepalive, true);
	}
	await waitFor(() => {
		const raw = store.getItem(QUEUE_KEY);
		return raw === null || raw === '[]';
	}, 'drain');
});

test('a typed daemon code leads the reported message once (OBS-5422)', async () => {
	const bodies = [];
	globalThis.fetch = async (input) => {
		bodies.push(await input.clone().json());
		return new Response(JSON.stringify({ event_id: 'e', stored: true }), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
	const coded = Object.assign(new Error('Track not found'), { code: 'TRACK_NOT_FOUND' });
	const already = Object.assign(new Error('TRACK_NOT_FOUND: Track not found'), {
		code: 'TRACK_NOT_FOUND'
	});
	reporting.reportClientError(coded, { source: 'typed-a' }, 'ui-error');
	reporting.reportClientError(already, { source: 'typed-b' }, 'ui-error');
	reporting.reportClientError(new Error('plain'), { source: 'typed-c' }, 'ui-error');
	await waitFor(() => bodies.length === 3, 'three POST bodies');
	const bySource = Object.fromEntries(bodies.map((b) => [b.context.source, b.message]));
	assert.equal(bySource['typed-a'], 'TRACK_NOT_FOUND: Track not found');
	assert.equal(bySource['typed-b'], 'TRACK_NOT_FOUND: Track not found');
	assert.equal(bySource['typed-c'], 'plain');
});

test('any_deck_live carries the registered transport probe, null without one', async () => {
	// The engine holds the Sentry forward while this is true (the "never send
	// while a deck is live" rule). Three cases, each of which must be
	// distinguishable on the wire: no probe (null: the engine falls back to
	// its mirror), a probe saying live (true), a probe that throws (null, not
	// false: unknown must not read as "safe to send").
	const bodies = [];
	globalThis.fetch = async (input) => {
		bodies.push(await input.clone().json());
		return new Response(JSON.stringify({ event_id: 'e-live', stored: true }), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};

	reporting.setLiveTransportProbe(null);
	reporting.reportClientError(new Error('no-probe'), { source: 'live-a' }, 'ui-error');
	await waitFor(() => bodies.length === 1, 'the no-probe POST');
	assert.equal(bodies[0].any_deck_live, null);

	reporting.setLiveTransportProbe(() => true);
	reporting.reportClientError(new Error('live-probe'), { source: 'live-b' }, 'ui-error');
	await waitFor(() => bodies.length === 2, 'the live-probe POST');
	assert.equal(bodies[1].any_deck_live, true);

	reporting.setLiveTransportProbe(() => false);
	reporting.reportClientError(new Error('idle-probe'), { source: 'live-c' }, 'ui-error');
	await waitFor(() => bodies.length === 3, 'the idle-probe POST');
	assert.equal(bodies[2].any_deck_live, false);

	reporting.setLiveTransportProbe(() => {
		throw new Error('probe exploded');
	});
	reporting.reportClientError(new Error('throwing-probe'), { source: 'live-d' }, 'ui-error');
	await waitFor(() => bodies.length === 4, 'the throwing-probe POST');
	assert.equal(bodies[3].any_deck_live, null);
	reporting.setLiveTransportProbe(null);
});

test('a non-2xx response leaves the item queued', async () => {
	let posts = 0;
	globalThis.fetch = async () => {
		posts += 1;
		return new Response(JSON.stringify({ detail: 'nope' }), {
			status: 500,
			statusText: 'Server Error',
			headers: { 'content-type': 'application/json' }
		});
	};

	reporting.reportClientError(new Error('keep-me'), { source: 'unit-non2xx' }, 'ui-error');
	await waitFor(() => posts >= 1, 'failed POST');
	await new Promise((resolve) => setTimeout(resolve, 20));

	const raw = store.getItem(QUEUE_KEY);
	assert.ok(raw !== null, 'queue should remain');
	const queue = JSON.parse(raw);
	assert.equal(queue.length, 1);
	assert.equal(queue[0].message, 'keep-me');
});

test('a 2xx response drains the queued item', async () => {
	let posts = 0;
	globalThis.fetch = async () => {
		posts += 1;
		return new Response(JSON.stringify({ event_id: 'e2', stored: true }), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};

	reporting.reportClientError(new Error('drain-me'), { source: 'unit-2xx' }, 'ui-error');
	await waitFor(() => posts >= 1, 'success POST');
	await waitFor(() => {
		const raw = store.getItem(QUEUE_KEY);
		if (raw === null) return true;
		return JSON.parse(raw).length === 0;
	}, 'empty queue');
});

/**
 * A REPORT RAISED WHILE A POST IS IN FLIGHT MUST SURVIVE.
 *
 * `flushQueue` used to take ONE snapshot of the queue before its first await
 * and write that snapshot back after each POST. `reportClientError` is
 * synchronous and appends straight to storage, so a second report landing
 * during the POST was written and then ERASED by the stale snapshot
 * overwriting it.
 *
 * That is the ordinary case, not a rare interleaving: an error toast writes its
 * own context-rich report, and anything it calls can report in the same tick.
 * The richer report is the one that arrives second, so the one lost was the one
 * worth having.
 *
 * NO PATCHED `fetch`. Unlike the three tests above, this one leaves
 * `globalThis.fetch` alone and stands up a REAL `node:http` server on
 * localhost, pointed at by the same `viteApiBase` the generated client reads.
 * The whole production request lifecycle therefore runs for real: the real
 * `api.POST`, a real fetch, a real socket, real headers, a real status and the
 * real response parse. Nothing about the client under test is substituted.
 *
 * That also makes the interleaving REAL rather than staged: the server accepts
 * the first request and does not answer it until the second report has been
 * written to storage, so the window under test is an actual in-flight HTTP
 * request rather than a promise a test held open.
 *
 * The server is a transport, not a stand-in implementation: it records what
 * arrived and returns the endpoint's real 200 shape. The client-error endpoint
 * itself is FastAPI and belongs to the python and e2e tiers; what is being
 * measured here is the browser-side durable queue's bookkeeping across an
 * await, which no server-side test can observe.
 *
 * [if] a report queued during an in-flight POST is dropped [then] fail, [else stop].
 */
test('a report raised during an in-flight POST is not erased by the flush', async () => {
	const posted = [];
	let releaseFirst;
	const firstHeld = new Promise((resolve) => {
		releaseFirst = resolve;
	});
	let received = 0;

	// The tests above replace `globalThis.fetch` and leave it replaced until
	// the `after` hook. Put the REAL one back, because a real server is only
	// worth standing up if a real request can reach it.
	const patchedFetch = globalThis.fetch;
	globalThis.fetch = originalFetch;

	const server = createServer((req, res) => {
		let body = '';
		req.on('data', (chunk) => {
			body += chunk;
		});
		req.on('end', async () => {
			received += 1;
			const isFirst = received === 1;
			// Hold the FIRST request open, unanswered, until the second report
			// has been written to storage. This is a genuinely in-flight HTTP
			// request, which is the state the defect lived in.
			if (isFirst) await firstHeld;
			posted.push({ url: req.url, method: req.method, message: JSON.parse(body).message });
			res.writeHead(200, { 'content-type': 'application/json' });
			res.end(JSON.stringify({ event_id: 'e-real', stored: true }));
		});
	});
	await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
	const base = `http://127.0.0.1:${server.address().port}`;

	try {
		// A SECOND module instance, bound to the real server's origin. The one
		// loaded in `before` points at a host nothing listens on.
		const live = await loadTypeScriptModule('src/lib/client-error-reporting.ts', {
			viteApiBase: base
		});
		live.reportClientError(new Error('first-report'), { source: 'race-a' }, 'ui-error');
		await waitFor(() => received === 1, 'the first POST reaching the server', 400);
		// Synchronous, straight into storage, exactly as a toast's own report is.
		live.reportClientError(new Error('second-report'), { source: 'race-b' }, 'ui-error');
		releaseFirst();

		await waitFor(
			() => posted.some((p) => p.message === 'second-report'),
			'the second report reaching the server',
			400
		);
		assert.deepEqual(
			posted.map((p) => p.message),
			['first-report', 'second-report']
		);
		assert.deepEqual(
			posted.map((p) => `${p.method} ${p.url}`),
			['POST /api/v1/client-errors', 'POST /api/v1/client-errors']
		);
		await waitFor(
			() => {
				const raw = store.getItem(QUEUE_KEY);
				return raw === null || JSON.parse(raw).length === 0;
			},
			'drain',
			400
		);
	} finally {
		globalThis.fetch = patchedFetch;
		await new Promise((resolve) => server.close(resolve));
	}
});

// requirement: ERRCAP-16950
// The browser's ResizeObserver loop notice (issue #16149): a window error event
// with this exact text and no error object, deferred notifications, not a failure.
const RO_LOOP = 'ResizeObserver loop completed with undelivered notifications.';

function collectPosts(posted) {
	return async (input) => {
		posted.push(await input.clone().json());
		return new Response(JSON.stringify({ event_id: 'e16149', stored: true }), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
}

test('[if] the browser raises its ResizeObserver loop notice with no error object [then] no window-error is posted, [else stop] (issue #16149)', async () => {
	const posted = [];
	globalThis.fetch = collectPosts(posted);
	reporting.installClientErrorReporting();
	fire('error', { error: null, message: RO_LOOP });
	fire('error', { error: null, message: 'Script error.' });
	await waitFor(() => posted.length > 0, 'control window-error POST');
	assert.deepEqual(
		posted.map((row) => [row.kind, row.message]),
		[['window-error', 'Script error.']]
	);
});

test('[if] a script throws an Error carrying the ResizeObserver loop text [then] it is still posted, [else stop] (issue #16149)', async () => {
	const posted = [];
	globalThis.fetch = collectPosts(posted);
	reporting.installClientErrorReporting();
	fire('error', { error: new Error(RO_LOOP), message: `Uncaught Error: ${RO_LOOP}` });
	await waitFor(() => posted.length > 0, 'thrown Error POST');
	assert.equal(posted[0].kind, 'window-error');
	assert.match(posted[0].message, /ResizeObserver loop completed/);
});

test('valued artwork-404 mark skips resource-error only when confirm GET is ARTWORK_NOT_FOUND 404 (issue #8025)', async () => {
	const posted = [];
	globalThis.fetch = fetchWithArtworkConfirm(
		posted,
		() =>
			new Response(JSON.stringify({ detail: { code: 'ARTWORK_NOT_FOUND', message: 'no cover' } }), {
				status: 404,
				headers: { 'content-type': 'application/json' }
			})
	);
	reporting.installClientErrorReporting();
	fire(
		'error',
		{ target: markedArtworkImg(MARKED_ARTWORK_URL), message: 'Failed to load resource' },
		true
	);
	fire(
		'error',
		{ target: { tagName: 'IMG', src: UNMARKED_ARTWORK_URL }, message: 'Failed to load resource' },
		true
	);
	await waitFor(
		() => posted.some((row) => row.context?.resource === UNMARKED_ARTWORK_URL),
		'unmarked control POST'
	);
	assert.deepEqual(
		posted.map((r) => r.context?.resource),
		[UNMARKED_ARTWORK_URL]
	);
});

// requirement: ERRCAP-16948
// The deck artwork of a borrowed virtual USB track (issues #16165, #16148): the
// borrower's /b2b/usb/tracks/{id}/artwork always 404s VUSB_NO_ARTWORK, because
// artwork is not lent in virtual USB v0, so DeckHeader (size=orig) and
// WaveTrackSummary / Mixer (size=s) posted a "Failed to load img" row per load.
const VUSB_ARTWORK_URL =
	'http://127.0.0.1:18621/api/v1/b2b/usb/tracks/usb-peer-5926d927d8f8-b674d723e0cc89d5d3b439e25cf03aff05d483ea/artwork?size=orig&online=true';

function json404(code) {
	return new Response(JSON.stringify({ detail: { code, message: 'no cover' } }), {
		status: 404,
		headers: { 'content-type': 'application/json' }
	});
}

test('[if] a marked deck artwork of a borrowed virtual USB track 404s VUSB_NO_ARTWORK [then] no resource-error is posted, [else stop] (issues #16165, #16148)', async () => {
	const posted = [];
	globalThis.fetch = fetchWithArtworkConfirm(posted, () => json404('VUSB_NO_ARTWORK'));
	reporting.installClientErrorReporting();
	fire(
		'error',
		{ target: markedArtworkImg(VUSB_ARTWORK_URL), message: 'Failed to load resource' },
		true
	);
	fire(
		'error',
		{ target: { tagName: 'IMG', src: UNMARKED_ARTWORK_URL }, message: 'Failed to load resource' },
		true
	);
	await waitFor(
		() => posted.some((row) => row.context?.resource === UNMARKED_ARTWORK_URL),
		'unmarked control POST'
	);
	assert.deepEqual(
		posted.map((r) => r.context?.resource),
		[UNMARKED_ARTWORK_URL]
	);
});

test('[if] a marked artwork confirm GET is a 404 with any other code [then] the resource-error is still posted, [else stop] (issues #16165, #16148)', async () => {
	const posted = [];
	globalThis.fetch = fetchWithArtworkConfirm(posted, () => json404('TRACK_NOT_FOUND'));
	reporting.installClientErrorReporting();
	fire(
		'error',
		{ target: markedArtworkImg(VUSB_ARTWORK_URL), message: 'Failed to load resource' },
		true
	);
	await waitFor(
		() => posted.some((row) => row.context?.resource === VUSB_ARTWORK_URL),
		'other-code 404 POST'
	);
	assert.equal(posted[0].kind, 'resource-error');
});

test('valued artwork-404 mark still POSTs when confirm GET is 500 (issue #8025)', async () => {
	const posted = [];
	globalThis.fetch = fetchWithArtworkConfirm(
		posted,
		() =>
			new Response(JSON.stringify({ detail: 'boom' }), {
				status: 500,
				headers: { 'content-type': 'application/json' }
			})
	);
	reporting.installClientErrorReporting();
	fire(
		'error',
		{ target: markedArtworkImg(MARKED_ARTWORK_URL), message: 'Failed to load resource' },
		true
	);
	await waitFor(
		() => posted.some((row) => row.context?.resource === MARKED_ARTWORK_URL),
		'500 POST'
	);
	assert.equal(posted[0].kind, 'resource-error');
});

test('valued artwork-404 mark still POSTs when confirm GET rejects (issue #8025)', async () => {
	const posted = [];
	globalThis.fetch = fetchWithArtworkConfirm(posted, () =>
		Promise.reject(new Error('network down'))
	);
	reporting.installClientErrorReporting();
	fire(
		'error',
		{ target: markedArtworkImg(MARKED_ARTWORK_URL), message: 'Failed to load resource' },
		true
	);
	await waitFor(
		() => posted.some((row) => row.context?.resource === MARKED_ARTWORK_URL),
		'network POST'
	);
	assert.equal(posted[0].kind, 'resource-error');
});

test('presence-only expected-resource-error mark still POSTs resource-error (issue #8025)', async () => {
	const posted = [];
	globalThis.fetch = async (input) => {
		posted.push(await input.clone().json());
		return new Response(JSON.stringify({ event_id: 'e8025b', stored: true }), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
	reporting.installClientErrorReporting();
	const presenceOnly = {
		tagName: 'IMG',
		src: MARKED_ARTWORK_URL,
		hasAttribute: (name) => name === 'data-expected-resource-error',
		getAttribute: (name) => (name === 'data-expected-resource-error' ? '' : null)
	};
	fire('error', { target: presenceOnly, message: 'Failed to load resource' }, true);
	await waitFor(() => posted.length === 1, 'presence-only POST');
	assert.equal(posted[0].context.resource, MARKED_ARTWORK_URL);
});

test('BUG_REPORT_TEXT_MAX_BYTES matches engine scrub cap (issue #11173)', async () => {
	const { BUG_REPORT_TEXT_MAX_BYTES } = await loadTypeScriptModule(
		'src/lib/client-error-reporting.ts'
	);
	assert.equal(BUG_REPORT_TEXT_MAX_BYTES, 256 * 1024);
});
