/**
 * OJ-16239: the open Set notes pad shows a note OJ (or any agent) just wrote.
 *
 * [if] an outside write to the shown scope does not reach the pad, or overwrites the owner's
 * unsaved typing, or a write to another scope reloads it [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'http://set-notes.test';
const ENTRY = 'tests/unit/fixtures/set-notes-quit-entry.ts';

function note(body, rev) {
	return {
		scope: 'scratch',
		body_md: body,
		rev,
		updated_at: '2026-11-18T18:00:00Z',
		x: null,
		y: null,
		w: null,
		h: null,
		visible: true
	};
}

let server;
let gets;

beforeEach(() => {
	const items = new Map();
	globalThis.window = {
		localStorage: {
			getItem: (k) => (items.has(k) ? items.get(k) : null),
			setItem: (k, v) => items.set(k, String(v)),
			removeItem: (k) => items.delete(k)
		},
		addEventListener() {},
		removeEventListener() {}
	};
	server = note('before', 1);
	gets = 0;
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		if (!new URL(request.url).pathname.startsWith('/api/v1/set-notes/'))
			return new Response(null, { status: 204 });
		if (request.method === 'GET') gets += 1;
		return new Response(JSON.stringify(server), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
});

test('a note OJ wrote to the shown scope replaces the pad text', async () => {
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.loadSetNote('scratch');
	assert.equal(mod.setNote.body, 'before');
	server = note('OJ wrote this', 2);
	await mod.reloadSetNoteIfClean(['scratch']);
	assert.equal(mod.setNote.body, 'OJ wrote this');
	assert.equal(mod.setNote.rev, 2);
	assert.equal(mod.setNote.dirty, false);
});

test('unsaved typing is never replaced by an outside write', async () => {
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.loadSetNote('scratch');
	mod.editSetNote('owner typing');
	server = note('OJ wrote this', 2);
	await mod.reloadSetNoteIfClean(['scratch']);
	assert.equal(mod.setNote.body, 'owner typing');
});

test('a write to another scope does not reload the pad', async () => {
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.loadSetNote('scratch');
	const before = gets;
	await mod.reloadSetNoteIfClean(['playlist:abc']);
	assert.equal(gets, before);
});
