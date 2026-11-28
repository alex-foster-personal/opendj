// REQ: LIBHY-14440
// Library search empty state with clear-filter recovery (issue #12957).

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const panel = readFileSync(
	path.join(__dirname, '../../src/lib/components/rb/BrowserPanel.svelte'),
	'utf8'
);
const table = readFileSync(
	path.join(__dirname, '../../src/lib/components/rb/browser/TrackTable.svelte'),
	'utf8'
);
// `/library` renders the root Crate Desk page (issue #12949 alias).
const libraryPage = readFileSync(path.join(__dirname, '../../src/routes/+page.svelte'), 'utf8');

/** Strip line + block comments before scanning for real code. */
function stripComments(src) {
	return src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
}

let recovery;

before(async () => {
	recovery = await loadTypeScriptModule(
		'src/lib/components/rb/browser/library-search-empty-recovery.ts'
	);
});

test('[if] text and header filters settle to zero rows [then] Clear filters is offered, [else stop]', () => {
	const offer = recovery.shouldOfferEmptySearchClearFilters({
		searchMode: 'filter',
		loading: false,
		searching: false,
		searchFilterFallbackActive: false,
		visibleCount: 0,
		searchError: null,
		searchText: 'nope',
		hasActiveFilters: true,
		emptyMessage: 'no tracks match the search'
	});
	assert.equal(offer, true);
	assert.equal(
		recovery.shouldOfferEmptySearchClearFilters({
			searchMode: 'filter',
			loading: false,
			searching: false,
			searchFilterFallbackActive: false,
			visibleCount: 0,
			searchError: null,
			searchText: 'nope',
			hasActiveFilters: true,
			emptyMessage:
				'No tracks with known vocals in this list. Vocals requires vocal regions, a vocal lyric verdict, or at least 6 lines of lyrics. Tracks with unknown vocal status are excluded.'
		}),
		false
	);
	const panelSrc = stripComments(panel);
	const tableSrc = stripComments(table);
	assert.match(
		panelSrc,
		/onemptyclear=\{emptySearchClearOffer \? clearFiltersFromEmptyState : undefined\}/
	);
	assert.match(tableSrc, /data-testid="track-table-empty-clear-filters"/);
	assert.match(tableSrc, /aria-label="Clear filters"/);
	assert.match(tableSrc, />\s*Clear filters\s*</);
	assert.match(tableSrc, /\{#if onemptyclear !== undefined\}[\s\S]*Clear filters[\s\S]*\{\/if\}/);
	assert.match(libraryPage, /enterLibraryWorkspace\(\)/);
	assert.match(libraryPage, /CrateDesk\.svelte/);
});

test('[if] the user activates Clear filters [then] search and header filters reset, [else stop]', () => {
	const panelSrc = stripComments(panel);
	assert.match(
		panelSrc,
		/function clearFiltersFromEmptyState\(\): void \{[\s\S]*setRemixesFilter\(false\)[\s\S]*setVocalsFilter\(false\)[\s\S]*setAvailableOfflineFilter\(false\)[\s\S]*setNextOnlyFilter\(false\)[\s\S]*setLibraryKeyFilter\(\[\]\)[\s\S]*setHideBrokenLinks\(false\)[\s\S]*_setSearchNow\(''\)/
	);
	assert.match(panelSrc, /shouldOfferEmptySearchClearFilters/);
	assert.match(panelSrc, /hasActiveLibrarySearchFilters/);
});

test('[if] the search query is active but no header filters are on [then] no Clear filters control, [else stop]', () => {
	const offer = recovery.shouldOfferEmptySearchClearFilters({
		searchMode: 'filter',
		loading: false,
		searching: false,
		searchFilterFallbackActive: false,
		visibleCount: 0,
		searchError: null,
		searchText: 'lonely',
		hasActiveFilters: false,
		emptyMessage: 'no tracks match the search'
	});
	assert.equal(offer, false);
	assert.equal(
		recovery.hasActiveLibrarySearchFilters(
			{
				remixes_filter: false,
				vocals_filter: false,
				available_offline_filter: false,
				library_key_filter: [],
				next_only_filter: false
			},
			false
		),
		false
	);
	const tableSrc = stripComments(table);
	assert.match(
		tableSrc,
		/\{#if onemptyclear !== undefined\}[\s\S]*\{\/if\}/,
		'clear control stays gated on onemptyclear'
	);
});
