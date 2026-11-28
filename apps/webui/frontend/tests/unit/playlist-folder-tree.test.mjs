// requirement: LIBORG-15996
// Issue #15623 (R-FOLD-1, R-SET-1): the pure folder, sub-list and set tree builder.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;

before(async () => {
	m = await loadTypeScriptModule('src/lib/rb/playlist-folder-tree.ts');
});

const node = (playlist_id, name) => ({
	playlist_id,
	name,
	track_count: 0,
	broken_count: 0,
	kind: 'playlist',
	children: []
});
const row = (playlist_id, parent_id, kind = 'playlist', extra = {}) => ({
	playlist_id,
	parent_id,
	kind,
	...extra
});

const NODES = [
	node('all', 'All Tracks'),
	node('viva', 'Viva 26'),
	node('hard', 'Hard'),
	node('violins', 'Violins'),
	node('sat', 'Viva Sat 31 Oct'),
	node('classics', 'Classics'),
	node('fri', 'Classics Fri 30 Oct')
];

const shape = (nodes) =>
	nodes.map((n) => ({
		id: n.playlist_id,
		name: n.name,
		...(n.set ? { set: true, status: n.set_status } : {}),
		children: shape(n.children)
	}));

test('a folder holds All, then its sub-lists, and its set sits under All', () => {
	const tree = m.buildFolderTree(NODES, [
		row('viva', null, 'folder'),
		row('violins', 'viva', 'playlist', { sort_index: 0 }),
		row('hard', 'viva', 'playlist', { sort_index: 1 }),
		row('sat', 'viva', 'set', { set_status: 'ready' })
	]);
	const viva = tree.find((n) => n.playlist_id === 'viva');
	assert.equal(viva.kind, 'folder');
	assert.deepEqual(shape(viva.children), [
		{
			id: 'viva',
			name: 'All',
			children: [{ id: 'sat', name: 'Viva Sat 31 Oct', set: true, status: 'ready', children: [] }]
		},
		{ id: 'violins', name: 'Violins', children: [] },
		{ id: 'hard', name: 'Hard', children: [] }
	]);
	assert.equal(viva.children[0].name, m.FOLDER_ALL_LABEL);
	assert.notEqual(viva.children[0].name, 'All Tracks');
	assert.deepEqual(
		tree.map((n) => n.playlist_id),
		['all', 'viva', 'classics', 'fri']
	);
});

test('a set whose parent is Classics sits under Classics and nowhere under Viva 26', () => {
	const tree = m.buildFolderTree(NODES, [
		row('viva', null, 'folder'),
		row('violins', 'viva'),
		row('fri', 'classics', 'set', { set_status: 'performed' })
	]);
	const classics = tree.find((n) => n.playlist_id === 'classics');
	assert.deepEqual(shape(classics.children), [
		{ id: 'fri', name: 'Classics Fri 30 Oct', set: true, status: 'performed', children: [] }
	]);
	const flat = (nodes) => nodes.flatMap((n) => [n.playlist_id, ...flat(n.children)]);
	const viva = tree.find((n) => n.playlist_id === 'viva');
	assert.ok(!flat(viva.children).includes('fri'));
	assert.ok(!tree.some((n) => n.playlist_id === 'fri'));
});

test('a missing parent or a two-row loop stays at the root without throwing', () => {
	const tree = m.buildFolderTree(NODES, [
		row('hard', 'gone', 'playlist'),
		row('viva', 'classics', 'folder'),
		row('classics', 'viva', 'folder'),
		row('violins', 'viva')
	]);
	assert.deepEqual(
		tree.map((n) => n.playlist_id),
		['all', 'viva', 'hard', 'violins', 'sat', 'classics', 'fri']
	);
});

test('with no organization rows the tree is the flat list in the same order', () => {
	const tree = m.buildFolderTree(NODES, []);
	assert.deepEqual(
		tree.map((n) => [n.playlist_id, n.name, n.children.length]),
		NODES.map((n) => [n.playlist_id, n.name, 0])
	);
});
