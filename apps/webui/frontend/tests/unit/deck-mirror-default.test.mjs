import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// DECKUX-15615: the mirrored view (deck 2 and 4 core controls toward the
// centre, deck 1 and 3 unmirrored, which already face the centre) is the
// default for everyone; a stored explicit choice is kept.

const STORAGE_KEY = 'mdt.rb.ui-prefs.v1';

function _fakeWindow(raw) {
	const store = new Map();
	if (raw !== undefined) store.set(STORAGE_KEY, raw);
	globalThis.window = {
		localStorage: {
			getItem: (k) => (store.has(k) ? store.get(k) : null),
			setItem: (k, v) => store.set(k, v)
		}
	};
}

afterEach(() => {
	delete globalThis.window;
});

test('if a fresh install does not get the mirrored right decks with the left decks unmirrored then the house look default is broken', async () => {
	_fakeWindow(undefined);
	const prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts');
	assert.equal(prefs.uiPrefs.deck_right_mirror, true);
	assert.equal(prefs.uiPrefs.deck_left_mirror, false);
});

test('if a stored explicit deck_right_mirror false is replaced by the new default then a user choice is lost', async () => {
	_fakeWindow(undefined);
	const fresh = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts');
	_fakeWindow(
		JSON.stringify({ ...JSON.parse(JSON.stringify(fresh.uiPrefs)), deck_right_mirror: false })
	);
	const prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts');
	assert.equal(prefs.uiPrefs.deck_right_mirror, false);
});
