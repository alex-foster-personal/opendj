/**
 * SETNOTE-6340h (#15743): the scope the Set notes pad follows when a playlist or set opens.
 *
 * [if] a playlist or playlist set opens and the pad is not pinned [then] the pad moves to that scope
 * [if] the pad is pinned to Scratch [then] it stays on scratch whatever opens
 * [if] nothing is open [then] the current scope is kept
 * [if] the opened id is empty and the pad is not pinned [then] nextScope throws
 */

import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let follow;

before(async () => {
	follow = await loadTypeScriptModule('src/lib/set-notes/scope-follow.ts');
});

test('an opened playlist moves an unpinned scratch pad to its note', () => {
	assert.equal(follow.nextScope('scratch', { kind: 'playlist', id: 'P' }, false), 'playlist:P');
});

test('a pad pinned to Scratch stays on scratch whatever opens', () => {
	for (const current of ['scratch', 'playlist:X']) {
		for (const opened of [
			{ kind: 'playlist', id: 'P' },
			{ kind: 'playlist_set', id: 7 },
			{ kind: 'playlist', id: '' },
			null
		]) {
			assert.equal(follow.nextScope(current, opened, true), 'scratch', JSON.stringify(opened));
		}
	}
});

test('nothing open keeps the current scope', () => {
	assert.equal(follow.nextScope('playlist:X', null, false), 'playlist:X');
	assert.equal(follow.nextScope('scratch', null, false), 'scratch');
});

test('an opened playlist set maps to playlist_set:<id>', () => {
	assert.equal(
		follow.nextScope('scratch', { kind: 'playlist_set', id: 7 }, false),
		'playlist_set:7'
	);
	assert.equal(
		follow.nextScope('scratch', { kind: 'playlist_set', id: '7' }, false),
		'playlist_set:7'
	);
});

test('an empty id throws when the pad is not pinned', () => {
	for (const kind of ['playlist', 'playlist_set']) {
		for (const id of ['', '  ']) {
			assert.throws(() => follow.nextScope('scratch', { kind, id }, false), /empty/);
		}
	}
});

test('opening another playlist moves the pad off the old note', () => {
	assert.equal(follow.nextScope('playlist:A', { kind: 'playlist', id: 'B' }, false), 'playlist:B');
});
