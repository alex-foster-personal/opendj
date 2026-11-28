// requirement: LIBORG-16163
// [if] the Broken filter is on and a library folder (kind folder, 0 tracks of its own) holds lists [then] the folder stays in the tree and its lists nest under it, [else stop].
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
	countHiddenBrokenPlaylists,
	isPlaylistVisibleWithBrokenFilter,
	summaryMostlyBroken
} from '../../src/lib/rb/playlist-broken-filter.ts';
import { buildFolderTree } from '../../src/lib/rb/playlist-folder-tree.ts';

const MIN_TRACKS = 4;

// Shapes copied from the live GET /api/v1/playlists and
// GET /api/v1/playlist-tree/organization on Wed 18 Nov.
const FOLDER = {
	playlist_id: '01147658a1687e4d49578d4d557098c905c97c5e',
	name: 'Viva',
	vendor: 'webui',
	track_count: 0,
	available_count: 0,
	parent_id: null,
	kind: 'folder'
};
const CHILD = {
	playlist_id: '738c5c5894c7471a5fdee43a91c8ed7fba794729',
	name: 'Vivaldi and the Base',
	vendor: 'rekordbox',
	track_count: 40,
	available_count: 40,
	parent_id: FOLDER.playlist_id,
	kind: 'playlist'
};
const ORG_ROWS = [
	{
		playlist_id: FOLDER.playlist_id,
		parent_id: null,
		kind: 'folder',
		set_status: null,
		sort_index: null
	},
	{
		playlist_id: CHILD.playlist_id,
		parent_id: FOLDER.playlist_id,
		kind: 'playlist',
		set_status: null,
		sort_index: 0
	}
];

test('a folder is never mostly broken, an empty list still is', () => {
	assert.equal(summaryMostlyBroken(FOLDER, MIN_TRACKS), false);
	assert.equal(summaryMostlyBroken({ ...FOLDER, kind: 'playlist' }, MIN_TRACKS), true);
	assert.equal(isPlaylistVisibleWithBrokenFilter(FOLDER, true, MIN_TRACKS, false), true);
	assert.equal(
		countHiddenBrokenPlaylists([FOLDER, CHILD], true, MIN_TRACKS, () => false),
		0
	);
});

test('with the Broken filter on the folder row survives and nests its list', () => {
	const kept = [FOLDER, CHILD].filter((p) => !summaryMostlyBroken(p, MIN_TRACKS));
	const nodes = kept.map((p) => ({
		playlist_id: p.playlist_id,
		name: p.name,
		track_count: p.track_count,
		broken_count: 0,
		kind: 'playlist',
		children: []
	}));
	const tree = buildFolderTree(nodes, ORG_ROWS);
	assert.deepEqual(
		tree.map((n) => [n.name, n.kind]),
		[['Viva', 'folder']]
	);
	assert.deepEqual(
		tree[0].children.map((n) => n.name),
		['All', 'Vivaldi and the Base']
	);
});
