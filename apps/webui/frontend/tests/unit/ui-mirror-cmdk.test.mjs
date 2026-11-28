/**
 * #15406: the UI mirror publishes the Cmd K bar's state, the agents' only read
 * of the bar (`opendj state`, MCP `get_mix_state`). Calls the real
 * `buildUiMirror` with a registered adapter standing in for the mounted bar.
 *
 * Regression lines:
 *   [if] the mirror omits cmdk [then] no agent can see whether the bar is open or what it holds - broken
 *   [if] the mirror shares the adapter's object [then] a published mirror changes after the fact - broken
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
let unregister = null;

before(async () => {
	bundle = await loadTypeScriptModule('tests/unit/fixtures/ui-mirror-cmdk-entry.ts', {
		viteApiBase: 'https://ui-mirror-cmdk.example.test'
	});
});

afterEach(() => {
	unregister?.();
	unregister = null;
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

function register(snapshot) {
	unregister = bundle.registerCmdkAdapter({
		open: async () => {},
		close: () => {},
		snapshot: () => snapshot,
		pick: async () => {},
		setMode: () => {}
	});
}

const ROWS = [
	{ kind: 'track', id: 'sidA', label: 'Deep One' },
	{ kind: 'track', id: 'sidB', label: 'Deep Two' }
];

test('[if] no Cmd K bar has registered an adapter [then] buildUiMirror publishes cmdk as null, never absent', () => {
	const published = mirror();
	assert.ok(Object.hasOwn(published, 'cmdk'), 'the mirror carries a cmdk key');
	assert.equal(published.cmdk, null);
});

test('[if] an open bar searches "deep" with two rows [then] the mirror carries the same fields and a later adapter change leaves it alone', () => {
	const snapshot = {
		open: true,
		query: 'deep',
		selected: 1,
		target: 1,
		rows: ROWS,
		mode: 'plain',
		ai: 'idle'
	};
	register(snapshot);

	const published = mirror();
	assert.deepEqual(published.cmdk, snapshot);

	snapshot.query = 'changed';
	snapshot.rows.push({ kind: 'command', id: 'later', label: 'Later' });
	assert.equal(published.cmdk.query, 'deep');
	assert.equal(published.cmdk.rows.length, 2);
});

test('[if] the bar holds a deck picker [then] the mirror cmdk.dialog names it', () => {
	const dialog = { kind: 'deck-picker', deck: 2, title: 'Load Deep One to deck 2?' };
	register({
		open: true,
		query: 'deep',
		selected: 0,
		target: 1,
		rows: ROWS,
		mode: 'plain',
		ai: 'idle',
		dialog
	});

	assert.deepEqual(mirror().cmdk.dialog, dialog);
});
