/**
 * AUTOPLAY-16274: Auto DJ started from a Set plays exactly that Set's entries,
 * in the Set's order, and stops at its end, whatever the library pane shows.
 */
import assert from 'node:assert/strict';
import { before, beforeEach, describe, it } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let feed;
let rowsForSet;
let start;

const row = (stable_id, key = '8A', bpm = 124) => ({
	stable_id,
	key,
	bpm,
	file_exists: true,
	title: stable_id,
	artist: null
});

// The playlist holds five tracks; the Set holds three of them, in another order.
const PLAYLIST = [row('t1'), row('t2'), row('t3', '2B', 90), row('t4'), row('t5')];
const SET = {
	id: 7,
	playlist_id: 'pl-1',
	name: 'Warm up',
	entries: [
		{ stable_id: 't4', position: 0 },
		{ stable_id: 't1', position: 1 },
		{ stable_id: 't3', position: 2 }
	]
};

before(async () => {
	feed = await loadTypeScriptModule('src/lib/rb/auto-play.ts');
	rowsForSet = await loadTypeScriptModule('src/lib/rb/autoplay-set-source.ts');
});

beforeEach(() => {
	feed.clearAutoPlaySetSource();
	feed.setAutoPlayTrackFeed('pl-1', PLAYLIST);
});

function pickAfter(current, played) {
	return feed.pickNextStableId({
		playlist: feed.getAutoPlayPlaylist(),
		current_stable_id: current,
		current_key: '8A',
		current_bpm: 124,
		exclude_ids: new Set(),
		played_ids: new Set(played),
		min_tempo_ratio: 0.92,
		max_tempo_ratio: 1.08,
		enforce_play_order: feed.autoPlayEnforcesOrder({ auto_play_enforce_order: false }),
		maximize_reach: false
	});
}

describe('Auto DJ plays a Set', () => {
	it('[if] a Set is installed [then] the feed is exactly its entries in the Set order, [else stop].', () => {
		feed.installAutoPlaySetSource(SET, rowsForSet.autoPlayRowsForSet(SET, PLAYLIST));
		assert.deepEqual(
			feed.getAutoPlayPlaylist().map((r) => r.stable_id),
			['t4', 't1', 't3']
		);
		assert.deepEqual(feed.getAutoPlaySetSource(), {
			playlist_id: 'pl-1',
			set_id: 7,
			name: 'Warm up',
			stable_ids: ['t4', 't1', 't3']
		});
	});

	it('[if] the pane publishes its rows while a Set plays [then] the feed stays the Set, [else stop].', () => {
		feed.installAutoPlaySetSource(SET, rowsForSet.autoPlayRowsForSet(SET, PLAYLIST));
		feed.setAutoPlayTrackFeed('pl-2', [row('x1'), row('x2')]);
		assert.deepEqual(
			feed.getAutoPlayPlaylist().map((r) => r.stable_id),
			['t4', 't1', 't3']
		);
	});

	it('[if] a Set plays [then] order is kept even with the keep-order pref off, so a clashing key still plays next, [else stop].', () => {
		feed.installAutoPlaySetSource(SET, rowsForSet.autoPlayRowsForSet(SET, PLAYLIST));
		assert.equal(feed.autoPlayEnforcesOrder({ auto_play_enforce_order: false }), true);
		assert.equal(pickAfter('t4', ['t4']), 't1');
		assert.equal(pickAfter('t1', ['t4', 't1']), 't3');
	});

	it('[if] the Set last entry is playing [then] nothing is picked, Auto DJ never runs past the Set, [else stop].', () => {
		feed.installAutoPlaySetSource(SET, rowsForSet.autoPlayRowsForSet(SET, PLAYLIST));
		assert.equal(pickAfter('t3', ['t4', 't1', 't3']), null);
	});

	it('[if] the Set source is cleared [then] the pane feed and the keep-order pref govern again, [else stop].', () => {
		feed.installAutoPlaySetSource(SET, rowsForSet.autoPlayRowsForSet(SET, PLAYLIST));
		feed.clearAutoPlaySetSource();
		feed.setAutoPlayTrackFeed('pl-1', PLAYLIST);
		assert.equal(feed.getAutoPlaySetSource(), null);
		assert.equal(feed.autoPlayEnforcesOrder({ auto_play_enforce_order: false }), false);
		assert.equal(feed.getAutoPlayPlaylist().length, 5);
	});

	it('[if] a Set entry is not in its playlist or the Set is empty [then] building its feed throws, [else stop].', () => {
		const stray = { ...SET, entries: [...SET.entries, { stable_id: 'gone', position: 3 }] };
		assert.throws(() => rowsForSet.autoPlayRowsForSet(stray, PLAYLIST), /gone/);
		assert.throws(
			() => rowsForSet.autoPlayRowsForSet({ ...SET, entries: [] }, PLAYLIST),
			/no entries/
		);
	});
});

describe('the autoplay_set command', () => {
	before(async () => {
		start = await loadTypeScriptModule('src/lib/rb/autoplay-set-start.ts');
	});

	it('[if] autoplay_set runs [then] it reads the Set and its playlist, installs the Set and turns Auto DJ on, [else stop].', async () => {
		const calls = [];
		const result = await start.startAutoPlaySet('pl-1', 7, {
			getSet: async (playlistId, setId) => (calls.push(['set', playlistId, setId]), SET),
			getPlaylistTracks: async (playlistId) => (calls.push(['playlist', playlistId]), PLAYLIST),
			install: (source, rows) => calls.push(['install', source.id, rows.map((r) => r.stable_id)]),
			enable: () => calls.push(['enable'])
		});
		assert.deepEqual(calls, [
			['set', 'pl-1', 7],
			['playlist', 'pl-1'],
			['install', 7, ['t4', 't1', 't3']],
			['enable']
		]);
		assert.deepEqual(result, { set_id: 7, name: 'Warm up', first_stable_id: 't4', count: 3 });
	});

	it('[if] the Set is not on that playlist [then] autoplay_set throws and Auto DJ stays as it was, [else stop].', async () => {
		const calls = [];
		await assert.rejects(
			start.startAutoPlaySet('pl-9', 7, {
				getSet: async () => SET,
				getPlaylistTracks: async () => PLAYLIST,
				install: () => calls.push('install'),
				enable: () => calls.push('enable')
			}),
			/pl-9/
		);
		assert.deepEqual(calls, []);
	});
});
