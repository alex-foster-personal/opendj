/**
 * Spotify-only rows: pending tracks in playlist order with their buy-source
 * icons (#15567, parent #11150).
 *
 * Regression lines:
 *  - if ties on position are not broken by pending_id then rows reshuffle on
 *    every refresh
 *  - if the row model sorts in place then the store's own array reorders
 *  - if an empty link becomes an icon, or a URL is built from title or
 *    artist, then a buy button points somewhere the backend never returned
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let rows;
let spotifyApi;

const EMPTY_LINKS = { beatport: '', bandcamp: '', qobuz: '', apple_music: '', discogs: '' };

function track(pending_id, position, suggested_sources = EMPTY_LINKS) {
	return {
		pending_id,
		playlist_id: 'pl-1',
		position,
		spotify_uri: `spotify:track:${pending_id}`,
		isrc: null,
		title: `Title ${pending_id}`,
		artist: `Artist ${pending_id}`,
		album: null,
		duration_ms: null,
		suggested_sources,
		status: 'pending',
		added_at: '2026-11-16T10:00:00Z'
	};
}

before(async () => {
	rows = await loadTypeScriptModule('src/lib/rb/spotify-pending-rows.ts');
	spotifyApi = await loadTypeScriptModule('src/lib/rb/spotify-api.ts');
});

test('pending rows sort by position then pending id without mutating the input', () => {
	const input = [track(30, 7), track(11, 2), track(10, 2)];
	const before = input.map((t) => t.pending_id);
	const out = rows.pendingRowsInPlaylistOrder(input);
	assert.deepEqual(
		out.map((t) => t.pending_id),
		[10, 11, 30]
	);
	assert.deepEqual(
		input.map((t) => t.pending_id),
		before
	);
	assert.notEqual(out, input);
});

test('only the set links become icons, in canonical order, URLs verbatim', () => {
	const links = {
		...EMPTY_LINKS,
		discogs: 'https://www.discogs.com/release/123?ref=x',
		beatport: 'https://www.beatport.com/track/abc/456'
	};
	assert.deepEqual(rows.buySourceIcons(links), [
		{ source: 'beatport', url: 'https://www.beatport.com/track/abc/456' },
		{ source: 'discogs', url: 'https://www.discogs.com/release/123?ref=x' }
	]);
	// The canonical order is the API module's own list.
	const all = Object.fromEntries(
		spotifyApi.SPOTIFY_PURCHASE_SOURCES.map((source) => [source, `https://example.test/${source}`])
	);
	assert.deepEqual(
		rows.buySourceIcons(all).map((icon) => icon.source),
		[...spotifyApi.SPOTIFY_PURCHASE_SOURCES]
	);
});

test('no set link means no icons, and no URL is built from title or artist', () => {
	assert.deepEqual(rows.buySourceIcons(EMPTY_LINKS), []);
	const t = track(1, 0);
	const icons = rows.buySourceIcons(t.suggested_sources);
	assert.deepEqual(icons, []);
	assert.ok(!JSON.stringify(icons).includes(t.title) && !JSON.stringify(icons).includes(t.artist));
});
