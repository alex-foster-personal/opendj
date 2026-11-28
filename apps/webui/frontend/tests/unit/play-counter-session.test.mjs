import assert from 'node:assert/strict';
import { after, afterEach, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'https://engine.example.test';

let mod;
let originalFetch;

before(async () => {
	originalFetch = globalThis.fetch;
	mod = await loadTypeScriptModule('src/lib/plays/play-counter.ts', { viteApiBase: API_BASE });
});

after(() => {
	globalThis.fetch = originalFetch;
});

afterEach(() => {
	globalThis.fetch = originalFetch;
});

function harness({ recordingSessionId, post, defaultPost = false } = {}) {
	// Synthesized deck/state inputs drive the real counter with deterministic seams.
	const deck = { stable_id: 'sid-a', duration_ms: 240_000 };
	const world = { t: 0 };
	const posts = [];
	let ids = 0;
	const counterOptions = {
		sample: () => ({
			decks: {
				1: { ...deck },
				2: { stable_id: null },
				3: { stable_id: null },
				4: { stable_id: null }
			}
		}),
		heard: () => true,
		now: () => world.t,
		newPlayId: () => `play-${++ids}`,
		recordingSessionId
	};
	if (!defaultPost) {
		counterOptions.post =
			post ??
			(async (play) => {
				posts.push(play);
			});
	}
	const counter = mod.createPlayCounter(counterOptions);
	const run = (seconds) => {
		for (let i = 0; i < seconds; i += 1) {
			world.t += 1000;
			counter.tick();
		}
	};
	return { counter, posts, run };
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

test('posts the active recording session id in the wire body', async () => {
	const requests = [];
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		requests.push({ url: request.url, body: await request.text() });
		return new Response(JSON.stringify({}), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
	const h = harness({ recordingSessionId: () => 'S1', defaultPost: true });
	h.counter.tick();
	h.run(mod.PLAY_THRESHOLD_S);
	await settle();
	await settle();
	assert.equal(requests.length, 1);
	assert.equal(requests[0].url, `${API_BASE}/api/v1/tracks/sid-a/plays`);
	assert.deepEqual(JSON.parse(requests[0].body), {
		play_id: 'play-1',
		audible_s: 60,
		deck: 1,
		duration_ms: 240_000,
		session_id: 'S1'
	});
});

test('omits session_id when no recording is active', async () => {
	const requests = [];
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		requests.push(JSON.parse(await request.text()));
		return new Response(JSON.stringify({}), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
	const h = harness({ recordingSessionId: () => null, defaultPost: true });
	h.counter.tick();
	h.run(mod.PLAY_THRESHOLD_S);
	await settle();
	await settle();
	assert.equal(requests.length, 1);
	assert.equal(Object.hasOwn(requests[0], 'session_id'), false);
});

test('reads the session id at post time, not deck-load time', async () => {
	let sessionId = 'S1';
	const h = harness({ recordingSessionId: () => sessionId });
	h.counter.tick();
	h.run(mod.PLAY_THRESHOLD_S - 1);
	sessionId = null;
	h.run(1);
	await settle();
	assert.equal(h.posts.length, 1);
	assert.equal(Object.hasOwn(h.posts[0], 'sessionId'), false);
});

test('omits the wire session id when recording stops before the post', async () => {
	const requests = [];
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		requests.push(JSON.parse(await request.text()));
		return new Response(JSON.stringify({}), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
	let sessionId = 'S1';
	const h = harness({ recordingSessionId: () => sessionId, defaultPost: true });
	h.counter.tick();
	h.run(mod.PLAY_THRESHOLD_S - 1);
	sessionId = null;
	h.run(1);
	await settle();
	await settle();
	assert.equal(requests.length, 1);
	assert.equal(Object.hasOwn(requests[0], 'session_id'), false);
});

test('includes a session that starts before the qualifying post', async () => {
	let sessionId = null;
	const h = harness({ recordingSessionId: () => sessionId });
	h.counter.tick();
	h.run(mod.PLAY_THRESHOLD_S - 1);
	sessionId = 'S1';
	h.run(1);
	await settle();
	assert.equal(h.posts[0].sessionId, 'S1');
});

test('includes the wire session id when recording starts before the post', async () => {
	const requests = [];
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		requests.push(JSON.parse(await request.text()));
		return new Response(JSON.stringify({}), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
	let sessionId = null;
	const h = harness({ recordingSessionId: () => sessionId, defaultPost: true });
	h.counter.tick();
	h.run(mod.PLAY_THRESHOLD_S - 1);
	sessionId = 'S1';
	h.run(1);
	await settle();
	await settle();
	assert.equal(requests.length, 1);
	assert.equal(requests[0].session_id, 'S1');
});

test('reads the latest session for each retry while keeping the play id', async () => {
	let sessionId = 'S1';
	let fail = true;
	const posts = [];
	const h = harness({
		recordingSessionId: () => sessionId,
		post: async (play) => {
			posts.push(play);
			if (fail) throw new Error('network down');
		}
	});
	h.counter.tick();
	h.run(mod.PLAY_THRESHOLD_S);
	await settle();
	sessionId = 'S2';
	fail = false;
	h.run(1);
	await settle();
	assert.deepEqual(
		posts.map((play) => ({ playId: play.playId, sessionId: play.sessionId })),
		[
			{ playId: 'play-1', sessionId: 'S1' },
			{ playId: 'play-1', sessionId: 'S2' }
		]
	);
});
