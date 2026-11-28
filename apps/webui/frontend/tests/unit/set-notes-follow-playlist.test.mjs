/**
 * SETNOTE-6340h (#15746): the Set notes pad follows the open playlist, unless pinned to Scratch.
 *
 * [if] the pad is on Scratch and playlist P opens [then] the scope becomes playlist:P and the
 * editor shows P's note, or an empty draft when P has none.
 * [if] Pin to Scratch is on [then] opening P leaves the scope on scratch, and the pin survives a reload.
 * [if] the user picks a scope by hand and no playlist change happens [then] the hand pick stays.
 */
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'http://set-notes-follow.test';
const ENTRY = 'src/lib/set-notes/store.svelte.ts';
const UI_KEY = 'opendj.set-notes.ui';

function note(scope, body, rev = 1) {
	return {
		scope,
		body_md: body,
		x: null,
		y: null,
		w: null,
		h: null,
		visible: true,
		rev,
		updated_at: '2026-11-24T10:00:00Z'
	};
}

function json(status, body) {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json' }
	});
}

function installWindow(storage) {
	globalThis.window = { localStorage: storage, addEventListener() {}, removeEventListener() {} };
}

function storageFrom(entries = []) {
	const items = new Map(entries);
	return {
		items,
		getItem: (key) => (items.has(key) ? items.get(key) : null),
		setItem: (key, value) => items.set(key, String(value)),
		removeItem: (key) => items.delete(key)
	};
}

/** A note server over `notes` (scope -> body); unsaved scopes answer 404. Logs every call. */
function serveNotes(notes, calls = [], putStatus = () => 200) {
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		const path = decodeURIComponent(new URL(request.url).pathname);
		calls.push(`${request.method} ${path}`);
		if (path === '/api/v1/set-notes-pad') return json(200, {});
		const scope = path.replace('/api/v1/set-notes/', '');
		if (request.method === 'GET') {
			return scope in notes ? json(200, note(scope, notes[scope])) : json(404, { detail: 'none' });
		}
		const status = putStatus();
		if (status !== 200) return json(status, { detail: 'save failed' });
		const body = await request.json();
		notes[scope] = body.body_md;
		return json(200, note(scope, body.body_md, body.base_rev + 1));
	};
	return calls;
}

const load = () => loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
const playlist = (id) => ({ kind: 'playlist', id });

afterEach(async () => {
	await new Promise((resolve) => setTimeout(resolve, 300));
	delete globalThis.window;
	delete globalThis.fetch;
});

test('the open playlist pref maps to the scope rule input', async () => {
	installWindow(storageFrom());
	serveNotes({});
	const mod = await load();
	assert.equal(mod.openedFromLastPlaylist(null), null, '[if] nothing open [then] no playlist');
	assert.equal(
		mod.openedFromLastPlaylist({ playlist_id: 'all', name: 'All', kind: 'all_tracks' }),
		null,
		'[if] All Tracks is open [then] no playlist'
	);
	assert.deepEqual(
		mod.openedFromLastPlaylist({ playlist_id: 'P1', name: 'One', kind: 'playlist' }),
		playlist('P1'),
		'[if] playlist P1 is open [then] the rule sees P1'
	);
});

test('opening a playlist moves the pad from Scratch to its note', async () => {
	const storage = storageFrom();
	installWindow(storage);
	serveNotes({ scratch: 'scratch text', 'playlist:P1': 'P1 text' });
	const mod = await load();
	await mod.loadSetNote('scratch');

	assert.equal(await mod.followOpenedPlaylist(playlist('P1')), true);
	assert.equal(mod.padUi.scope, 'playlist:P1', '[if] P1 opens [then] the scope is playlist:P1');
	assert.equal(mod.setNote.body, 'P1 text', "[if] P1 opens [then] the editor shows P1's note");
	assert.equal(mod.padUi.followed, 'playlist:P1');
	assert.equal(JSON.parse(storage.items.get(UI_KEY)).scope, 'playlist:P1');
});

test('a playlist with no saved note opens as an empty draft, not Scratch text', async () => {
	installWindow(storageFrom());
	const calls = serveNotes({ scratch: 'scratch text' });
	const mod = await load();
	await mod.loadSetNote('scratch');
	assert.equal(mod.setNote.body, 'scratch text');

	assert.equal(await mod.followOpenedPlaylist(playlist('P2')), true);
	assert.equal(mod.padUi.scope, 'playlist:P2');
	assert.equal(mod.setNote.body, '', '[if] P2 has no note [then] the editor is an empty draft');
	assert.equal(mod.setNote.rev, 0, '[if] P2 has no note [then] the draft is at rev 0');
	assert.ok(
		!calls.some((c) => c.startsWith('PUT /api/v1/set-notes/')),
		'[if] P2 opens [then] nothing is written until an edit'
	);
});

test('Pin to Scratch keeps the pad on Scratch and survives a reload', async () => {
	const storage = storageFrom();
	installWindow(storage);
	const calls = serveNotes({ scratch: 'scratch text', 'playlist:P1': 'P1 text' });
	const mod = await load();
	await mod.loadSetNote('scratch');

	assert.equal(await mod.setPinnedScratch(true), true);
	assert.equal(await mod.followOpenedPlaylist(playlist('P1')), true);
	assert.equal(
		mod.padUi.scope,
		'scratch',
		'[if] pinned and P1 opens [then] the scope stays scratch'
	);
	assert.ok(
		!calls.includes('GET /api/v1/set-notes/playlist:P1'),
		'[if] pinned [then] P1 is never read'
	);

	installWindow(storage);
	serveNotes({ scratch: 'scratch text' });
	const reloaded = await load();
	assert.equal(reloaded.padUi.pinnedScratch, true, '[if] the page reloads [then] the pin is kept');
	await reloaded.loadSetNote(reloaded.padUi.scope);
	assert.equal(await reloaded.followOpenedPlaylist(playlist('P3')), true);
	assert.equal(
		reloaded.padUi.scope,
		'scratch',
		'[if] pinned after reload [then] P3 does not move it'
	);
});

test('pinning while on a playlist note moves the pad to Scratch', async () => {
	installWindow(storageFrom());
	serveNotes({ scratch: 'scratch text', 'playlist:P1': 'P1 text' });
	const mod = await load();
	await mod.loadSetNote('playlist:P1');

	assert.equal(await mod.setPinnedScratch(true), true);
	assert.equal(mod.padUi.scope, 'scratch', '[if] pinned on P1 [then] the pad shows Scratch');
	assert.equal(mod.setNote.body, 'scratch text');
	assert.equal(await mod.setPinnedScratch(false), true);
	assert.equal(mod.padUi.scope, 'scratch', '[if] unpinned [then] the pad stays put');
});

test('a hand-picked scope stays until another playlist opens, across a reload', async () => {
	const storage = storageFrom();
	installWindow(storage);
	const notes = { 'playlist:P1': 'P1 text', 'playlist:Q': 'Q text', 'playlist:P2': 'P2 text' };
	serveNotes(notes);
	const mod = await load();
	await mod.followOpenedPlaylist(playlist('P1'));
	assert.equal(await mod.loadSetNote('playlist:Q'), true);

	assert.equal(await mod.followOpenedPlaylist(playlist('P1')), true);
	assert.equal(
		mod.padUi.scope,
		'playlist:Q',
		'[if] the same playlist re-reports [then] the hand pick stays'
	);

	installWindow(storage);
	serveNotes(notes);
	const reloaded = await load();
	await reloaded.loadSetNote(reloaded.padUi.scope);
	assert.equal(await reloaded.followOpenedPlaylist(playlist('P1')), true);
	assert.equal(
		reloaded.padUi.scope,
		'playlist:Q',
		'[if] reloaded with P1 still open [then] the hand pick stays'
	);

	assert.equal(await reloaded.followOpenedPlaylist(playlist('P2')), true);
	assert.equal(reloaded.padUi.scope, 'playlist:P2', '[if] P2 opens [then] the pad follows again');
	assert.equal(reloaded.setNote.body, 'P2 text');
});

test('an unsaved draft that cannot be saved blocks the follow until the save recovers', async () => {
	installWindow(storageFrom());
	let putOk = false;
	serveNotes({ scratch: 'scratch text', 'playlist:P1': 'P1 text' }, [], () => (putOk ? 200 : 500));
	const mod = await load();
	await mod.loadSetNote('scratch');
	mod.editSetNote('unsaved scratch');

	assert.equal(await mod.followOpenedPlaylist(playlist('P1')), false);
	assert.equal(
		mod.padUi.scope,
		'scratch',
		'[if] the draft cannot be saved [then] the pad does not move'
	);
	assert.equal(
		mod.setNote.body,
		'unsaved scratch',
		'[if] the follow is refused [then] the draft is kept'
	);
	assert.equal(mod.padUi.followed, null, '[if] the follow is refused [then] it is retried later');

	putOk = true;
	mod.setNote.error = null;
	assert.equal(await mod.followOpenedPlaylist(playlist('P1')), true);
	assert.equal(
		mod.padUi.scope,
		'playlist:P1',
		'[if] the save recovers [then] the next call follows'
	);
});

for (const [label, saved] of [
	['pinnedScratch "yes"', { pinnedScratch: 'yes' }],
	['followed ""', { followed: '' }],
	['followed 5', { followed: 5 }]
]) {
	test(`corrupt saved pad state (${label}) falls back to defaults visibly`, async () => {
		installWindow(storageFrom([[UI_KEY, JSON.stringify({ scope: 'playlist:P1', ...saved })]]));
		serveNotes({});
		const mod = await load();
		assert.equal(mod.padUi.scope, 'scratch', `[if] ${label} is saved [then] the defaults load`);
		assert.equal(mod.padUi.pinnedScratch, false);
		assert.equal(mod.padUi.followed, null);
		assert.equal(mod.setNote.persistenceError.operation, 'read-ui');
	});
}
