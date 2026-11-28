/**
 * #14911 (the maintainer, Fri 13 Nov 2026: "UX smoothing required around waveform
 * loading"): on a Rust deck the waveform, title and key are drawn from the
 * stored analysis as soon as /anlz and the track read land, not after the
 * native engine has decoded. Play stays refused until the engine answers, a
 * superseded load never paints, and the deck carries every key field.
 * Drives the real loadRustDeck against a fake server and engine client.
 */
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const BASE = 'http://rust-load.test';
const SID_A = 'a'.repeat(40);
const SID_B = 'b'.repeat(40);
const realFetch = globalThis.fetch;

afterEach(() => {
	globalThis.fetch = realFetch;
});

function deferred() {
	let resolve;
	const promise = new Promise((r) => (resolve = r));
	return { promise, resolve };
}

const json = (body, status = 200) =>
	new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

const trackOut = (sid, over = {}) => ({
	stable_id: sid,
	title: `Track ${sid[0]}`,
	artist: 'Lumen Fields',
	bpm: 124,
	key: '8A',
	key_guess: null,
	key_source: 'own',
	duration_ms: 200_000,
	file_path: `/music/${sid[0]}.flac`,
	has_rb_mapping: false,
	rating: null,
	...over
});

const anlzOut = (sid, bpm) => ({
	stable_id: sid,
	points: 38400,
	waveform: {
		kind: 'mono',
		preview: { length: 0, low: [], mid: [], high: [] },
		detail: { length: 0, low: [], mid: [], high: [] }
	},
	beatgrid: {
		bpm,
		beat_count: 2,
		beats: [
			{ time_ms: 0, beat: 1, bpm },
			{ time_ms: 500, beat: 2, bpm }
		]
	},
	cues: [],
	phrases: [],
	local_waveform: null,
	vocals: { status: 'not_analyzed' }
});

/** A fake server: every route answers at once except those a test holds open. */
function fakeServer(held = {}) {
	const seen = [];
	globalThis.fetch = async (input, init) => {
		const url = new URL(typeof input === 'string' ? input : input.url);
		const method = init?.method ?? (typeof input === 'string' ? 'GET' : input.method);
		seen.push(`${method} ${url.pathname}`);
		const sid = /\/tracks\/([a-z0-9]+)/.exec(url.pathname)?.[1];
		const hold = held[`${method} ${url.pathname}`];
		if (hold !== undefined) await hold.promise;
		if (url.pathname === '/api/v1/audio-engine/load')
			return json({ path: `/music/${JSON.parse(init.body).stable_id[0]}.flac` });
		if (url.pathname.endsWith('/anlz')) return json(anlzOut(sid, sid === SID_A ? 124 : 130));
		if (url.pathname.endsWith('/hot-cues')) return json([]);
		if (url.pathname.startsWith('/api/v1/auto-gain/')) return json({ detail: 'none' }, 404);
		if (sid !== undefined) return json(trackOut(sid));
		return json({ detail: 'not faked' }, 404);
	};
	return seen;
}

async function rustPage() {
	const m = await loadTypeScriptModule('tests/unit/fixtures/rust-mode-entry.ts', {
		viteApiBase: BASE
	});
	const sent = [];
	m.installRustEngineClientForTest({
		connected: true,
		notBuilt: [],
		send: async (cmd) => void sent.push(cmd)
	});
	return { m, sent };
}

const ticks = async (n = 5) => {
	for (let i = 0; i < n; i += 1) await new Promise((r) => setImmediate(r));
};

test('[if] /anlz resolves well before the Rust engine answers the load [then] the deck has it at once and play is refused [else stop].', async () => {
	const { m } = await rustPage();
	const engine = deferred();
	fakeServer({ 'POST /api/v1/audio-engine/load': engine });
	const load = m.loadRustDeck(1, SID_A);
	await ticks();
	const st = m.deckStates[1];
	assert.equal(st.stable_id, SID_A, 'the deck names its new track before the engine answers');
	assert.equal(st.title, 'Track a');
	assert.notEqual(st.anlz, null, 'the waveform is on the deck before the engine answers');
	assert.equal(st.bpm, 124);
	await assert.rejects(
		m.executeRustCommand({ type: 'play', deck: 1, playing: true }),
		/still loading in the Rust engine/
	);
	engine.resolve();
	await load;
	assert.equal(st.stable_id, SID_A);
});

test('[if] a newer load starts before the engine answers the first [then] the first load s anlz and title never paint [else stop].', async () => {
	const { m } = await rustPage();
	const engineA = deferred();
	const readA = deferred();
	fakeServer({
		'POST /api/v1/audio-engine/load': engineA,
		[`GET /api/v1/tracks/${SID_A}/anlz`]: readA
	});
	const loadA = m.loadRustDeck(1, SID_A);
	await ticks();
	const loadB = m.loadRustDeck(1, SID_B);
	readA.resolve();
	await ticks();
	const st = m.deckStates[1];
	assert.equal(st.title, 'Track b', 'only the newest load paints');
	assert.equal(st.bpm, 130);
	engineA.resolve();
	await Promise.allSettled([loadA, loadB]);
	assert.equal(st.stable_id, SID_B, 'the older load s late answer does not paint over the newer');
	assert.equal(st.title, 'Track b');
	assert.equal(st.bpm, 130);
});

test('[if] a guess-only track loads on a Rust deck [then] the deck has key null and key_guess set, with its source [else stop].', async () => {
	const { m } = await rustPage();
	fakeServer();
	const seen = globalThis.fetch;
	globalThis.fetch = async (input, init) => {
		const res = await seen(input, init);
		const url = new URL(typeof input === 'string' ? input : input.url);
		if (url.pathname === `/api/v1/tracks/${SID_A}`)
			return json(trackOut(SID_A, { key: null, key_guess: '8A', key_source: 'guess' }));
		return res;
	};
	m.deckStates[1].key_guess = '3B';
	m.deckStates[1].key_source = 'own';
	await m.loadRustDeck(1, SID_A);
	const st = m.deckStates[1];
	assert.equal(st.key, null);
	assert.equal(st.key_guess, '8A');
	assert.equal(st.key_source, 'guess');
});

test('[if] the Rust engine refuses the load after the early paint [then] the deck shows its earlier track again [else stop].', async () => {
	const { m } = await rustPage();
	fakeServer();
	await m.loadRustDeck(1, SID_A);
	const engine = deferred();
	globalThis.fetch = (() => {
		const inner = globalThis.fetch;
		return async (input, init) => {
			const url = new URL(typeof input === 'string' ? input : input.url);
			if (url.pathname === '/api/v1/audio-engine/load') {
				await engine.promise;
				return json({ error: 'DECODE_FAILED', message: 'bad file' }, 422);
			}
			return inner(input, init);
		};
	})();
	const load = m.loadRustDeck(1, SID_B);
	await ticks();
	assert.equal(m.deckStates[1].title, 'Track b', 'painted early');
	engine.resolve();
	await assert.rejects(load, /DECODE_FAILED/);
	assert.equal(m.deckStates[1].stable_id, SID_A);
	assert.equal(m.deckStates[1].title, 'Track a');
	assert.equal(m.deckStates[1].bpm, 124);
});
