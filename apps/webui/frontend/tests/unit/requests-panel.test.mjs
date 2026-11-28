/**
 * Requests panel (issue #15756): SSR markup of RequestsPanel.svelte from a
 * fake store snapshot, plus the load-then-mark ordering in
 * requests-panel-actions.ts.
 *
 * Regression lines:
 * - if two requests do not render a badge of 2 and two rows with name,
 *   title and votes then the DJ cannot see who asked for what
 * - if an empty snapshot renders Load buttons or no "No requests" line
 *   then the panel offers loads of nothing
 * - if loadThenMark calls markLoaded before loadToDeck resolves, or after
 *   it rejects, then a failed load silently drops the request
 * - if a text request (no stable_id) gets Load buttons then a click loads
 *   nothing and still marks it loaded
 */

import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let ssr;
let actions;

before(async () => {
	ssr = await loadSvelteSsrModule(
		[
			"export { default as RequestsPanel } from '$lib/components/rb/browser/RequestsPanel.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
	actions = await loadTypeScriptModule('src/lib/components/rb/browser/requests-panel-actions.ts');
});

function trackRow(id, over = {}) {
	return {
		id,
		created_at: '2026-11-24T16:00:00Z',
		kind: 'track',
		stable_id: `stable-${id}`,
		text: null,
		requester_name: `Guest ${id}`,
		requester_key: `key-${id}`,
		votes: 0,
		status: 'new',
		status_at: '2026-11-24T16:00:00Z',
		title: `Title ${id}`,
		artist: `Artist ${id}`,
		...over
	};
}

function fakeStore(requests) {
	const snap = Object.freeze({ requests, badge: requests.length, error: null });
	return {
		snapshot: () => snap,
		subscribe: () => () => {},
		dismiss: async () => {},
		markLoaded: async () => {},
		open() {},
		close() {},
		visibilityChanged() {},
		stop() {}
	};
}

function renderPanel(requests, { sessionOpen = true } = {}) {
	return ssr.render(ssr.RequestsPanel, {
		props: {
			store: fakeStore(requests),
			loadToDeck: async () => {},
			sessionOpen,
			setSessionOpen: async () => {}
		}
	}).body;
}

const count = (html, needle) => html.split(needle).length - 1;

//-----------------------------------------------------------------------------

test('two requests render a badge of 2 and two rows with name, title and votes', () => {
	const html = renderPanel([
		trackRow('r1', { requester_name: 'Ada', title: 'Blue Monday', votes: 3 }),
		trackRow('r2', { requester_name: 'Grace', title: 'Windowlicker', votes: 7 })
	]);
	assert.match(html, /data-testid="requests-badge"[^>]*>2<\/span>/);
	assert.equal(count(html, 'data-testid="request-row"'), 2);
	for (const text of ['Ada', 'Grace', 'Blue Monday', 'Windowlicker']) {
		assert.ok(html.includes(text), `markup is missing ${text}`);
	}
	assert.match(html, /data-testid="request-votes"[^>]*>3<\/span>/);
	assert.match(html, /data-testid="request-votes"[^>]*>7<\/span>/);
	assert.equal(count(html, 'data-testid="request-load"'), 8);
	for (const deck of [1, 2, 3, 4]) assert.ok(html.includes(`Load to ${deck}`));
	assert.equal(count(html, 'data-testid="request-dismiss"'), 2);
});

test('an empty snapshot says there are no requests and renders no Load buttons', () => {
	const html = renderPanel([]);
	assert.ok(html.includes('No requests'));
	assert.equal(count(html, 'data-testid="request-load"'), 0);
	assert.equal(count(html, 'data-testid="request-row"'), 0);
	assert.match(html, /data-testid="requests-badge"[^>]*>0<\/span>/);
});

test('a text request renders its text and Dismiss but no Load buttons', () => {
	const html = renderPanel([
		trackRow('t1', { kind: 'text', stable_id: null, text: 'play something funky', title: '' })
	]);
	assert.equal(count(html, 'data-testid="request-row"'), 1);
	assert.ok(html.includes('play something funky'));
	assert.equal(count(html, 'data-testid="request-load"'), 0);
	assert.equal(count(html, 'data-testid="request-dismiss"'), 1);
});

test('the session toggle reads Close while open and Open while closed', () => {
	assert.match(renderPanel([], { sessionOpen: true }), /aria-pressed="true"[^>]*>Close<\/button>/);
	assert.match(renderPanel([], { sessionOpen: false }), /aria-pressed="false"[^>]*>Open<\/button>/);
});

//-----------------------------------------------------------------------------

test('loadThenMark marks the request loaded once, only after loadToDeck resolves', async () => {
	const log = [];
	const store = { markLoaded: async (id) => void log.push(`mark:${id}`) };
	const loadToDeck = async (stableId, deck) => {
		await new Promise((resolve) => setTimeout(resolve, 0));
		log.push(`load:${stableId}:${deck}`);
	};
	await actions.loadThenMark(store, loadToDeck, trackRow('r1'), 2);
	assert.deepEqual(log, ['load:stable-r1:2', 'mark:r1']);
});

test('loadThenMark never marks the request loaded when loadToDeck rejects', async () => {
	let marks = 0;
	const store = { markLoaded: async () => void marks++ };
	const loadToDeck = async () => {
		throw new Error('deck busy');
	};
	await assert.rejects(actions.loadThenMark(store, loadToDeck, trackRow('r1'), 1), /deck busy/);
	assert.equal(marks, 0);
});

test('loadThenMark rejects a text request without loading or marking', async () => {
	let calls = 0;
	const store = { markLoaded: async () => void calls++ };
	const loadToDeck = async () => void calls++;
	const textRow = trackRow('t1', { kind: 'text', stable_id: null });
	await assert.rejects(actions.loadThenMark(store, loadToDeck, textRow, 1), /t1 has no track/);
	assert.equal(calls, 0);
});
