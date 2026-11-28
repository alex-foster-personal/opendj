// requirement: LIBM-16515
// [if] the playlist menu has no Export as M3U8, CSV or rekordbox XML item on its GET export route [then] broken
// [if] the library source menu has no Export collection as rekordbox XML on GET /api/v1/library/export.xml [then] broken
// [if] a download URL does not name its export route with the id encoded [then] broken
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let exporter;
let registry;
let commands;

before(async () => {
	exporter = await loadTypeScriptModule('src/lib/rb/library-file-export.ts');
	registry = await loadTypeScriptModule('src/lib/context-menu/registry.ts');
	commands = await loadTypeScriptModule('src/lib/context-menu/commands.ts');
});

test('if a playlist export URL does not name its route with the id encoded then broken', () => {
	assert.equal(
		exporter.playlistExportUrl('pl 1/x', 'm3u8', ''),
		'/api/v1/playlists/pl%201%2Fx/export.m3u8'
	);
	assert.equal(
		exporter.playlistExportUrl('p', 'csv', 'http://d:1'),
		'http://d:1/api/v1/playlists/p/export.csv'
	);
	assert.equal(exporter.playlistExportUrl('p', 'xml', ''), '/api/v1/playlists/p/export.xml');
	assert.equal(exporter.collectionXmlExportUrl(''), '/api/v1/library/export.xml');
});

test('if downloadFrom does not click a download link on the URL then broken', () => {
	const clicked = [];
	const link = {
		click() {
			clicked.push({ href: this.href, download: this.download });
		},
		remove() {}
	};
	const doc = { createElement: () => link, body: { appendChild: () => {} } };
	exporter.downloadFrom('/api/v1/library/export.xml', doc);
	assert.deepEqual(clicked, [{ href: '/api/v1/library/export.xml', download: '' }]);
});

const PLAYLIST_ITEMS = [
	[
		'export-m3u8',
		'Export as M3U8',
		'playlist.export_m3u8',
		'/api/v1/playlists/{playlist_id}/export.m3u8',
		'm3u8'
	],
	[
		'export-csv',
		'Export as CSV',
		'playlist.export_csv',
		'/api/v1/playlists/{playlist_id}/export.csv',
		'csv'
	],
	[
		'export-xml',
		'Export as rekordbox XML',
		'playlist.export_xml',
		'/api/v1/playlists/{playlist_id}/export.xml',
		'rekordbox-xml'
	]
];

test('if the playlist menu lacks an export item with its GET route and CLI twin then broken', () => {
	const items = registry.menuFor({ kind: 'playlist' }, { forbidDuplicates: false });
	const ids = items.map((entry) => entry.id);
	for (const [id, label, command, path, format] of PLAYLIST_ITEMS) {
		const item = items.find((entry) => entry.id === id);
		assert.ok(item, `${id} present`);
		assert.equal(item.label, label);
		assert.equal(item.command, command);
		assert.ok(ids.indexOf(id) > ids.indexOf('export-text'), `${id} sits after Export as text`);
		assert.deepEqual(commands.MENU_COMMANDS[command], {
			via: 'http',
			method: 'GET',
			path,
			cli: `opendj playlist export <playlist_id> --format ${format}`
		});
	}
});

test('if the library source menu lacks Export collection as rekordbox XML then broken', () => {
	const items = registry.menuFor({ kind: 'library-source' }, {});
	const item = items.find((entry) => entry.id === 'source-export-xml');
	assert.ok(item, 'source-export-xml present');
	assert.equal(item.label, 'Export collection as rekordbox XML');
	assert.deepEqual(commands.MENU_COMMANDS[item.command], {
		via: 'http',
		method: 'GET',
		path: '/api/v1/library/export.xml',
		cli: 'opendj library export --format rekordbox-xml --out <file>'
	});
});
