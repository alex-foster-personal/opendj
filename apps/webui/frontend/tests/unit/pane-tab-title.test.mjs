/**
 * #16186: the active pane tab kept a playlist's old name after a rename,
 * because the title was the name cached when the pane loaded.
 *
 * Requirements: WEBUI-16186, LIBM-D1.
 *
 * Regression lines:
 * - if a renamed playlist's tab still shows the old name then the tab is stale -> broken
 * - if a pane whose id is not a playlist row (All Tracks) loses its cached title -> broken
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';
import { bundleSvelteEntry, renderToHtml } from './mount-svelte.mjs';

let mod;
before(async () => {
	mod = await loadTypeScriptModule('src/lib/components/rb/browser/pane-tab-title.ts');
});

test('a renamed playlist gives its tab the new name', () => {
	const rows = [{ playlist_id: 'p1', name: 'Sam warmup' }];
	assert.equal(mod.paneTabTitle('p1', 'New Playlist', rows), 'Sam warmup');
});

test('a pane with no playlist row keeps its cached title', () => {
	assert.equal(mod.paneTabTitle('collection', 'All Tracks', []), 'All Tracks');
});

test('a blank pane reads blank list', () => {
	assert.equal(mod.paneTabTitle(null, 'x', []), 'blank list');
});

test('canonical Inbox explains its derived membership in the header', () => {
	assert.equal(
		mod.paneTabTitle('_incoming', 'Inbox', [{ playlist_id: '_incoming', name: 'Inbox' }]),
		'Inbox - tracks not yet in a playlist'
	);
});

test('Inbox explanation remains available before playlist rows hydrate', () => {
	assert.equal(mod.paneTabTitle('_incoming', '', []), 'Inbox - tracks not yet in a playlist');
});

test('an ordinary playlist named Inbox keeps its live name without the explanation', () => {
	assert.equal(mod.paneTabTitle('p1', 'Old name', [{ playlist_id: 'p1', name: 'Inbox' }]), 'Inbox');
});

test('pane tab projection preserves counts, loading, lock and blank states', () => {
	const pane = {
		playlist_id: '_incoming',
		title: 'Inbox',
		rows: [{}],
		loading: false,
		sticky: true
	};
	assert.deepEqual(mod.paneTabInfo(pane, []), {
		title: 'Inbox - tracks not yet in a playlist',
		count: 1,
		loading: false,
		sticky: true,
		ephemeral: false
	});
	assert.deepEqual(mod.paneTabInfo({ ...pane, loading: true }, []), {
		title: 'Inbox - tracks not yet in a playlist',
		count: null,
		loading: true,
		sticky: true,
		ephemeral: false
	});
	assert.deepEqual(mod.paneTabInfo({ ...pane, playlist_id: null }, []), {
		title: 'blank list',
		count: null,
		loading: false,
		sticky: true,
		ephemeral: true
	});
});

test('persistent explanation renders only for the active canonical Inbox source', async () => {
	const { default: InboxExplanation } = await bundleSvelteEntry(
		"export { default } from '$lib/components/rb/browser/InboxExplanation.svelte';"
	);
	const html = await renderToHtml(InboxExplanation, {
		playlistId: '_incoming',
		relatedActive: false
	});
	assert.match(html, /Inbox - tracks not yet in a playlist/);
	for (const props of [
		{ playlistId: 'p1', relatedActive: false },
		{ playlistId: null, relatedActive: false },
		{ playlistId: '_incoming', relatedActive: true }
	]) {
		assert.doesNotMatch(await renderToHtml(InboxExplanation, props), /inbox-explanation/);
	}
});
