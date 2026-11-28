// requirement: LIBM-16518
// [if] the track menu has no New playlist from selection item on POST /api/v1/playlists [then] broken
// [if] the new playlist does not get the selected tracks in table order [then] broken
// [if] the new playlist is not selected and put into inline rename [then] broken
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let flow;
let registry;
let rename;

before(async () => {
	flow = await loadTypeScriptModule('src/lib/rb/add-to-playlist.ts');
	registry = await loadTypeScriptModule('src/lib/context-menu/registry.ts');
	rename = await loadTypeScriptModule(
		'src/lib/components/rb/browser/tree-playlist-rename.svelte.ts'
	);
});

const CTX = { source: 'library', workspace: 'performance' };

test('if the track menu lacks New playlist from selection for a multi-row selection then broken', () => {
	const ctx = { ...CTX };
	const items = registry.menuFor({ kind: 'track', count: 3, rows: 3 }, ctx);
	const item = items.find((entry) => entry.id === 'new-playlist-from-selection');
	assert.ok(item, `item present in ${items.map((i) => i.id)}`);
	assert.equal(item.label, 'New playlist from selection');
	assert.equal(item.command, 'playlist.create');
	assert.equal(item.enabled, true);
});

test('if the selection is not put in table order, without repeats, then broken', () => {
	const rows = [{ stable_id: 'a' }, { stable_id: 'b' }, { stable_id: 'c' }, { stable_id: 'b' }];
	assert.deepEqual(flow.idsInTableOrder(rows, ['c', 'a', 'b']), ['a', 'b', 'c']);
	assert.deepEqual(flow.idsInTableOrder(rows, ['z', 'c']), ['c', 'z']);
});

test('if the flow does not create, add in table order, then select and rename then broken', async () => {
	const calls = [];
	const id = await flow.createPlaylistFromSelection(
		['c', 'a'],
		[{ stable_id: 'a' }, { stable_id: 'c' }],
		{
			create: async (name) => {
				calls.push(['create', name]);
				return 'pl-new';
			},
			add: async (playlistId, ids) => calls.push(['add', playlistId, ids]),
			reveal: async (playlistId) => calls.push(['reveal', playlistId])
		}
	);
	assert.equal(id, 'pl-new');
	assert.deepEqual(calls, [
		['create', 'New Playlist'],
		['add', 'pl-new', ['a', 'c']],
		['reveal', 'pl-new']
	]);
});

test('if an empty selection still creates a playlist then broken', async () => {
	await assert.rejects(
		flow.createPlaylistFromSelection([], [], {
			create: async () => assert.fail('created'),
			add: async () => {},
			reveal: async () => {}
		}),
		/select at least one track/
	);
});

test('if a rename requested from outside the tree is not started once the node is listed then broken', () => {
	let nodes = [];
	const r = new rename.TreePlaylistRename(
		() => nodes,
		() => () => {},
		() => undefined
	);
	rename.requestTreeRename('pl-new');
	r.checkPending();
	assert.equal(r.editingId, null);
	nodes = [
		{
			playlist_id: 'pl-new',
			name: 'New Playlist',
			kind: 'playlist',
			track_count: 2,
			broken_count: 0,
			children: []
		}
	];
	r.checkPending();
	assert.equal(r.editingId, 'pl-new');
	assert.equal(r.createdId, 'pl-new');
	r.checkPending();
	assert.equal(rename.pendingTreeRename(), null);
});
