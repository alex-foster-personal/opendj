// requirement: LIBORG-15999
// Issue #15610 (R-FOLD-1, R-FOLD-2): folder expand and pin rules, the pure half.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;

before(async () => {
	m = await loadTypeScriptModule('src/lib/components/rb/browser/playlist-folder-expand.ts');
});

const PARENT = { violins: 'viva', hard: 'viva', viva: null, classics: null };
const parentOf = (id) => PARENT[id] ?? null;

test('a folder click selects its All and expands it; going outside collapses it', () => {
	const clicked = m.clickFolder(m.EMPTY_FOLDER_EXPAND, 'viva', 'viva-all');
	assert.equal(clicked.selected, 'viva-all');
	assert.equal(m.isExpanded(clicked.state, 'viva'), true);

	const inside = m.navigateTo(clicked.state, 'violins', parentOf);
	assert.equal(m.isExpanded(inside.state, 'viva'), true);

	const away = m.navigateTo(clicked.state, 'classics', parentOf);
	assert.equal(away.selected, 'classics');
	assert.equal(m.isExpanded(away.state, 'viva'), false);
});

test('the chevron pins a folder open without changing the selection', () => {
	const pinned = m.toggleChevron(m.EMPTY_FOLDER_EXPAND, 'viva', 'classics');
	assert.equal(pinned.selected, 'classics');
	assert.deepEqual(pinned.state.pins, { viva: true });

	const away = m.navigateTo(pinned.state, 'classics', parentOf);
	assert.equal(m.isExpanded(away.state, 'viva'), true);
	assert.deepEqual(away.state.pins, { viva: true });

	const closed = m.toggleChevron(away.state, 'viva', 'classics');
	assert.deepEqual(closed.state.pins, { viva: false });
	assert.equal(m.isExpanded(m.clickFolder(closed.state, 'viva', 'viva-all').state, 'viva'), false);
});

test('a parent loop in navigateTo ends instead of spinning', () => {
	const loop = { a: 'b', b: 'a' };
	const step = m.navigateTo({ expanded: ['a', 'viva'], pins: {} }, 'a', (id) => loop[id] ?? null);
	assert.deepEqual(step.state.expanded, ['a']);
});

test('creating a child in a folder pinned closed pins it open, so the new row shows', () => {
	const closed = { expanded: [], pins: { viva: false } };
	const opened = m.openForNewChild(closed, 'viva');
	assert.equal(m.isExpanded(opened, 'viva'), true);
	assert.deepEqual(opened.pins, { viva: true });

	const unpinned = m.openForNewChild(m.EMPTY_FOLDER_EXPAND, 'viva');
	assert.equal(m.isExpanded(unpinned, 'viva'), true);
	assert.deepEqual(unpinned.pins, { viva: true });

	const pinnedOpen = { expanded: [], pins: { viva: true } };
	assert.equal(m.openForNewChild(pinnedOpen, 'viva'), pinnedOpen);
});

test('a folder you created into stays open after navigating to All Tracks', () => {
	const clicked = m.clickFolder(m.EMPTY_FOLDER_EXPAND, 'viva', 'viva-all').state;
	const created = m.openForNewChild(clicked, 'viva');
	const away = m.navigateTo(created, 'all-tracks', () => null);
	assert.equal(m.isExpanded(away.state, 'viva'), true);
});
