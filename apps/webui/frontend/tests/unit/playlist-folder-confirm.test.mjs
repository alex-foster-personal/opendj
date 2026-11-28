// requirement: LIBORG-16003
// Issue #15616 (R-FOLD-4, R-FOLD-5): New folder and New sub-list menu entries, and the folder confirm words.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let registry;
let confirm;

before(async () => {
	registry = await loadTypeScriptModule('src/lib/context-menu/registry.ts');
	confirm = await loadTypeScriptModule('src/lib/rb/playlist-folder-confirm.ts');
});

test('the Playlists header offers New folder and a folder offers New sub-list, each with a command', () => {
	const root = registry.menuFor({ kind: 'playlists-root' }, {});
	const folder = registry.menuFor({ kind: 'playlist-folder' }, {});
	const newFolder = root.find((item) => item.id === 'new-folder');
	const newSublist = folder.find((item) => item.id === 'new-sublist');
	assert.equal(newFolder?.label, 'New folder');
	assert.equal(newFolder?.command, 'playlist.create');
	assert.equal(newSublist?.label, 'New sub-list');
	assert.equal(newSublist?.command, 'playlist.create');
	assert.ok(folder.some((item) => item.id === 'delete' && item.label === 'Delete'));
});

test('deleting folder Hard names its 12 tracks, says they stay, and names the set deleted with it', () => {
	const text = confirm.deleteListConfirm({
		name: 'Hard',
		trackCount: 12,
		childCount: 0,
		setNames: ['Viva Fri 30 Oct']
	});
	assert.match(text.body, /12 tracks/);
	assert.match(text.body, /tracks stay in your collection/);
	assert.match(text.body, /The set "Viva Fri 30 Oct" is deleted too/);
	assert.equal(text.confirm, 'Delete');
	const folder = confirm.deleteListConfirm({
		name: 'Viva 26',
		trackCount: 1,
		childCount: 2,
		setNames: []
	});
	assert.match(folder.body, /1 track\./);
	assert.match(folder.body, /2 sub-lists are deleted too/);
});

test('removing Lacrimosa from All says how many sub-lists it also leaves, and says so when none hold it', () => {
	assert.match(
		confirm.removeFromAllConfirm({ trackTitle: 'Lacrimosa', sublistCount: 2 }).body,
		/also leaves 2 sub-lists/
	);
	assert.match(
		confirm.removeFromAllConfirm({ trackTitle: 'Lacrimosa', sublistCount: 0 }).body,
		/No sub-list in this folder holds/
	);
});
