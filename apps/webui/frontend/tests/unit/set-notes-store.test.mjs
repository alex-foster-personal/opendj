/**
 * SETNOTE-11589: storage, retry, scope ownership and stale-revision recovery.
 *
 * [if] a set-note load or persistence boundary fails, or a stale PUT is rejected
 * [then] the draft stays retryable and explicit, [else stop].
 */
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'http://set-notes-store.test';
const ENTRY = 'src/lib/set-notes/store.svelte.ts';

function note(body, rev = 1) {
	return {
		scope: 'scratch',
		body_md: body,
		x: null,
		y: null,
		w: null,
		h: null,
		visible: true,
		rev,
		updated_at: '2026-11-21T10:00:00Z'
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

afterEach(async () => {
	await new Promise((resolve) => setTimeout(resolve, 300));
	delete globalThis.window;
	delete globalThis.fetch;
});

test('a failed GET stays unloaded and a later retry can load the note', async () => {
	installWindow(storageFrom());
	let gets = 0;
	globalThis.fetch = async () => {
		gets += 1;
		return gets === 1 ? json(500, { detail: 'temporary failure' }) : json(200, note('retried', 2));
	};
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });

	assert.equal(await mod.loadSetNote('scratch'), false);
	assert.equal(mod.setNote.loadedScope, null);
	assert.equal(mod.setNote.rev, 0);
	assert.equal(mod.setNote.body, '');
	assert.match(mod.setNote.error, /Could not load note/);
	assert.equal(await mod.loadSetNote('scratch'), true);
	assert.equal(mod.setNote.loadedScope, 'scratch');
	assert.equal(mod.setNote.body, 'retried');
	assert.equal(gets, 2);
});

test('storage exceptions and corrupt JSON become visible persistence errors', async () => {
	const storage = {
		getItem() {
			throw new Error('storage denied');
		},
		setItem() {
			throw new Error('storage denied');
		},
		removeItem() {
			throw new Error('storage denied');
		}
	};
	installWindow(storage);
	globalThis.fetch = async () => json(404, { detail: 'not found' });
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	assert.match(mod.setNote.persistenceError.operation, /storage|read-ui/);
	await mod.loadSetNote('scratch');
	mod.editSetNote('draft');
	mod.persistSetNoteDraft();
	// editSetNote armed the 600 ms autosave; a timer that outlives this test PUTs 'draft'
	// through the next test's fetch and counts there (#16882).
	await mod.flushSetNote();
	assert.match(mod.setNote.persistenceError.message, /storage denied/);
	await assert.rejects(
		mod.applySetNotesPadCommand({ type: 'set-notes-pad-open', open: true }),
		/ could not be persisted/
	);

	installWindow(
		storageFrom([['opendj.set-notes.draft', '{"scope":null,"body":1,"savedAtMs":null}']])
	);
	globalThis.fetch = async () => json(404, { detail: 'not found' });
	const corrupt = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await corrupt.loadSetNote('scratch');
	assert.equal(corrupt.setNote.persistenceError.operation, 'read-draft');
});

test('a stale PUT keeps the server text and local text separate without retrying', async () => {
	installWindow(storageFrom());
	let puts = 0;
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		if (new URL(request.url).pathname === '/api/v1/set-notes-pad') return json(200, {});
		if (request.method === 'GET')
			return puts === 0 ? json(200, note('server one', 1)) : json(200, note('server two', 2));
		puts += 1;
		return json(409, { detail: { error: 'stale_rev', current_rev: 2 } });
	};
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.loadSetNote('scratch');
	mod.editSetNote('my local text');
	await assert.rejects(mod.flushPendingNote(), /explicit recovery|conflict/i);

	assert.equal(puts, 1);
	assert.equal(mod.setNote.body, 'server two');
	assert.equal(mod.setNote.recovery.body, 'my local text');
	assert.equal(mod.setNote.dirty, false);
	await mod.flushPendingNote().catch(() => undefined);
	assert.equal(puts, 1, 'flush does not silently retry a conflict');
	mod.useSetNoteRecovery();
	assert.equal(mod.setNote.body, 'my local text');
	assert.equal(mod.setNote.dirty, true);
	await mod.flushSetNote();
});

test('a failed conflict reload stays unloaded and a retry restores recovery safely', async () => {
	installWindow(storageFrom());
	let gets = 0;
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		if (request.method === 'PUT')
			return json(409, { detail: { error: 'stale_rev', current_rev: 2 } });
		gets += 1;
		if (gets === 1) return json(200, note('server one', 1));
		if (gets === 2) return json(503, { detail: 'reload unavailable' });
		return json(200, note('server two', 2));
	};
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.loadSetNote('scratch');
	mod.editSetNote('local draft');
	await assert.rejects(mod.flushPendingNote(), /reading it failed/);
	assert.equal(mod.setNote.loadedScope, null);
	assert.equal(mod.setNote.recovery.body, 'local draft');
	assert.equal(await mod.loadSetNote('scratch'), true);
	assert.equal(mod.setNote.loadedScope, 'scratch');
	assert.equal(mod.setNote.body, 'server two');
	assert.equal(mod.setNote.recovery.body, 'local draft');
	assert.equal(mod.setNote.recovery.serverBody, 'server two');
	mod.discardSetNoteRecovery();
	assert.equal(mod.setNote.body, 'server two');
	assert.equal(mod.setNote.recovery, null);
});

test('discarding a restored conflict draft uses the GET server copy, not the cached one', async () => {
	installWindow(
		storageFrom([
			[
				'opendj.set-notes.draft',
				JSON.stringify({
					version: 2,
					kind: 'recovery',
					scope: 'scratch',
					body: 'my local text',
					rejectedBody: 'my local text',
					baseRev: 4,
					serverBody: 'older cached server copy',
					savedAtMs: Date.now()
				})
			]
		])
	);
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		if (request.method === 'GET') return json(200, note('authoritative server body', 5));
		return json(200, {});
	};
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	assert.equal(await mod.loadSetNote('scratch'), true);
	assert.equal(mod.setNote.rev, 5);
	assert.equal(mod.setNote.body, 'authoritative server body');
	assert.equal(mod.setNote.recovery.body, 'my local text');
	assert.equal(mod.setNote.recovery.serverBody, 'authoritative server body');
	mod.discardSetNoteRecovery();
	assert.equal(mod.setNote.body, 'authoritative server body');
	assert.equal(mod.setNote.rev, 5);
	assert.equal(mod.setNote.dirty, false);
	assert.equal(mod.setNote.recovery, null);
});

test('edits made during recovery remain the draft and discard restores the server copy', async () => {
	installWindow(storageFrom());
	let puts = 0;
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		if (request.method === 'PUT') {
			puts += 1;
			return json(409, { detail: { error: 'stale_rev', current_rev: 2 } });
		}
		return json(200, puts === 0 ? note('server one', 1) : note('server two', 2));
	};
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.loadSetNote('scratch');
	mod.editSetNote('draft one');
	await assert.rejects(mod.flushPendingNote(), /explicit recovery/);
	mod.editSetNote('draft edited while deciding');
	assert.equal(mod.setNote.recovery.body, 'draft edited while deciding');
	mod.discardSetNoteRecovery();
	assert.equal(mod.setNote.body, 'server two');
	assert.equal(mod.setNote.dirty, false);
});

test('flush drains an edit made while the previous revision is in flight', async () => {
	installWindow(storageFrom());
	let resolvePut;
	let puts = 0;
	globalThis.fetch = async (input, init) => {
		const request = input instanceof Request ? input : new Request(input, init);
		if (request.method === 'GET') return json(200, note('server', 1));
		puts += 1;
		const body = await request.json();
		if (puts === 1) {
			await new Promise((resolve) => (resolvePut = () => resolve()));
		}
		return json(200, note(body.body_md, body.base_rev + 1));
	};
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.loadSetNote('scratch');
	mod.editSetNote('first');
	const flushing = mod.flushPendingNote();
	while (resolvePut === undefined) await new Promise((resolve) => setTimeout(resolve, 1));
	mod.editSetNote('second');
	resolvePut();
	await flushing;
	assert.equal(puts, 2);
	assert.equal(mod.setNote.body, 'second');
	assert.equal(mod.setNote.dirty, false);
});

test('a repeated command retries persistence even when its value already matches', async () => {
	const storage = storageFrom();
	installWindow(storage);
	globalThis.fetch = async () => json(200, {});
	const mod = await loadTypeScriptModule(ENTRY, { viteApiBase: API_BASE });
	await mod.applySetNotesPadCommand({ type: 'set-notes-pad-open', open: true });
	storage.setItem = () => {
		throw new Error('storage denied');
	};
	await assert.rejects(
		mod.applySetNotesPadCommand({ type: 'set-notes-pad-open', open: true }),
		/ could not be persisted/
	);
});
