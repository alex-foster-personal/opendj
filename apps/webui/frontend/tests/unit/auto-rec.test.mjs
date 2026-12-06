import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'https://auto-rec.example.test';
let autoRec;
let originalFetch;
let startPosts;

before(async () => {
	originalFetch = globalThis.fetch;
	autoRec = await loadTypeScriptModule('src/lib/sets/auto-rec.ts', { viteApiBase: API_BASE });
});

after(() => {
	autoRec.resetSetAutoRecSession();
	globalThis.fetch = originalFetch;
});

function installFetch({ active = false, continuePending = null, autoStart = true } = {}) {
	startPosts = 0;
	globalThis.fetch = async (request) => {
		const url = request.url;
		if (url.endsWith('/api/v1/flags')) {
			// Synthesized dependency payload: this suite exercises auto-REC, not flag loading.
			return Response.json({ flags: [], build_profile: 'full', sandboxed: false });
		}
		if (url.endsWith('/api/sets/recorder/auto')) {
			return Response.json({ silence_stop_min: null });
		}
		if (url.endsWith('/api/sets/recorder/remembered-input')) {
			return new Response(JSON.stringify({ remembered: { kind: 'master', name: null } }), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			});
		}
		if (url.endsWith('/api/sets/recorder/auto-start')) {
			return new Response(JSON.stringify({ enabled: autoStart }), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			});
		}
		if (url.endsWith('/api/sets/recorder') && request.method === 'GET') {
			return new Response(
				JSON.stringify({
					active,
					session_id: active ? '2026-11-10T08-00-00' : null,
					pid: 1,
					owned: true,
					recoverable: false,
					capture: active ? 'recording' : 'none',
					capture_source: 'master',
					continue_pending: continuePending
				}),
				{ status: 200, headers: { 'content-type': 'application/json' } }
			);
		}
		if (url.endsWith('/api/sets/recorder/start')) {
			startPosts += 1;
			return new Response(
				JSON.stringify({
					active: true,
					session_id: '2026-11-10T08-00-00',
					pid: 1,
					owned: true,
					recoverable: false,
					capture: 'recording',
					capture_source: 'none'
				}),
				{ status: 201, headers: { 'content-type': 'application/json' } }
			);
		}
		throw new Error(`unexpected fetch ${request.method} ${url}`);
	};
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

test('first play starts REC when auto-REC is on', async () => {
	autoRec.resetSetAutoRecSession();
	autoRec.setSetAutoRecEnabledForTest(true);
	installFetch({ active: false });
	autoRec.maybeStartAutoRecOnFirstPlay();
	await tick();
	await tick();
	assert.equal(startPosts, 1, 'if first play does not start REC then auto-REC is broken');
});

// PERFMODE-17227, Practice memory profile (the maintainer, Sat 5 Dec 2026): Gig "records your set by default"; Practice does not.
test('if a first play in Practice starts REC, or one in Gig does not, then broken', async () => {
	autoRec.resetSetAutoRecSession();
	autoRec.setSetAutoRecEnabledForTest(true);
	installFetch({ active: false });
	autoRec.maybeStartAutoRecOnFirstPlay('?context=practice&muted=1');
	await tick();
	await tick();
	assert.equal(startPosts, 0, 'if Practice starts REC then a rehearsal records like a gig');
	assert.equal(
		autoRec.autoRecSessionConsumed(),
		false,
		'if Practice consumes the first play then a later switch to Gig never records'
	);
	autoRec.maybeStartAutoRecOnFirstPlay('?muted=1');
	await tick();
	await tick();
	assert.equal(startPosts, 1, 'if Gig does not start REC then the Gig default is lost');
});

test('a second play in the same session does not start a second recording', async () => {
	autoRec.resetSetAutoRecSession();
	autoRec.setSetAutoRecEnabledForTest(true);
	installFetch({ active: false });
	autoRec.maybeStartAutoRecOnFirstPlay();
	autoRec.maybeStartAutoRecOnFirstPlay();
	await tick();
	await tick();
	assert.equal(startPosts, 1, 'if a second play starts REC again then auto-REC is broken');
});

test('the auto-REC build switch reads on or off; unset keeps the default on; junk throws', () => {
	assert.equal(autoRec.setAutoRecFlag('on'), 'on');
	assert.equal(
		autoRec.setAutoRecFlag('off'),
		'off',
		'if off reads on then a harness cannot keep REC idle'
	);
	assert.equal(
		autoRec.setAutoRecFlag(undefined),
		'on',
		'if unset reads off then SETREC-11802b default on is lost'
	);
	for (const bad of ['true', '1', 'OFF', false, null]) {
		assert.throws(() => autoRec.setAutoRecFlag(bad), /VITE_SET_AUTO_REC must be on or off/);
	}
});

test('a build with auto-REC switched off starts nothing on first play', async () => {
	autoRec.resetSetAutoRecSession();
	autoRec.setSetAutoRecEnabledForTest(autoRec.setAutoRecFlag('off') === 'on');
	installFetch({ active: false });
	autoRec.maybeStartAutoRecOnFirstPlay();
	await tick();
	await tick();
	assert.equal(
		startPosts,
		0,
		'if a switched-off build starts REC then shared e2e engines collect stalled recordings'
	);
});

// SETREC-15677: a restart never starts a recording by itself.
test('a recording a restart closed blocks the first-play start until it is answered', async () => {
	autoRec.resetSetAutoRecSession();
	autoRec.setSetAutoRecEnabledForTest(true);
	installFetch({
		continuePending: {
			session_id: '2026-11-16T22-40-09',
			interrupted_at: '2026-11-16T23:15:32.396+00:00'
		}
	});
	autoRec.maybeStartAutoRecOnFirstPlay();
	await tick();
	await tick();
	assert.equal(
		startPosts,
		0,
		'if first play starts REC while the continue question waits then a restart records by itself'
	);
	assert.equal(
		autoRec.autoRecSessionConsumed(),
		false,
		'if the blocked play consumes auto-REC then a later first play never records'
	);
});

test('an agent switching first-play REC off starts nothing', async () => {
	autoRec.resetSetAutoRecSession();
	autoRec.setSetAutoRecEnabledForTest(true);
	installFetch({ autoStart: false });
	autoRec.maybeStartAutoRecOnFirstPlay();
	await tick();
	await tick();
	assert.equal(
		startPosts,
		0,
		'if first play starts REC with the switch off then the agent route is ignored'
	);
});

test('the plays a session restore makes never start a recording', async () => {
	autoRec.resetSetAutoRecSession();
	autoRec.setSetAutoRecEnabledForTest(true);
	installFetch();
	autoRec.consumeAutoRecForSessionRestore();
	autoRec.maybeStartAutoRecOnFirstPlay();
	await tick();
	await tick();
	assert.equal(
		startPosts,
		0,
		'if a restore Resume click starts REC then the first-play start fires on a restore'
	);
});
