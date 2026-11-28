/**
 * #14914 (the maintainer, Fri 13 Nov 2026: "waveform previews should be generated once
 * then loaded from file just like the beat grids"): deck /anlz bodies are kept
 * across restarts and reused on the server's 304, never without it, so a
 * source switch or a changed file always paints fresh data. Each "launch" is
 * a fresh module instance sharing one kept store, as IndexedDB outlives a page.
 */
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const BASE = 'http://anlz-idb.test';
const ENTRY = 'tests/unit/fixtures/anlz-idb-cache-entry.ts';
const SID = 'c'.repeat(40);
const realFetch = globalThis.fetch;

afterEach(() => {
	globalThis.fetch = realFetch;
});

const anlz = (bpm, source = 'own') => ({
	stable_id: SID,
	points: 38400,
	beatgrid_source: source,
	waveform: {
		kind: 'mono',
		preview: { length: 0, low: [], mid: [], high: [] },
		detail: { length: 0, low: [], mid: [], high: [] }
	},
	beatgrid: { bpm, beat_count: 0, beats: [] },
	cues: [],
	phrases: [],
	local_waveform: null,
	vocals: { status: 'not_analyzed' }
});

/** A server whose /anlz answers `current()` under an ETag over its body, and 304s a matching If-None-Match. */
function fakeServer(current) {
	const log = [];
	globalThis.fetch = async (url, init = {}) => {
		const body = JSON.stringify(current());
		const etag = `"${body.length}-${current().beatgrid.bpm}-${current().beatgrid_source}"`;
		const sent = init.headers?.['If-None-Match'] ?? null;
		const status = sent === etag ? 304 : 200;
		log.push({ url: String(url), sent, status, cache: init.cache });
		if (status === 304) return new Response(null, { status, headers: { etag } });
		return new Response(body, { status, headers: { 'content-type': 'application/json', etag } });
	};
	return log;
}

async function launch(store) {
	const m = await loadTypeScriptModule(ENTRY, { viteApiBase: BASE });
	m.setAnlzPersistStore(store);
	return m;
}

const settle = () => new Promise((r) => setImmediate(r));

test('[if] a track loaded before a restart loads again after it [then] its waveform comes from the kept body on a 304 [else stop].', async () => {
	const first = await launch(null);
	const store = first.memoryAnlzPersistStore();
	first.setAnlzPersistStore(store);
	const log = fakeServer(() => anlz(124));
	assert.equal((await first.fetchAnlz(SID, 38400)).beatgrid.bpm, 124);
	await settle();
	const relaunched = await launch(store);
	const again = await relaunched.fetchAnlz(SID, 38400);
	assert.equal(again.beatgrid.bpm, 124);
	assert.deepEqual(
		log.map((l) => l.status),
		[200, 304],
		'the second launch transfers no /anlz body'
	);
	assert.notEqual(log[1].sent, null, 'the kept ETag is sent');
});

test('[if] the analysis source is switched [then] the next load fetches fresh data and never paints the kept lanes [else stop].', async () => {
	const m = await launch(null);
	const store = m.memoryAnlzPersistStore();
	m.setAnlzPersistStore(store);
	let source = 'rekordbox';
	const log = fakeServer(() => anlz(124, source));
	await m.fetchAnlz(SID, 38400);
	await settle();
	source = 'own';
	m.bumpAnlzFetchGeneration();
	const fresh = await m.fetchAnlz(SID, 38400);
	assert.equal(fresh.beatgrid_source, 'own');
	assert.equal(log.at(-1).status, 200);
	const recheck = await m.fetchAnlz(SID, 38400, true);
	assert.equal(log.at(-1).sent, null, 'an authoritative recheck never sends the kept ETag');
	assert.equal(recheck.beatgrid_source, 'own');
});

test('[if] the audio file s revision changes [then] the kept entry is not used and is replaced [else stop].', async () => {
	const m = await launch(null);
	const store = m.memoryAnlzPersistStore();
	m.setAnlzPersistStore(store);
	let bpm = 124;
	const log = fakeServer(() => anlz(bpm));
	await m.fetchAnlz(SID, 38400);
	await settle();
	bpm = 126;
	const relaunched = await launch(store);
	assert.equal((await relaunched.fetchAnlz(SID, 38400)).beatgrid.bpm, 126);
	await settle();
	const kept = await relaunched.readPersistedAnlz(store, relaunched.anlzPersistKey(SID, 38400));
	assert.equal(JSON.parse(kept.body).beatgrid.bpm, 126, 'the new body replaced the kept one');
	assert.equal(log.at(-1).status, 200);
});

test('[if] the kept bodies pass the byte cap [then] the least recently used entries are evicted [else stop].', async () => {
	const m = await launch(null);
	const store = m.memoryAnlzPersistStore();
	const body = 'x'.repeat(100);
	await m.persistAnlz(store, 'a', '"a"', body, 450);
	await m.persistAnlz(store, 'b', '"b"', body, 450);
	await m.touchPersistedAnlz(store, 'a');
	await m.persistAnlz(store, 'c', '"c"', body, 450);
	const kept = (await store.listMeta()).map((x) => x.key).sort();
	assert.deepEqual(kept, ['a', 'c'], 'b, the least recently used, went first');
	await m.persistAnlz(store, 'huge', '"h"', 'x'.repeat(1000), 450);
	assert.equal(await store.getMeta('huge'), undefined, 'a body larger than the cap is never kept');
	assert.deepEqual(
		m.anlzPersistEvictions(
			[
				{ key: 'old', bytes: 5, used: 1, etag: '' },
				{ key: 'new', bytes: 5, used: 2, etag: '' }
			],
			6
		),
		['old']
	);
});
