/**
 * #15893: the UI mirror publishes the keyboard selector's selected node, so an agent
 * reading `app_state` sees where the ring sits before it sends a selector command.
 * Calls the real `buildUiMirror` with a test provider standing in for the live selector.
 *
 * Regression lines:
 *   [if] the mirror omits keyboard_selector [then] no agent can see the ring without driving the browser - broken
 *   [if] a throwing provider escapes readKeyboardSelection [then] the whole mirror publish fails - broken
 */
import assert from 'node:assert/strict';
import { afterEach, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

globalThis.location ??= { search: '' };

const storage = {
	getItem: () => null,
	setItem: () => {},
	removeItem: () => {},
	clear: () => {}
};
globalThis.localStorage = storage;
globalThis.window = { localStorage: storage };

let bundle;

before(async () => {
	bundle = await loadTypeScriptModule('tests/unit/fixtures/ui-mirror-keyboard-selector-entry.ts', {
		viteApiBase: 'https://ui-mirror-keyboard-selector.example.test'
	});
});

afterEach(() => {
	bundle.setKeyboardSelectorProvider(null);
});

function mirror() {
	const prior = globalThis.document;
	globalThis.document = { querySelectorAll: () => [], visibilityState: 'visible' };
	try {
		return bundle.buildUiMirror();
	} finally {
		if (prior === undefined) delete globalThis.document;
		else globalThis.document = prior;
	}
}

function host(selected) {
	return {
		selected,
		selectedLeaf: () => null,
		move: () => {},
		drillIn: () => {},
		drillOut: () => {}
	};
}

test('[if] a provider selects deck1.jog [then] readKeyboardSelection and the mirror carry selected deck1.jog', () => {
	bundle.setKeyboardSelectorProvider(() => host(() => 'deck1.jog'));

	assert.deepEqual(bundle.readKeyboardSelection(), { selected: 'deck1.jog' });
	const published = mirror();
	assert.equal(published.keyboard_selector.selected, 'deck1.jog');
});

test('[if] the provider returns null or selected() throws [then] keyboard_selector is null and the mirror still builds', () => {
	bundle.setKeyboardSelectorProvider(() => null);
	assert.equal(bundle.readKeyboardSelection(), null);
	let published = mirror();
	assert.ok(
		Object.hasOwn(published, 'keyboard_selector'),
		'the mirror carries a keyboard_selector key'
	);
	assert.equal(published.keyboard_selector, null);

	bundle.setKeyboardSelectorProvider(() =>
		host(() => {
			throw new Error('selector tree not started');
		})
	);
	assert.equal(bundle.readKeyboardSelection(), null);
	published = mirror();
	assert.equal(published.keyboard_selector, null);
});
