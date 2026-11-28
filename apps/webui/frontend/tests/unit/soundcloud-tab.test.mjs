/**
 * SC-16800: the SoundCloud rail tab's data layer and the rail entry.
 * if the tab shows rows when the API is not set up then broken
 * if a read_tracks refusal is swallowed into an empty list then broken
 * if the rail has no SoundCloud entry then broken
 * -Claude
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';
import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

const API_BASE = 'https://soundcloud-tab.example.test';
let api;
let ssr;

before(async () => {
	api = await loadTypeScriptModule('src/lib/soundcloud/soundcloud-api.ts', {
		viteApiBase: API_BASE
	});
	ssr = await loadSvelteSsrModule(
		"export { default as Rail } from '$lib/components/rb/browser/IconRail.svelte'; export { render } from 'svelte/server';"
	);
});

function replies(calls, bodies) {
	return async (url, init) => {
		calls.push(`${init?.method ?? 'GET'} ${String(url).replace(API_BASE, '')}`);
		const [status, body] = bodies.shift();
		return new Response(JSON.stringify(body), {
			status,
			headers: { 'Content-Type': 'application/json' }
		});
	};
}

const status = (over = {}) => ({
	configured: true,
	missing: [],
	signed_in: true,
	username: 'alexfdj',
	permalink_url: null,
	redirect_uri: null,
	registration_url: 'https://soundcloud.com/you/apps',
	...over
});

test('[if] the API app is missing or signed out [then] the mode says set up or sign in, not a list', () => {
	assert.deepEqual(
		api.modeFor(status({ configured: false, missing: ['OPENDJ_SOUNDCLOUD_CLIENT_ID'] })),
		{
			kind: 'set-up',
			missing: ['OPENDJ_SOUNDCLOUD_CLIENT_ID'],
			registrationUrl: 'https://soundcloud.com/you/apps'
		}
	);
	assert.equal(api.modeFor(status({ signed_in: false })).kind, 'sign-in');
	assert.equal(api.modeFor(status()).kind, 'api');
});

test('[if] signed in [then] the API rows come back with links and play counts', async () => {
	const calls = [];
	const row = {
		id: 'soundcloud:tracks:1',
		title: 'Live set',
		permalink_url: 'https://soundcloud.com/a/b',
		playback_count: 1234,
		favoritings_count: 5,
		created_at: '2026-11-20T10:00:00Z',
		sharing: 'public'
	};
	const list = await api.fetchApiTracks(
		replies(calls, [
			[200, { source: 'api', tracks: [row], next_href: 'https://api.soundcloud.com/next' }]
		])
	);
	assert.deepEqual(calls, ['GET /api/v1/soundcloud/tracks?limit=50']);
	assert.deepEqual(list, { source: 'api', tracks: [row], more: true });
	assert.equal(api.playsLabel(1234), '1.2K');
	assert.equal(api.playsLabel(null), '-');
});

test('[if] the API refuses [then] the error carries the server reason', async () => {
	await assert.rejects(
		api.fetchApiTracks(replies([], [[401, { detail: 'not signed in to SoundCloud' }]])),
		/not signed in/
	);
});

test('[if] the window reads /you/tracks [then] its rows become tab rows; a refusal throws', async () => {
	const calls = [];
	const read = await api.fetchBrowserTracks(
		replies(calls, [
			[202, { command_id: 'c1', op: 'read_tracks' }],
			[200, { state: 'pending', error: null, browser: null }],
			[
				200,
				{
					state: 'succeeded',
					error: null,
					browser: {
						rows: [
							{
								title: 'Mix',
								permalink_url: 'https://soundcloud.com/a/m',
								playback_count: 7,
								private: true
							}
						]
					}
				}
			]
		]),
		async () => {}
	);
	assert.deepEqual(calls, [
		'POST /api/v1/shell/soundcloud-browser',
		'GET /api/v1/shell/soundcloud-browser/c1',
		'GET /api/v1/shell/soundcloud-browser/c1'
	]);
	assert.deepEqual(read.tracks, [
		{
			id: null,
			title: 'Mix',
			permalink_url: 'https://soundcloud.com/a/m',
			playback_count: 7,
			favoritings_count: null,
			created_at: null,
			sharing: 'private'
		}
	]);
	await assert.rejects(
		api.fetchBrowserTracks(
			replies(
				[],
				[
					[202, { command_id: 'c2' }],
					[200, { state: 'failed', error: 'no desktop shell claimed the command', browser: null }]
				]
			),
			async () => {}
		),
		/SoundCloud window: no desktop shell claimed/
	);
});

test('[if] the rail renders [then] it has a SoundCloud entry, lit when its list is open', () => {
	const base = {
		source: 'collection',
		onspotify: () => {},
		oncollection: () => {},
		recordable: false
	};
	const closed = ssr.render(ssr.Rail, { props: base }).body;
	assert.match(closed, /data-testid="rail-soundcloud"/);
	assert.match(closed, /SoundCloud - your sets on SoundCloud/);
	const open = ssr.render(ssr.Rail, { props: { ...base, soundcloudOpen: true } }).body;
	assert.match(
		open,
		/data-testid="rail-soundcloud"[^>]*aria-pressed="true"|aria-pressed="true"[^>]*data-testid="rail-soundcloud"/
	);
});

test('[if] the panel source drops its agent-parity routes [then] broken', () => {
	const source = readFileSync(
		new URL('../../src/lib/soundcloud/soundcloud-api.ts', import.meta.url),
		'utf8'
	);
	assert.match(source, /\/api\/v1\/soundcloud/);
	assert.match(source, /\/api\/v1\/shell\/soundcloud-browser/);
});
