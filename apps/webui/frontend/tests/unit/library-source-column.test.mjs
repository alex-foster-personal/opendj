import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, describe, it } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

/**
 * LIBUX-16794: the track table's Source column.
 *
 * [if] the cell does not show the first source's playlist name linked to its page [then] the maintainer cannot find the playlist - broken.
 * [if] a track in several playlists does not show "+N" with every source in the hover [then] the rest are invisible - broken.
 * [if] a non-https URL becomes a link [then] a cell can open an arbitrary scheme - broken.
 * [if] Source is missing from the chooser, hidden by default or not sortable [then] the asked-for column does not show - broken.
 * [if] sources are dropped from playlist or collection wire rows [then] the column is always blank - broken.
 */

let cols;
let sort;
let pane;
let cell;
let wire;
let tips;
let captured;

const OLTF = {
	service: 'spotify',
	source_id: '1GxhwEBSNpxMLoik4WsRuz',
	name: 'OLTF',
	url: 'https://open.spotify.com/playlist/1GxhwEBSNpxMLoik4WsRuz',
	matched_by: 'isrc'
};
const VIVA = {
	...OLTF,
	source_id: '3ePybXpknenC1jErd2gcg8',
	name: 'Viva 26',
	matched_by: 'artist_title'
};
const RB = {
	service: 'rekordbox',
	source_id: 'rekordbox',
	name: 'rekordbox',
	url: null,
	matched_by: 'library'
};

before(async () => {
	cols = await loadTypeScriptModule('src/lib/rb/library-columns.ts');
	sort = await loadTypeScriptModule('src/lib/components/rb/browser/browser-sort-ipc.ts');
	pane = await loadTypeScriptModule('src/lib/components/rb/browser/pane-contract.svelte.ts');
	cell = await loadTypeScriptModule('src/lib/rb/source-cell.ts');
	wire = await loadTypeScriptModule('src/lib/components/rb/browser/browser-row-wire.ts');
	tips = await loadTypeScriptModule('src/lib/rb/column-tips.ts');
	const fixture = fileURLToPath(
		new URL('./fixtures/playlist-pending-availability-captured.json', import.meta.url)
	);
	captured = JSON.parse(readFileSync(fixture, 'utf8')).find(
		(r) => r.file_availability === 'present'
	);
});

describe('library Source column', () => {
	it('shows the first source linked, +N for the rest, every source in the hover', () => {
		const view = cell.sourceCellView({ sources: [OLTF, VIVA] });
		assert.equal(view.first.name, 'OLTF');
		assert.equal(view.first.service, 'spotify');
		assert.equal(view.href, OLTF.url);
		assert.equal(view.extraCount, 1);
		assert.equal(
			view.title,
			'Spotify: OLTF (matched by ISRC)\nSpotify: Viva 26 (matched by artist and title)'
		);
	});

	it('renders nothing for a row with no source, and a link-less name for one with no URL', () => {
		assert.deepEqual(cell.sourceCellView({ sources: [] }), {
			first: null,
			href: null,
			extraCount: 0,
			title: ''
		});
		assert.equal(cell.sourceCellView({}).first, null);
		const rb = cell.sourceCellView({ sources: [RB] });
		assert.equal(rb.first.name, 'rekordbox');
		assert.equal(rb.href, null);
		assert.equal(rb.extraCount, 0);
	});

	it('links only https pages', () => {
		assert.equal(
			cell.safeSourceHref('https://soundcloud.com/a/sets/b'),
			'https://soundcloud.com/a/sets/b'
		);
		assert.equal(cell.safeSourceHref('javascript:alert(1)'), null);
		assert.equal(cell.safeSourceHref('http://example.com'), null);
		assert.equal(cell.safeSourceHref('not a url'), null);
		assert.equal(cell.safeSourceHref(null), null);
	});

	it('sorts by the first source name, case-folded, unsourced rows last both ways', () => {
		assert.ok(sort.BROWSER_SORT_KEYS.includes('source'));
		const rows = [
			{ stable_id: 'viva', title: 'A', sources: [VIVA, OLTF] },
			{ stable_id: 'none', title: 'B', sources: [] },
			{ stable_id: 'oltf', title: 'C', sources: [OLTF] },
			{ stable_id: 'rb', title: 'D', sources: [RB] }
		];
		const ids = (dir) => pane.sortRows(rows, 'source', dir).map((r) => r.stable_id);
		assert.deepEqual(ids(1), ['oltf', 'rb', 'viva', 'none']);
		assert.deepEqual(ids(-1), ['viva', 'rb', 'oltf', 'none']);
	});

	it('is in the chooser, labelled Source, shown by default, with a tip', () => {
		assert.ok(cols.isHideableColumn('source'));
		assert.equal(cols.HIDEABLE_COLUMN_LABELS.source, 'Source');
		assert.ok(!cols.DEFAULT_HIDDEN_LIBRARY_COLUMNS.includes('source'));
		assert.ok(tips.COLUMN_TIPS.source.length > 20);
	});

	it('keeps sources from playlist and collection wire rows', () => {
		const playlist = wire.rowFromPlaylistWire({ ...captured, sources: [OLTF, VIVA] }, 1);
		assert.deepEqual(playlist.sources, [OLTF, VIVA]);
		const { is_streaming: _drop, comments: _comments, ...rest } = captured;
		const listed = wire.rowFromListWire({ ...rest, notes: null, sources: [RB] }, 1);
		assert.deepEqual(listed.sources, [RB]);
		const older = wire.rowFromListWire({ ...rest, notes: null }, 1);
		assert.deepEqual(older.sources, []);
	});
});
