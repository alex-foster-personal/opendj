/**
 * A playlist created while the Your Library name search is on stays in the
 * tree, so create-then-rename works whatever is typed (#15559, PR #8869
 * review r4479698312).
 *
 * Regression lines:
 *  - if filterTreeByName drops an alwaysShow node then a new playlist
 *    vanishes and its inline rename never appears
 *  - if alwaysShow changes the plain search then existing results move
 *  - if LibraryNav stops passing alwaysShow then the fix is unwired
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const LIBRARY_NAV = fileURLToPath(
	new URL('../../src/lib/components/rb/browser/LibraryNav.svelte', import.meta.url)
);

let mod;

const node = (name, children = []) => ({ name, children });

function tree() {
	return [
		node('Sets', [node('Deep House'), node('New Playlist'), node('Techno')]),
		node('House Classics'),
		node('Hip Hop')
	];
}

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/skin-layout.ts');
});

test('a playlist alwaysShow accepts stays beside the matches, inside its folder', () => {
	const out = mod.filterTreeByName(tree(), 'house', (n) => n.name === 'New Playlist');
	assert.deepEqual(out, [
		node('Sets', [node('Deep House'), node('New Playlist')]),
		node('House Classics')
	]);
});

test('without alwaysShow the search is unchanged and a blank query is the input itself', () => {
	const nodes = tree();
	assert.deepEqual(mod.filterTreeByName(nodes, 'house'), [
		node('Sets', [node('Deep House')]),
		node('House Classics')
	]);
	assert.deepEqual(mod.filterTreeByName(nodes, 'zzz'), []);
	assert.equal(mod.filterTreeByName(nodes, '   '), nodes);
	assert.equal(
		mod.filterTreeByName(nodes, '', () => true),
		nodes
	);
});

test('LibraryNav passes alwaysShow to its filterTreeByName call', () => {
	const source = readFileSync(LIBRARY_NAV, 'utf8');
	const call = source.match(/filterTreeByName\(([^;]*?)\n\t*\)/s);
	assert.ok(call, 'no filterTreeByName call in LibraryNav.svelte');
	const args = call[1]
		.split(',')
		.map((a) => a.trim())
		.filter(Boolean);
	assert.ok(args.length >= 3, `filterTreeByName gets ${args.length} argument(s): ${call[1]}`);
});
