// requirement: LIBORG-16001
// Issue #15613: drop a playlist into or out of a folder, the pure tree logic.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;

before(async () => {
	m = await loadTypeScriptModule('src/lib/components/rb/browser/playlist-tree-order.ts');
});

// Root: viva (folder), old, classics. Inside viva: violins, hard, sub (folder). Inside sub: deep.
const PARENT = {
	viva: null,
	old: null,
	classics: null,
	violins: 'viva',
	hard: 'viva',
	sub: 'viva',
	deep: 'sub'
};
const parentOf = (id) => PARENT[id] ?? null;
const ORDER = ['viva', 'violins', 'hard', 'sub', 'deep', 'old', 'classics'];

test("the middle third of a folder row is 'into' and moveTarget makes it the first child", () => {
	assert.equal(m.dropPlaceAt(105, 100, 30, true), 'before');
	assert.equal(m.dropPlaceAt(115, 100, 30, true), 'into');
	assert.equal(m.dropPlaceAt(125, 100, 30, true), 'after');
	assert.deepEqual(m.moveTarget('old', 'viva', 'into', parentOf, ORDER), {
		parent_id: 'viva',
		sort_index: 0
	});
	// A plain playlist row still splits in two halves.
	assert.equal(m.dropPlaceAt(114, 100, 30), 'before');
	assert.equal(m.dropPlaceAt(116, 100, 30), 'after');
	assert.equal(m.movePlaylistInOrder(ORDER, 'old', 'viva', 'into'), null);
});

test('a list inside a folder dropped before a root row moves to the root at that slot', () => {
	assert.deepEqual(m.moveTarget('hard', 'classics', 'before', parentOf, ORDER), {
		parent_id: null,
		sort_index: 2
	});
	assert.deepEqual(m.moveTarget('hard', 'viva', 'before', parentOf, ORDER), {
		parent_id: null,
		sort_index: 0
	});
	assert.deepEqual(m.moveTarget('violins', 'hard', 'after', parentOf, ORDER), {
		parent_id: 'viva',
		sort_index: 1
	});
});

test('a folder dropped into itself or its own child folder gives no write', () => {
	assert.equal(m.moveTarget('viva', 'viva', 'into', parentOf, ORDER), null);
	assert.equal(m.moveTarget('viva', 'sub', 'into', parentOf, ORDER), null);
	assert.equal(m.moveTarget('viva', 'deep', 'before', parentOf, ORDER), null);
	assert.notEqual(m.moveTarget('sub', 'old', 'into', parentOf, ORDER), null);
});
