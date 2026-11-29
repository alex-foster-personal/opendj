import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const ORIGIN = 'https://browser-panel.example.test';
const STYLES = ['../../src/app.css', '../../src/lib/rb/theme.css']
	.map((path) => readFileSync(new URL(path, import.meta.url), 'utf8'))
	.join('\n');

// Synthesized daemon payloads: two distinct playlists and rows. The panel, its loaders,
// pane stores, tab projection, controls and CSS all execute unchanged.
const playlists = ['Amber', 'Blue'].map((name) => ({
	playlist_id: name.toLowerCase(),
	name: `${name} set`,
	kind: 'playlist',
	track_count: 1,
	available_count: 1,
	vendor: 'webui',
	parent_id: null,
	created_at: '2026-11-26T00:00:00Z',
	updated_at: '2026-11-26T00:00:00Z'
}));
const tracks = playlists.map((playlist) => ({
	stable_id: `${playlist.playlist_id}-track`,
	title: `${playlist.name} exclusive track`,
	artist: 'Pane regression artist',
	key: '8A',
	bpm: 120,
	rating: 0,
	energy: null,
	energy_source: null,
	energy_reason: 'not analysed',
	duration_ms: 180000,
	genre: null,
	comments: null,
	etag: '"track-1"',
	preview_b64: null,
	preview_max: null,
	file_availability: 'present',
	file_exists: true,
	is_streaming: false,
	has_remote_copy: false,
	cloud_transfer: null,
	quality: null,
	play_count: 0,
	vocals: { status: 'not_analyzed' },
	stems: { status: 'none' },
	has_rb_mapping: false
}));

/** Mount one real component in a fresh context; fail on every unhandled dependency request. */
export async function mountBrowserPanel(browser, bundle, t) {
	const context = await browser.newContext({ viewport: { width: 2000, height: 1000 } });
	const page = await context.newPage();
	const errors = [];
	const unexpected = [];
	page.on('pageerror', (error) => errors.push(error.message));
	let mounted = false;
	t.after(async () => {
		try {
			if (mounted) await page.evaluate(() => browserPanelHarness.unmountPanel());
		} finally {
			await context.close();
		}
		assert.deepEqual(unexpected, [], 'every daemon request needs an explicit dependency response');
		assert.deepEqual(errors, [], 'real BrowserPanel must not throw');
	});
	const prefs = {
		key_notation: 'camelot',
		library_hidden_columns: [],
		library_key_filter: [],
		library_optional_columns: [],
		library_classical_layout: false,
		library_tabs: { tabs: [], active: 0 },
		last_playlist: null,
		hide_broken_links: false
	};
	const responses = new Map([
		['/api/v1/playlists/deleted', []],
		['/api/sets/recorder', { active: false, session_id: null }],
		[
			'/api/v1/playlist-history',
			{ entries: [], limit: 100, cursor: 0, can_undo: false, can_redo: false }
		],
		['/api/v1/rekordbox/folders/plan', { is_noop: true, moves: [], rekordbox_folders: 0 }],
		['/api/v1/playlist-tree/pins', { pins: [] }],
		['/api/v1/playlist-tree/organization', { rows: [] }],
		['/api/v1/usb/volumes', { volumes: [], scanned_at: '2026-11-26T00:00:00Z' }],
		['/api/v1/mytags/catalog', { tags: [] }],
		['/api/v1/mytags/assignments', { tracks: {} }],
		['/api/v1/tag-types', { rows: [] }],
		['/api/v1/offload/config', { configured: false, missing: [] }],
		['/api/v1/works/overlay', { works: {}, members: {}, classical: {} }],
		// The works overlay posts suggestion flags once it has rows (#7901); a slow runner reaches it in-test (#17139).
		['/api/v1/works/suggestion-flags', { member_ids: [] }],
		['/api/v1/ingest/pending', { batches: [] }],
		['/api/v1/taglist', { count: 0, cap: 100, items: [] }],
		['/api/v1/pairings', []],
		[
			'/api/v1/setup/detect/rekordbox',
			{ installed: false, key_available: false, blockers: ['Not installed in test'] }
		],
		['/api/v1/spotify/account/connect', { phase: 'disconnected', detail: null }],
		[
			'/api/v1/reconcile/summary',
			{
				total_tracks: 2,
				total_broken: 0,
				availability: null,
				refreshing: false,
				refresh_error: null
			}
		],
		[
			'/api/v1/ingest/coverage',
			{
				total_tracks: 2,
				on_disk: 2,
				missing: {},
				corrupt: {},
				availability: {},
				done: {},
				terminal: {},
				failed: {},
				pending: {},
				local: {},
				in_cloud: {},
				refreshing: false,
				refresh_error: null
			}
		],
		['/api/v1/library/row-assets', { assets: {}, pending: [] }],
		['/api/v1/tracks/plays:lookup', { rows: [] }],
		['/api/v1/client-events', { accepted: 1 }]
	]);
	await page.route('**/*', async (route) => {
		const request = route.request();
		const url = new URL(request.url());
		const path = url.pathname;
		let body;
		if (path === '/api/v1/client-errors') {
			errors.push(`client error: ${request.postData()}`);
			await route.fulfill({ status: 202, json: { accepted: 1 } });
			return;
		} else if (path === '/ColumnFunnelPopover.css' || path === '/favicon.svg') {
			await route.fulfill({
				path: fileURLToPath(
					new URL(
						`../../${path === '/favicon.svg' ? 'static/favicon.svg' : 'src/lib/components/rb/browser/ColumnFunnelPopover.css'}`,
						import.meta.url
					)
				)
			});
			return;
		} else if (
			['/api/v1/flags', '/api/v1/app-update/status', '/api/v1/update/check'].includes(path)
		) {
			// These unrelated capabilities are explicitly unavailable in this isolated daemon.
			await route.fulfill({
				status: 503,
				json: { detail: { message: 'Unavailable in browser-pane test daemon' } }
			});
			return;
		} else if (responses.has(path)) {
			body = responses.get(path);
		} else if (path === '/') {
			await route.fulfill({
				contentType: 'text/html',
				body: '<!doctype html><div id="target" class="perf-root" style="height:900px"></div>'
			});
			return;
		} else if (path === '/api/v1/ui-prefs') {
			if (request.method() === 'PUT') Object.assign(prefs, request.postDataJSON());
			body = prefs;
		} else if (path === '/api/v1/health') {
			body = { state_db: { tracks: 2, playlists: 2 } };
		} else if (path === '/api/v1/settings') {
			body = {
				groups: [
					{
						items: Object.entries({
							hide_broken_playlist_min_available_tracks: 4,
							anlz_points_default: 38400,
							anlz_points_min: 100,
							anlz_points_max: 38400,
							file_exists_ttl_s: 30
						}).map(([key, value]) => ({ key, value }))
					}
				]
			};
		} else if (path === '/api/v1/playlists') {
			body = playlists.map((playlist) => ({
				...playlist,
				available_count: url.searchParams.get('availability') === 'skip' ? -1 : 1
			}));
		} else if (path === '/api/v1/tracks') {
			body = { items: tracks, total: 2, next_cursor: null };
		} else if (path === '/api/v1/tracks/index') {
			body = { items: tracks, total: 2, revision: 'pane-regression-1' };
		} else if (/^\/api\/v1\/playlists\/(amber|blue)\/tracks$/.test(path)) {
			body = {
				tracks: tracks.filter((track) => track.stable_id.startsWith(path.split('/')[4])),
				total: 1,
				next_offset: null
			};
		} else if (/^\/api\/v1\/tracks\/(amber|blue)-track\/rb-meta$/.test(path)) {
			body = {
				stable_id: path.split('/')[4],
				content_id: null,
				artwork_available: false,
				artwork_status: 'no_image_path',
				file_exists: true,
				file_availability: 'present',
				is_streaming: false
			};
		} else if (/^\/api\/v1\/playlists\/(amber|blue)\/summary$/.test(path)) {
			body = {
				tracks: 1,
				duration_s: 180,
				bpm: { min: 120, median: 120, max: 120, missing: 0 },
				energy: { min: null, max: null, missing: 1 },
				keys: { distinct: 1, missing: 0 },
				unanalysed: 0,
				unavailable: 0
			};
		} else if (/^\/api\/v1\/playlists\/(amber|blue)\/set-summary$/.test(path)) {
			body = {
				playlist_id: path.split('/')[4],
				played_s: 180,
				target_s: null,
				over_s: null,
				skipped: 0,
				skipped_ids: [],
				clashes: [],
				readout: '3 m'
			};
		} else if (/^\/api\/v1\/playlists\/(amber|blue)\/sections$/.test(path)) {
			body = { owner_kind: 'playlist', rows: [] };
		} else if (/^\/api\/v1\/playlists\/(amber|blue)\/sets$/.test(path)) {
			body = { sets: [] };
		} else {
			unexpected.push(`${request.method()} ${url.pathname}${url.search}`);
			await route.fulfill({ status: 500, json: { detail: `Unhandled test dependency: ${path}` } });
			return;
		}
		await route.fulfill({ json: body, headers: { etag: '"pane-regression-1"' } });
	});
	await page.goto(ORIGIN);
	await page.addStyleTag({ content: STYLES });
	await page.addScriptTag({ content: bundle });
	assert.deepEqual(errors, [], 'BrowserPanel bundle must initialize');
	await page.evaluate(() => browserPanelHarness.mountPanel());
	mounted = true;
	await page.getByTestId('playlist-row').filter({ hasText: 'Amber set' }).waitFor();
	return page;
}
