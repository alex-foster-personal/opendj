/**
 * SETNOTE-16252: the Set notes pad is reported to, and driven from, /api/v1/set-notes-pad.
 *
 * [if] the owner opens or resizes the pad and no PUT with source ui follows, an agent's
 * open + scope + size request does not open that scope at that size, or a request for a
 * scope whose unsaved draft cannot be saved replaces the draft [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { afterEach, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'http://set-notes-pad.test';
const ENTRY = 'src/lib/set-notes/store.svelte.ts';

function json(status, body) {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json' }
	});
}

function fakeStorage() {
	const items = new Map();
	return {
		getItem: (key) => (items.has(key) ? items.get(key) : null),
		setItem: (key, value) => items.set(key, String(value)),
		removeItem: (key) => items.delete(key)
	};
}

/** GET pad answers `pad`; GET note answers `notes[scope]` or 404; every request is recorded. */
function installFetch({ pad, notes = {}, notePutStatus = 200 }) {
	const calls = [];
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		const path = decodeURIComponent(new URL(request.url).pathname);
		const body = request.method === 'PUT' ? await request.json() : null;
		calls.push({ method: request.method, path, body });
		if (path === '/api/v1/set-notes-pad')
			return json(200, request.method === 'GET' ? pad : { ...pad, ...body });
		const scope = path.slice('/api/v1/set-notes/'.length);
		if (request.method === 'PUT') {
			if (notePutStatus !== 200) return json(notePutStatus, { detail: 'boom' });
			return json(200, {
				scope,
				...body,
				rev: body.base_rev + 1,
				updated_at: new Date().toISOString()
			});
		}
		return scope in notes ? json(200, notes[scope]) : json(404, { detail: { error: 'not_found' } });
	};
	return calls;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

beforeEach(() => {
	globalThis.window = {
		localStorage: fakeStorage(),
		addEventListener() {},
		removeEventListener() {}
	};
});

afterEach(async () => {
	await sleep(300);
	delete globalThis.window;
	delete globalThis.fetch;
});

test('opening and resizing the pad reports it with source ui, once per burst', async () => {
	const calls = installFetch({ pad: {} });
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	mod.setSetNotesOpen(true);
	mod.moveSetNotesPad({ w: 480, h: 300 });
	await sleep(400);
	const reports = calls.filter((c) => c.path === '/api/v1/set-notes-pad' && c.method === 'PUT');
	assert.equal(reports.length, 1, 'one debounced report');
	assert.equal(reports[0].body.source, 'ui');
	assert.equal(reports[0].body.open, true);
	assert.deepEqual([reports[0].body.w, reports[0].body.h], [480, 300]);
});

test('an agent request opens that scope at that size', async () => {
	const note = {
		scope: 'playlist:42',
		body_md: '# Hour',
		x: 10,
		y: 20,
		w: 300,
		h: 200,
		visible: true,
		rev: 2,
		updated_at: 't'
	};
	installFetch({
		pad: {
			open: true,
			scope: 'playlist:42',
			x: 10,
			y: 20,
			w: 500,
			h: 400,
			dark: false,
			reported_by_ui: true,
			updated_at: 't'
		},
		notes: { 'playlist:42': note }
	});
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.applySetNotesPadRequest();
	assert.equal(mod.padUi.open, true);
	assert.equal(mod.padUi.scope, 'playlist:42');
	assert.equal(mod.setNote.body, '# Hour');
	assert.deepEqual([mod.padUi.w, mod.padUi.h], [500, 400]);
});

test('a request for another scope never replaces a draft that could not be saved', async () => {
	installFetch({
		pad: {
			open: true,
			scope: 'playlist:9',
			x: null,
			y: null,
			w: null,
			h: null,
			dark: false,
			reported_by_ui: true,
			updated_at: 't'
		},
		notePutStatus: 500
	});
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.loadSetNote('scratch');
	mod.editSetNote('typed, not saved');
	await mod.applySetNotesPadRequest();
	assert.equal(mod.padUi.scope, 'scratch');
	assert.equal(mod.setNote.body, 'typed, not saved');
});

test('remote dark-paper on and off use the same persisted command path', async () => {
	const calls = installFetch({
		pad: {
			open: false,
			scope: 'scratch',
			x: null,
			y: null,
			w: null,
			h: null,
			dark: true,
			reported_by_ui: true,
			updated_at: 't'
		}
	});
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.applySetNotesPadRequest();
	assert.equal(mod.padUi.dark, true);
	assert.equal(mod.padUi.open, false);
	mod.setSetNotesDark(false);
	assert.equal(mod.padUi.dark, false);
	await sleep(300);
	assert.ok(calls.some((call) => call.path === '/api/v1/set-notes-pad' && call.method === 'PUT'));
});
