/** OJ-16264: the Library publishes the same OJ read model through the real lease controller. */
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';

const { buildOjUiMirror, installOjUiMirror } = await loadTypeScriptModule(
	'src/lib/assistant/oj-ui-mirror.ts'
);
const { createUiMirrorOwner } = await loadTypeScriptModule('src/lib/rb/ui-mirror-owner.ts');
const { createTabLeadership } = await loadTypeScriptModule('src/lib/rb/tab-leadership.ts');
const originalFetch = globalThis.fetch;
afterEach(() => {
	globalThis.fetch = originalFetch;
});
const flush = async () => {
	for (let i = 0; i < 10; i += 1) await new Promise((resolve) => setImmediate(resolve));
};
const json = (body) =>
	new Response(JSON.stringify(body), {
		status: 200,
		headers: { 'content-type': 'application/json' }
	});

function harness(lease = { held: false, holder: null }) {
	const requests = [];
	let tick;
	let stopped = false;
	const leadership = createTabLeadership({ locks: null });
	globalThis.fetch = async (url, init = {}) => {
		requests.push({ url, ...init });
		return json(init.method === undefined ? lease : {});
	};
	const host = new EventTarget();
	const owner = createUiMirrorOwner();
	const stop = installOjUiMirror({
		owner,
		leadership: () => leadership,
		window: host,
		visible: () => true,
		build: () => ({ client_open: true, oj: { view: 'panel' } }),
		ticker: (publish) => {
			tick = publish;
			return () => {
				stopped = true;
			};
		}
	});
	return { stop, requests, host, owner, tick: () => tick(), stopped: () => stopped };
}

test('partial mirror follows each snapshot, with real visibility and no fabricated performance fields', () => {
	let snapshot = {
		view: 'panel',
		conversation: { items: [{ text: 'Old claim' }], buttons: [{ id: 'jump' }] }
	};
	const input = {
		clientId: 'common-tab',
		snapshot: () => snapshot,
		visible: false,
		now: () => new Date('2026-11-26T12:00:00Z')
	};
	assert.deepEqual(buildOjUiMirror(input), {
		client_open: true,
		client_id: 'common-tab',
		tab: { visible: false },
		published_at: '2026-11-26T12:00:00.000Z',
		oj: snapshot
	});
	snapshot = { view: 'icon', conversation: null };
	assert.deepEqual(buildOjUiMirror(input).oj, snapshot);
	for (const field of ['mirror_schema', 'decks', 'mixer', 'autoplay_enabled', 'audio_health'])
		assert.equal(field in buildOjUiMirror(input), false, field);
});

test('active common owner initially publishes, repeats on cadence and deletes with its identity', async () => {
	const h = harness();
	await flush();
	assert.equal(h.requests.filter((r) => r.method === 'PUT').length, 1);
	h.tick();
	await flush();
	assert.equal(h.requests.filter((r) => r.method === 'PUT').length, 2);
	await h.stop();
	assert.equal(h.stopped(), true);
	const writes = h.requests.filter((r) => r.method === 'PUT');
	const deletes = h.requests.filter((r) => r.method === 'DELETE');
	assert.equal(deletes.length, 1);
	assert.equal(deletes[0].headers['x-opendj-client-id'], writes[0].headers['x-opendj-lease']);
	h.tick();
	await h.stop();
	await flush();
	assert.equal(h.requests.filter((r) => r.method === 'PUT').length, 2);
	assert.equal(h.requests.filter((r) => r.method === 'DELETE').length, 1);
});

test('a playing sibling makes the common publisher a silent follower which never deletes', async () => {
	const h = harness({
		held: true,
		holder: 'playing-tab',
		holder_playing: true,
		holder_yieldable: false
	});
	await flush();
	h.tick();
	await flush();
	await h.stop();
	assert.equal(
		h.requests.some((r) => r.method === 'PUT' || r.method === 'DELETE'),
		false
	);
});

test('pagehide and route cleanup share one DELETE and finish before successor activation', async () => {
	const h = harness();
	await flush();
	let finishDelete;
	const deleted = new Promise((resolve) => {
		finishDelete = resolve;
	});
	const fetch = globalThis.fetch;
	globalThis.fetch = async (url, init = {}) => {
		const reply = await fetch(url, init);
		if (init.method === 'DELETE') await deleted;
		return reply;
	};
	h.host.dispatchEvent(new Event('pagehide'));
	let starts = 0;
	const successor = h.owner.install('performance', () => {
		starts += 1;
		return async () => {};
	});
	const stopped = h.stop();
	await flush();
	assert.equal(starts, 0);
	assert.equal(h.requests.filter((r) => r.method === 'DELETE').length, 1);
	finishDelete();
	await stopped;
	assert.equal(starts, 1);
	await h.stop();
	assert.equal(h.requests.filter((r) => r.method === 'DELETE').length, 1);
	await successor();
});
