import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';
import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

// NAV-16618: synthesized session payloads cover the client and rail rendering.
// Real persisted-store and mounted-command coverage lives in history-sessions.spec.ts.
let api;
let sessions;
let nights;
let panes;
let ssr;
const API_BASE = 'https://history-session.example.test';
const current = {
	source: 'current',
	session_id: 'live',
	started_at: '2026-11-21T20:00:00Z',
	ended_at: null,
	expired: false,
	count: 2
};
const recorded = {
	...current,
	source: 'set',
	session_id: 'recording-1',
	ended_at: '2026-11-21T22:00:00Z'
};
const noop = () => {};
before(async () => {
	api = await loadTypeScriptModule('src/lib/history/history-api.ts', { viteApiBase: API_BASE });
	sessions = await loadTypeScriptModule('src/lib/history/history-session-pane.ts');
	nights = await loadTypeScriptModule('src/lib/history/history-night-pane.ts');
	panes = await loadTypeScriptModule('src/lib/components/rb/browser/pane-contract.svelte.ts');
	ssr = await loadSvelteSsrModule(
		"export { default as View } from '$lib/components/rb/browser/HistoryPanelView.svelte'; export { render } from 'svelte/server';"
	);
});
function fetchResponse(calls, body, status = 200) {
	return async (url) => {
		calls.push(String(url));
		return new Response(JSON.stringify(body), {
			status,
			headers: { 'Content-Type': 'application/json' }
		});
	};
}
function render(props = {}) {
	return ssr.render(ssr.View, {
		props: {
			days: [],
			loading: false,
			error: null,
			night: null,
			plays: [],
			playsLoading: false,
			playsError: null,
			saving: false,
			oncollection: noop,
			onopen: noop,
			onback: noop,
			onsave: noop,
			ondaymenu: noop,
			onplaymenu: noop,
			current: null,
			sessions: [],
			sessionsLoading: false,
			sessionsError: null,
			onopensession: noop,
			onretrysessions: noop,
			...props
		}
	}).body;
}
test('session clients use the three real history endpoints and propagate failed reads', async () => {
	const calls = [];
	assert.deepEqual(
		await api.fetchHistorySessions(fetchResponse(calls, { current, sessions: [recorded] })),
		{ current, sessions: [recorded] }
	);
	await api.fetchHistorySession(
		{ source: 'current' },
		fetchResponse(calls, { summary: current, plays: [] })
	);
	await api.fetchHistorySession(
		{ source: 'set', session_id: 'one two' },
		fetchResponse(calls, { summary: recorded, plays: [] })
	);
	assert.deepEqual(calls, [
		`${API_BASE}/api/v1/history/sessions`,
		`${API_BASE}/api/v1/history/sessions/current`,
		`${API_BASE}/api/v1/history/sessions/sets/one%20two`
	]);
	await assert.rejects(
		api.fetchHistorySessions(fetchResponse([], { detail: 'corrupt session store' }, 500)),
		/corrupt session store/
	);
	await assert.rejects(
		api.fetchHistorySession(
			{ source: 'current' },
			fetchResponse([], { detail: 'unreadable tracker' }, 503)
		),
		/unreadable tracker/
	);
});
test('session pane IDs round trip once and malformed addresses are rejected', () => {
	assert.deepEqual(sessions.historySessionAddress('history-session:current'), {
		source: 'current'
	});
	const address = { source: 'set', session_id: 'set % name' };
	assert.deepEqual(sessions.historySessionAddress(sessions.historySessionId(address)), address);
	for (const id of [
		null,
		'playlist-1',
		'history-session:set:',
		'history-session:set:%ZZ',
		'history-session:set:../bad',
		'history-session:set:%2Fbad',
		'history-session:set:bad%3Fname'
	])
		assert.equal(sessions.historySessionAddress(id), null);
	assert.throws(() => sessions.historySessionId({ source: 'set', session_id: '../bad' }));
});
test('session nodes reuse the read-only History kind and truthful session labels', () => {
	const node = sessions.historySessionNode({ source: 'current' }, 2);
	assert.equal(node.kind, 'history');
	assert.equal(node.name, 'Current session');
	assert.equal(node.track_count, 2);
	assert.match(sessions.historySessionLabel(recorded), /2026/);
	assert.match(sessions.historySessionLabel({ ...current, expired: true }), /expired/i);
});
test('session plays reuse collection rows, preserve repeats and omit removed IDs', () => {
	const plays = ['a', 'removed', 'b', 'a'].map((stable_id, position) => ({
		stable_id,
		position,
		played_at: `2026-11-21T20:0${position}:00Z`
	}));
	const rows = nights.historyNightRows(
		plays,
		[
			{ stable_id: 'a', title: 'First' },
			{ stable_id: 'b', title: 'Second' }
		],
		(item, order) => ({ ...item, order })
	);
	assert.deepEqual(
		rows.map((row) => [row.stable_id, row.order]),
		[
			['a', 1],
			['b', 2],
			['a', 3]
		]
	);
	assert.equal(rows[2].played_at, plays[3].played_at);
	assert.equal(rows[1].title, 'Second');
});
test('session rail shows current then prior choices and keeps the existing nights section', () => {
	const html = render({ current, sessions: [recorded], days: [{ date: '2026-11-20', count: 1 }] });
	assert.match(html, /Sessions/);
	assert.ok(
		html.indexOf('Current session') <
			html.indexOf('data-session-id="history-session:set:recording-1"')
	);
	assert.match(html, /2 plays/);
	assert.match(html, /data-testid="history-night"/);
	assert.doesNotMatch(html, /data-testid="history-play"/);
});
test('session loading, empty and failures stay distinct with a Retry action', () => {
	assert.match(render({ sessionsLoading: true }), /Loading sessions/);
	assert.match(render(), /No session history yet/);
	const failed = render({ sessionsError: 'unreadable tracker' });
	assert.match(failed, /Session history failed to load: unreadable tracker/);
	assert.match(failed, /data-testid="history-sessions-retry"/);
	assert.doesNotMatch(failed, /No session history yet/);
	const detail = render({
		selectedSessionError: 'timeline unreadable',
		selectedSessionId: 'history-session:set:recording-1',
		onretrysession: noop
	});
	assert.match(detail, /timeline unreadable/);
	assert.match(detail, /data-testid="history-session-retry"/);
});
test('history pane failure clears on retry and late responses cannot replace it', () => {
	const pane = panes.createPaneStore();
	const old = pane.beginLoad('history-session:current', 'Current session', 'history');
	assert.equal(pane.failLoad(old, 'unreadable tracker'), true);
	const retry = pane.beginLoad('history-session:current', 'Current session', 'history');
	assert.equal(pane.error, null);
	assert.equal(pane.completeLoad(retry, [], false), true);
	assert.equal(pane.failLoad(old, 'late failure'), false);
	assert.equal(pane.completeLoad(old, [{ stable_id: 'stale' }], false), false);
	assert.deepEqual(pane.rows, []);
	assert.equal(pane.error, null);
});
