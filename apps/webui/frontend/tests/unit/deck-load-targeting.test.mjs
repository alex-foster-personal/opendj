// Mon 5 Oct 2026, silver preview: all four decks held the same song.
// Performance samples showed one tab holding four DIFFERENT stable_ids on its
// four decks, each a separate library copy of one recording, loaded one
// AutoPlay handoff at a time. No path copied
// one id onto another deck: AutoPlay kept picking the most compatible next
// row, and another copy of the same song is always the most compatible row.
//
// requirement: PLAY-16
// [if] the next compatible row is another copy of the playing track [then] AutoPlay picks a different recording
// [if] only a copy of an on-deck recording is left [then] AutoPlay picks nothing
// [if] a deep link or snapshot names four distinct stable_ids [then] each deck loads exactly its own id
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let chain;
let autoPlay;
let session;

before(async () => {
	chain = await loadTypeScriptModule('src/lib/rb/auto-play-chain.ts');
	autoPlay = await loadTypeScriptModule('src/lib/rb/auto-play.ts');
	({ session } = await loadTypeScriptModule(
		'tests/unit/fixtures/performance-session-restore-entry.ts'
	));
});

// ---------------------------------------------------------------- AutoPlay

function row(stable_id, title, artist = 'Orvane,Telsey Moor', key = '8A', bpm = 124) {
	return { stable_id, key, bpm, file_exists: true, title, artist };
}

/** The silver library's shape: copies of one song sit next to each other. */
function duplicateCopiesLibrary() {
	return [
		row('aaaa0001', 'Velvet Quarry - Lantern Remix', 'Orvane,Telsey Moor,Lantern'),
		row('aaaa0002', '6 - Velvet Quarry - Lantern Remix', 'Orvane,Telsey Moor,Lantern'),
		row('aaaa0003', 'Velvet Quarry - Lantern Remix', 'Orvane,Telsey Moor,Lantern'),
		row('aaaa0004', '6 - Velvet Quarry - Lantern Remix', 'Orvane,Telsey Moor,Lantern'),
		row('bbbb0001', 'Velvet Quarry'),
		row('cccc0001', 'Quiet Harbour', 'Someone Else')
	];
}

function pickInput(playlist, extra = {}) {
	return {
		playlist,
		current_stable_id: 'aaaa0001',
		current_key: '8A',
		current_bpm: 124,
		exclude_ids: new Set(['aaaa0001']),
		played_ids: new Set(),
		enforce_play_order: false,
		min_tempo_ratio: 0.92,
		max_tempo_ratio: 1.08,
		...extra
	};
}

describe('PLAY-16 AutoPlay never repeats a recording', () => {
	test('song identity strips track-number and Camelot prefixes but keeps the remix', () => {
		const id = chain.autoPlaySongIdentity;
		assert.equal(
			id('6 - Velvet Quarry - Lantern Remix', 'Orvane,Telsey Moor'),
			id('Velvet Quarry - Lantern Remix', 'Orvane')
		);
		assert.equal(id('9A - 7 - Velvet Quarry', 'Orvane feat. X'), id('Velvet Quarry', 'orvane'));
		assert.notEqual(id('Velvet Quarry', 'Orvane'), id('Velvet Quarry - Lantern Remix', 'Orvane'));
		assert.notEqual(id('Velvet Quarry', 'Orvane'), id('Velvet Quarry', 'Someone Else'));
		assert.equal(id(null, 'Orvane'), null);
		assert.equal(id('  ', 'Orvane'), null);
	});

	test('the smart pick skips every copy of the playing track', () => {
		assert.equal(chain.pickNextStableId(pickInput(duplicateCopiesLibrary())), 'bbbb0001');
	});

	test('maximize_reach skips copies too', () => {
		const pick = chain.pickNextStableId(
			pickInput(duplicateCopiesLibrary(), { maximize_reach: true })
		);
		assert.ok(pick === 'bbbb0001' || pick === 'cccc0001', `picked ${pick}`);
	});

	test('a copy of a recording on another deck is skipped even when the playlist lacks that deck row', () => {
		const playlist = duplicateCopiesLibrary().slice(1);
		const deckOnly = new Set([
			chain.autoPlaySongIdentity('Velvet Quarry - Lantern Remix', 'Orvane')
		]);
		const pick = chain.pickNextStableId(
			pickInput(playlist, {
				current_stable_id: 'not-in-feed',
				exclude_ids: new Set(),
				exclude_identities: deckOnly
			})
		);
		assert.equal(pick, 'bbbb0001');
	});

	test('the charted chain never plans the same recording twice', () => {
		const order = chain.simulateAutoPlayChain({
			playlist: duplicateCopiesLibrary(),
			start_stable_id: 'aaaa0001',
			enforce_play_order: false,
			maximize_reach: false,
			min_tempo_ratio: 0.92,
			max_tempo_ratio: 1.08
		});
		const identities = order.map((sid) => {
			const r = duplicateCopiesLibrary().find((x) => x.stable_id === sid);
			return chain.autoPlaySongIdentity(r.title, r.artist);
		});
		assert.equal(
			new Set(identities).size,
			identities.length,
			`chain repeats a recording: ${order}`
		);
	});

	test('the last-resort fallback picks nothing rather than a copy', () => {
		const playlist = duplicateCopiesLibrary().slice(0, 4);
		assert.equal(autoPlay.pickNextStableId(pickInput(playlist)), null);
	});

	test('mutation control: untitled copies (no identity) are still picked, so the fixture bites', () => {
		const untitled = duplicateCopiesLibrary().map((r) => ({ ...r, title: null }));
		assert.equal(chain.pickNextStableId(pickInput(untitled)), 'aaaa0002');
	});
});

// ------------------------------------------------- restore deck targeting

const SIDS = { 1: 'sid-one', 2: 'sid-two', 3: 'sid-three', 4: 'sid-four' };

function emptyState() {
	const channel = {
		trim: 0.5,
		eq_high: 0.5,
		eq_mid: 0.5,
		eq_low: 0.5,
		filter: 0.5,
		fader: 1,
		assign: 'THRU'
	};
	const deck = {
		stable_id: null,
		playing: false,
		position_ms: 0,
		pitch: 1,
		pitch_range: 10,
		quantize_enabled: true,
		beat_sync_enabled: false,
		master_tempo_enabled: true,
		key_sync_enabled: false,
		stems: { available_controls: [], controls: {} }
	};
	return {
		browser: { active_playlist: null },
		mixer: {
			crossfader: 0.5,
			master: 0.5,
			channels: { 1: channel, 2: channel, 3: channel, 4: channel }
		},
		decks: { 1: { ...deck }, 2: { ...deck }, 3: { ...deck }, 4: { ...deck } }
	};
}

/** Every load names its own deck's id, and no id lands on two decks. */
function assertOneSidPerDeck(loads, expected) {
	const byDeck = {};
	for (const load of loads) {
		assert.equal(byDeck[load.deck], undefined, `deck ${load.deck} loaded twice`);
		byDeck[load.deck] = load.stable_id;
	}
	assert.deepEqual(byDeck, expected);
	assert.equal(
		new Set(Object.values(byDeck)).size,
		Object.keys(byDeck).length,
		'one id on two decks'
	);
}

async function restoreLoads(search) {
	globalThis.window = {};
	const loads = [];
	try {
		const dispose = session.installPerformanceSessionRestore({
			location: { pathname: '/performance', search, href: `http://127.0.0.1/performance${search}` },
			storage: { getItem: () => null, setItem: () => {} },
			replaceState: () => {},
			dispatch: async (command) => {
				if (command.type === 'load')
					loads.push({ deck: command.deck, stable_id: command.stable_id });
				return emptyState();
			},
			query: () => emptyState(),
			document: { hidden: false, addEventListener: () => {}, removeEventListener: () => {} },
			window: { addEventListener: () => {}, removeEventListener: () => {} },
			setInterval: () => 1,
			clearInterval: () => {},
			commandSession: () => null
		});
		for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setImmediate(resolve));
		dispose();
	} finally {
		delete globalThis.window;
	}
	return loads;
}

describe('PLAY-16 restore loads each deck with its own id', () => {
	test('four distinct URL ids in, four distinct decks out', async () => {
		const loads = await restoreLoads(`?d1=${SIDS[1]}&d2=${SIDS[2]}&d3=${SIDS[3]}&d4=${SIDS[4]}`);
		assertOneSidPerDeck(loads, SIDS);
	});

	test('URL order does not move an id to another deck', async () => {
		const loads = await restoreLoads(`?d4=${SIDS[4]}&d2=${SIDS[2]}&d3=${SIDS[3]}&d1=${SIDS[1]}`);
		assertOneSidPerDeck(loads, SIDS);
	});

	test('mutation control: the guard rejects one id written to every deck', () => {
		const copied = [1, 2, 3, 4].map((deck) => ({ deck, stable_id: SIDS[1] }));
		assert.throws(() => assertOneSidPerDeck(copied, SIDS));
	});
});
