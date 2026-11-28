// LIBORG-16489: a folder with no tree position sits where its lists were.
// The owner's only folder ("Viva", made in the app) had no seq and sank to row
// 166 of 167, so he never saw his sub-lists.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;

before(async () => {
	m = await loadTypeScriptModule('src/lib/components/rb/browser/playlist-tree-order.ts');
});

const row = (playlist_id, name, seq, extra = {}) => ({
	playlist_id,
	name,
	seq,
	parent_id: null,
	kind: 'playlist',
	...extra
});

test('if a folder with no seq does not take its earliest list seq then broken', () => {
	const rows = [
		row('a', 'Alpha', 0),
		row('v1', 'Viva - Hard', 5, { parent_id: 'viva' }),
		row('v2', 'Viva - Closers', 2, { parent_id: 'viva' }),
		row('b', 'Beta', 3),
		row('viva', 'Viva', null, { kind: 'folder' })
	];
	const placed = m.withFolderSeq(rows);
	assert.equal(placed.find((p) => p.playlist_id === 'viva').seq, 2);
	const roots = m.treeOrderIds(placed.filter((p) => p.parent_id === null));
	assert.deepEqual(roots, ['a', 'viva', 'b']);
});

test('if a folder seq comes from lists nested two deep is missed then broken', () => {
	const rows = [
		row('outer', 'Outer', null, { kind: 'folder' }),
		row('inner', 'Inner', null, { kind: 'folder', parent_id: 'outer' }),
		row('x', 'X', 7, { parent_id: 'inner' })
	];
	const placed = m.withFolderSeq(rows);
	assert.equal(placed.find((p) => p.playlist_id === 'outer').seq, 7);
	assert.equal(placed.find((p) => p.playlist_id === 'inner').seq, 7);
});

test('if a folder with its own seq, an empty folder, or a looping parent chain changes then broken', () => {
	const rows = [
		row('own', 'Own', 1, { kind: 'folder' }),
		row('k', 'K', 9, { parent_id: 'own' }),
		row('empty', 'Empty', null, { kind: 'folder' }),
		row('l1', 'Loop1', null, { kind: 'folder', parent_id: 'l2' }),
		row('l2', 'Loop2', null, { kind: 'folder', parent_id: 'l1' })
	];
	const placed = m.withFolderSeq(rows);
	assert.equal(placed.find((p) => p.playlist_id === 'own').seq, 1);
	assert.equal(placed.find((p) => p.playlist_id === 'empty').seq, null);
	assert.equal(placed.find((p) => p.playlist_id === 'l1').seq, null);
	assert.strictEqual(
		m.withFolderSeq(rows.slice(0, 2))[0],
		rows[0],
		'unchanged rows are passed through'
	);
});
