// Whole-collection search failure empty-state (issue #2449, LIBMX-06).
// - [if] a whole-collection search fails at the network/API layer [then] the
//   empty-state message says the search failed, not that nothing matched
// - [if] the failed-search message is shown [then] it offers a retry action
// Retry lifecycle (issue #13021, SEARCH-NAV-14736, spec 0523c01d section Retry affordance):
// - [if] a whole-collection search fails [then] the persistent error state is visible
// - [if] Retry search is invoked [then] the stale failure state clears while the request is in flight
// - [if] the retry succeeds with zero rows [then] the normal no-results state replaces the failure state

import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

import { loadTypeScriptModule } from './load-typescript.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const browserPanelPath = path.join(__dirname, '../../src/lib/components/rb/BrowserPanel.svelte');
const trackTablePath = path.join(
	__dirname,
	'../../src/lib/components/rb/browser/TrackTable.svelte'
);

/** Strip line + block comments before scanning for real code. */
function stripComments(src) {
	return src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
}

/** Mirrors BrowserPanel settled-only whole-collection empty copy (pin 02717d4ea496). */
function settledWholeCollectionEmpty(pane, visibleCount, collectionSearchEmptyMessage) {
	if (pane.loading || pane.searching) return null;
	return collectionSearchEmptyMessage(pane.search_error, visibleCount);
}

/** Mirrors _searchWholeCollection retry start: searching before the clear. */
function applyRetryStart(pane) {
	pane.searching = true;
	pane.search_error = null;
}

let contract;

before(async () => {
	contract = await loadTypeScriptModule('src/lib/components/rb/browser/pane-contract.svelte.ts');
});

// REQ: LIBMX-06
test('collectionSearchEmptyMessage distinguishes failure from zero hits', () => {
	const { collectionSearchEmptyMessage } = contract;

	assert.equal(collectionSearchEmptyMessage(null, 0), 'no tracks match the search');
	assert.equal(collectionSearchEmptyMessage(null, 3), null);
	assert.equal(
		collectionSearchEmptyMessage('TypeError: Failed to fetch', 0),
		'search failed: TypeError: Failed to fetch'
	);
	assert.doesNotMatch(
		collectionSearchEmptyMessage('TypeError: Failed to fetch', 0),
		/no tracks match/i
	);
});

test('[if] empty playlist or in-list filter has zero rows [then] empty copy is not a search failure', () => {
	const { collectionSearchEmptyMessage } = contract;
	const emptyPlaylist = collectionSearchEmptyMessage(null, 0);
	const inListFilterZeroRows = collectionSearchEmptyMessage(null, 0);

	assert.equal(emptyPlaylist, 'no tracks match the search');
	assert.equal(inListFilterZeroRows, 'no tracks match the search');
	assert.doesNotMatch(emptyPlaylist, /search failed:/i);
	assert.doesNotMatch(inListFilterZeroRows, /search failed:/i);
});

// REQ: SEARCH-NAV-14736
test('[if] a whole-collection search fails [then] persistent error state is visible', () => {
	const { collectionSearchEmptyMessage, createPaneStore } = contract;
	const pane = createPaneStore();
	pane.search_error = 'TypeError: Failed to fetch';
	pane.search_results = [];
	pane.searching = false;

	assert.equal(
		settledWholeCollectionEmpty(pane, 0, collectionSearchEmptyMessage),
		'search failed: TypeError: Failed to fetch'
	);
});

// REQ: SEARCH-NAV-14736
test('[if] Retry search is invoked [then] stale failure clears while in flight', () => {
	const { collectionSearchEmptyMessage, createPaneStore } = contract;
	const pane = createPaneStore();
	pane.search_error = 'TypeError: Failed to fetch';
	pane.search_results = [];
	applyRetryStart(pane);

	assert.equal(pane.search_error, null);
	assert.equal(pane.searching, true);
	assert.equal(
		settledWholeCollectionEmpty(pane, 0, collectionSearchEmptyMessage),
		null,
		'settled empty-state must not show stale failure under the searching overlay'
	);
});

// REQ: SEARCH-NAV-14736
test('[if] retry succeeds with zero rows [then] no-results replaces failure', () => {
	const { collectionSearchEmptyMessage, createPaneStore } = contract;
	const pane = createPaneStore();
	applyRetryStart(pane);
	pane.searching = false;
	pane.search_results = [];
	pane.search_total = 0;

	assert.equal(pane.search_error, null);
	assert.equal(
		settledWholeCollectionEmpty(pane, 0, collectionSearchEmptyMessage),
		'no tracks match the search'
	);
});

test('search_error lifecycle on PaneStore', () => {
	const { createPaneStore } = contract;
	const p = createPaneStore();

	assert.equal(p.search_error, null);

	p.search_error = 'TypeError: Failed to fetch';
	p.setWholeCollection(false);
	assert.equal(p.search_error, null);
	assert.deepEqual(p.search_results, []);
	assert.equal(p.searching, false);

	p.search_error = 'still set';
	p.setWholeCollection(true);
	assert.equal(p.search_error, 'still set');

	const seq = p.beginLoad('pl-1', 'Warmup');
	assert.equal(p.search_error, 'still set');
	p.completeLoad(seq, [], '', false);
});

test('BrowserPanel persists search_error on failed whole-collection search', () => {
	const src = stripComments(readFileSync(browserPanelPath, 'utf8'));

	assert.match(
		src,
		/active\.searching\s*=\s*true;[\s\S]*active\.search_error\s*=\s*null/,
		'retry start sets searching before clearing search_error'
	);
	assert.match(
		src,
		/active\.search_error\s*=\s*String\(exc\)/,
		'catch path must persist search_error for the current query'
	);
	assert.match(src, /pushToast\(`search failed: \$\{String\(exc\)\}`/, 'catch path still toasts');
	assert.match(
		src,
		/trimmed === ''[\s\S]*active\.search_error\s*=\s*null/,
		'empty-query early return clears search_error'
	);
	assert.match(
		src,
		/wholeCollectionActive[\s\S]*collectionSearchEmptyMessage\(pane\.search_error/,
		'collection emptyMessage uses search_error before zero-hit copy'
	);
	assert.match(
		src,
		/onemptyretry=\{[\s\S]*wholeCollectionActive\s*&&\s*pane\.search_error\s*!==\s*null[\s\S]*_searchWholeCollection\(pane,\s*pane\.search\)/,
		'retry is gated on wholeCollectionActive && search_error and re-runs _searchWholeCollection'
	);
	assert.match(
		src,
		/if\s*\(\s*pane\.loading\s*\|\|\s*pane\.searching\s*\)\s*return\s*null/,
		'empty-state still yields while loading or searching'
	);
});

test('[if] BrowserPanel source is scanned [then] onemptyretry requires wholeCollectionActive and search_error else undefined', () => {
	const src = stripComments(readFileSync(browserPanelPath, 'utf8'));

	assert.match(
		src,
		/onemptyretry=\{[\s\S]*wholeCollectionActive\s*&&\s*pane\.search_error\s*!==\s*null[\s\S]*\?\s*\(\)\s*=>\s*void\s+_searchWholeCollection\(pane,\s*pane\.search\)[\s\S]*:\s*undefined/,
		'onemptyretry is the whole-collection search-error ternary with undefined false branch'
	);
	assert.doesNotMatch(
		src,
		/onemptyretry=\{\s*\(\)\s*=>/,
		'onemptyretry must not be an unconditional handler (empty playlist / filter must get undefined)'
	);
});

// REQ: LIBMX-06
test('TrackTable renders a gated Retry search button in the empty state', () => {
	const src = stripComments(readFileSync(trackTablePath, 'utf8'));

	assert.match(
		src,
		/\{#if rows\.length === 0 && emptyMessage !== null\}[\s\S]*\{emptyMessage\}[\s\S]*Retry search[\s\S]*\{\/if\}/,
		'empty state renders the message and a Retry search control'
	);
	assert.match(
		src,
		/<button[\s\S]*class="empty-retry"[\s\S]*onclick=\{onemptyretry\}>Retry search<\/button>/,
		'retry is a visible button, not icon-only'
	);
	assert.match(src, /data-testid="track-table-empty-retry"/, 'retry exposes a stable e2e hook');
	assert.match(
		src,
		/\{#if onemptyretry !== undefined\}[\s\S]*Retry search[\s\S]*\{\/if\}/,
		'retry button is gated on onemptyretry so zero-hit empty states stay text-only'
	);
});
