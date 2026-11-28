import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

// LIBTREE-15690 (owner, Mon 16 Nov 2026): "The playlist view needs a toggle for
// compact vs cosy - icon button, compact is the old view". One icon in the playlist
// pane toolbar flips the existing library_sidebar_art pref (cosy = cover tiles,
// compact = the old text rows), the same store the Settings row reads.

const ssr = await loadSvelteSsrModule(`
	export { render } from 'svelte/server';
	export { default as LibrarySourceTabs } from '$lib/components/rb/browser/LibrarySourceTabs.svelte';
	export { sidebarArt } from '$lib/rb/library-sidebar-art.svelte';
	export { buildFlags } from '$lib/api/store-build.svelte';
`);

function renderTabs() {
	return ssr.render(ssr.LibrarySourceTabs, {
		props: { active: 'playlists', onchange: () => {}, showPlaylistTools: true }
	}).body;
}

function densityButton(html) {
	const at = html.indexOf('data-testid="playlist-density-toggle"');
	if (at < 0) return null;
	return html.slice(html.lastIndexOf('<button', at), html.indexOf('>', at));
}

test('if the playlist pane has no compact/cosy icon that follows the shared sidebar art store then the toggle is broken', () => {
	ssr.buildFlags.flags = [{ flag_id: 'library.art_thumbnails', enabled: true }];
	ssr.sidebarArt.pref = true;
	const cosy = densityButton(renderTabs());
	assert.ok(cosy, 'the toolbar renders the density icon');
	assert.match(cosy, /aria-pressed="true"/);
	assert.match(cosy, /cosy \(cover tiles\)\. Click for compact rows/);
	ssr.sidebarArt.pref = false;
	const compact = densityButton(renderTabs());
	assert.match(compact, /aria-pressed="false"/);
	assert.match(compact, /compact rows\. Click for cosy cover tiles/);
});

test('if the density icon shows while the art thumbnails flag is off then it offers a view that cannot render', () => {
	ssr.buildFlags.flags = [{ flag_id: 'library.art_thumbnails', enabled: false }];
	assert.equal(densityButton(renderTabs()), null);
});
