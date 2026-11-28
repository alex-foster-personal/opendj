// LIBM-16516: Delete or Backspace in All Tracks removes the selection from the library (with
// the existing confirm), as rekordbox's Delete in Collection does; in a playlist it
// still removes from the playlist; anywhere else it does nothing.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;

before(async () => {
	m = await loadTypeScriptModule('src/lib/components/rb/browser/track-library-menu.ts');
});

test('if Delete in an editable playlist does not remove from the playlist then broken', () => {
	assert.equal(
		m.deleteKeyAction({ removable: true, collectionAll: false }),
		'remove-from-playlist'
	);
});

test('if Delete in All Tracks does not remove from the library then broken', () => {
	assert.equal(m.deleteKeyAction({ removable: false, collectionAll: true }), 'remove-from-library');
});

test('if Delete in a smartlist, history or USB view does anything then broken', () => {
	assert.equal(m.deleteKeyAction({ removable: false, collectionAll: false }), null);
});
