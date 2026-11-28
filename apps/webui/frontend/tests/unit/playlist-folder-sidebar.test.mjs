// requirement: LIBORG-16120
// Issue #15626 (R-FOLD-1, R-FOLD-2, R-SET-1): the sidebar draws library folders,
// sub-lists and sets from buildFolderTree, at both row densities.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

let ssr;

before(async () => {
	ssr = await loadSvelteSsrModule(
		[
			"export { default as PlaylistTreeView } from '$lib/components/rb/browser/PlaylistTreeView.svelte';",
			"export { default as meta } from '$lib/components/rb/browser/PlaylistTreeView.stories';",
			"export { buildFolderTree } from '$lib/rb/playlist-folder-tree';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

const viewSource = readFileSync(
	fileURLToPath(
		new URL('../../src/lib/components/rb/browser/PlaylistTreeView.svelte', import.meta.url)
	),
	'utf8'
);

const flat = (playlist_id, name, track_count = 3) => ({
	playlist_id,
	name,
	track_count,
	broken_count: 0,
	kind: 'playlist',
	children: []
});

const NODES = [
	flat('viva', 'Viva 26', 9),
	flat('violins', 'Violins', 4),
	flat('set1', 'Friday set', 5),
	flat('solo', 'Solo')
];
const ORG = [
	{ playlist_id: 'viva', parent_id: null, kind: 'folder' },
	{ playlist_id: 'violins', parent_id: 'viva', kind: 'playlist', sort_index: 0 },
	{ playlist_id: 'set1', parent_id: 'viva', kind: 'set', set_status: 'draft' },
	{ playlist_id: 'solo', parent_id: null, kind: 'playlist' }
];

function render(nodes, { open = new Set(), sidebarart = false } = {}) {
	return ssr.render(ssr.PlaylistTreeView, {
		props: { ...ssr.meta.args, nodes, sidebarart, isFolderOpen: (id) => open.has(id) }
	}).body;
}

/** The playlist-row chunks of the HTML, in order. */
function rows(html) {
	return html.split('data-testid="playlist-row"').slice(1);
}

const depthOf = (chunk) => Number(/data-depth="(\d+)"/.exec(chunk)?.[1]);
const idOf = (chunk) => /data-playlist-id="([^"]+)"/.exec(chunk)?.[1];

for (const sidebarart of [false, true]) {
	const density = sidebarart ? 'cosy' : 'compact';

	test(`${density}: an expanded folder draws chevron, folder icon, its All, sub-list and set one indent deeper`, () => {
		const html = render(ssr.buildFolderTree(NODES, ORG), { open: new Set(['viva']), sidebarart });
		const r = rows(html);
		const folder = r.find((c) => idOf(c) === 'viva' && /data-node-kind="folder"/.test(c));
		assert.ok(folder, 'the folder row is drawn');
		assert.match(folder, /data-testid="playlist-folder-chevron"/);
		assert.match(folder, /aria-expanded="true"/);
		assert.match(folder, /data-testid="playlist-(folder-icon|art-folder)"/);
		assert.equal(depthOf(folder), 0);
		const all = r.find((c) => idOf(c) === 'viva' && /data-node-kind="playlist"/.test(c));
		assert.ok(all, 'the folder master row is drawn');
		assert.match(all, />All</);
		assert.equal(depthOf(all), 1);
		const violins = r.find((c) => idOf(c) === 'violins');
		assert.equal(depthOf(violins), 1);
		const set = r.find((c) => idOf(c) === 'set1');
		assert.equal(depthOf(set), 2, 'a set sits under the All it was made from');
		assert.match(set, /data-testid="playlist-set-icon"/);
		assert.match(set, /<circle[\s\S]*?<circle/, 'the set icon is two rings');
		assert.match(set, /data-testid="playlist-set-status"[^>]*>draft</);
	});

	test(`${density}: a collapsed folder hides every child`, () => {
		const html = render(ssr.buildFolderTree(NODES, ORG), { sidebarart });
		const ids = rows(html).map(idOf);
		assert.deepEqual(ids, ['viva', 'solo']);
		assert.match(html, /aria-expanded="false"/);
	});

	test(`${density}: no organization rows draws today's flat tree in the same order`, () => {
		const plain = render(NODES, { sidebarart });
		const built = render(ssr.buildFolderTree(NODES, []), { sidebarart });
		assert.deepEqual(rows(built).map(idOf), ['viva', 'violins', 'set1', 'solo']);
		assert.equal(built, plain);
		assert.doesNotMatch(built, /playlist-folder-chevron/);
	});
}

test('the chevron toggles the pin and never reaches the select handler', () => {
	const chevron =
		/data-testid="playlist-folder-chevron"[\s\S]*?onclick=\{\(e\) => \{([\s\S]*?)\}\}/.exec(
			viewSource
		);
	assert.ok(chevron, 'the chevron has its own click handler');
	assert.match(chevron[1], /e\.stopPropagation\(\)/);
	assert.match(chevron[1], /onfolderchevron\?\.\(/);
	assert.doesNotMatch(chevron[1], /onselect\(/);
});
