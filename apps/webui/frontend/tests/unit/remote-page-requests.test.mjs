/**
 * Phone remote Requests tab calls (issue #10448, CROWDREQ-10761).
 *
 * [if] Load is chosen [then] the load command posts through /remote/api/command
 * and :loaded follows only its success, [else stop].
 * [if] the tab is hidden [then] no /remote/api/requests poll is sent, [else stop].
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { shouldPollRequests } from '../../static/remote/requests-tab-render.js';
import { fetchRequestsState, loadRequestToDeck } from '../../static/remote/requests-tab.js';

function recordingApi(responses = {}) {
	const calls = [];
	const api = async (path, init = {}) => {
		calls.push({ path, method: init.method ?? 'GET', body: init.body ?? null });
		const scripted = responses[path] ?? { ok: true, status: 200, body: {} };
		return { ok: scripted.ok, status: scripted.status, json: async () => scripted.body };
	};
	return { api, calls };
}

test('Load posts the load command, then :loaded after its success', async () => {
	const { api, calls } = recordingApi();
	const row = { id: 'req-1', kind: 'track', stable_id: 'trk-1' };
	const response = await loadRequestToDeck(api, row, 2);
	assert.equal(response.ok, true);
	assert.deepEqual(
		calls.map((call) => [call.method, call.path]),
		[
			['POST', '/remote/api/command'],
			['POST', '/remote/api/requests/req-1:loaded']
		]
	);
	assert.deepEqual(JSON.parse(calls[0].body), {
		single: { type: 'load', deck: 2, stable_id: 'trk-1' }
	});
});

test('a failed load command never posts :loaded', async () => {
	const { api, calls } = recordingApi({
		'/remote/api/command': { ok: false, status: 409, body: { error: 'deck_busy' } }
	});
	const response = await loadRequestToDeck(
		api,
		{ id: 'req-1', kind: 'track', stable_id: 'trk-1' },
		1
	);
	assert.equal(response.ok, false);
	assert.equal(response.status, 409);
	assert.deepEqual(
		calls.map((call) => call.path),
		['/remote/api/command']
	);
});

test('a text request only posts :loaded, with the id encoded', async () => {
	const { api, calls } = recordingApi();
	await loadRequestToDeck(api, { id: 'a/b', kind: 'text', text: 'something funky' }, 1);
	assert.deepEqual(
		calls.map((call) => [call.method, call.path]),
		[['POST', '/remote/api/requests/a%2Fb:loaded']]
	);
});

test('fetchRequestsState reads session and list, and an error list is empty', async () => {
	const { api, calls } = recordingApi({
		'/remote/api/requests/session': { ok: true, status: 200, body: { open: true } },
		'/remote/api/requests': { ok: false, status: 401, body: {} }
	});
	const state = await fetchRequestsState(api);
	assert.deepEqual(calls.map((call) => call.path).sort(), [
		'/remote/api/requests',
		'/remote/api/requests/session'
	]);
	assert.equal(state.session.open, true);
	assert.deepEqual(state.requests, []);
});

test('polling gate: only the visible Requests tab polls', () => {
	assert.equal(shouldPollRequests('requests', false), true);
	assert.equal(shouldPollRequests('requests', true), false);
	assert.equal(shouldPollRequests('decks', false), false);
});

test('a hidden tab sends no requests poll across ticks', async () => {
	const { api, calls } = recordingApi();
	const tick = async (hidden) => {
		if (shouldPollRequests('requests', hidden)) await fetchRequestsState(api);
	};
	for (let i = 0; i < 5; i += 1) await tick(true);
	assert.equal(calls.filter((call) => call.path === '/remote/api/requests').length, 0);
	await tick(false);
	assert.equal(calls.filter((call) => call.path === '/remote/api/requests').length, 1);
});
