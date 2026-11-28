// requirement: PERF-15705
/**
 * PERF-MON16 round 9: the engine publishes library.changed kind sampler when a launch's kept
 * catalogue was revalidated and differed (or a slot changed anywhere); the edge sampler lists again.
 *
 * Regression lines:
 * - if a sampler change event leaves a loaded sampler on the old listing then broken
 * - if a sampler change event lists before the sampler has loaded once then broken
 * - if the store stops subscribing to library.changed kind sampler then broken
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

let ui;
before(async () => {
	ui = (
		await loadSvelteSsrModule("export * as ui from '$lib/player/sampler/sampler-store.svelte';")
	).ui;
});

function countingFetch() {
	const urls = [];
	ui.setSamplerFetch(async (input) => {
		urls.push(String(input));
		return new Response(
			JSON.stringify({ slots: [], total: 0, skipped_no_grid: 0, rekordbox: 'ok' }),
			{
				status: 200,
				headers: { 'content-type': 'application/json' }
			}
		);
	});
	return urls;
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

test('a sampler change event lists a loaded sampler again', async () => {
	const urls = countingFetch();
	ui.sampler.loaded = true;
	ui.relistSamplerOnChange();
	await settle();
	assert.ok(
		urls.some((u) => u.includes('/slots?')),
		`expected a GET /slots after the change event, saw ${JSON.stringify(urls)}`
	);
});

test('a sampler change event before the first load lists nothing', async () => {
	const urls = countingFetch();
	ui.sampler.loaded = false;
	ui.relistSamplerOnChange();
	await settle();
	assert.deepEqual(urls, []);
});

test('the store follows library.changed kind sampler with that action', () => {
	const source = readFileSync('src/lib/player/sampler/sampler-store.svelte.ts', 'utf8');
	assert.match(source, /subscribeKind\('sampler', relistSamplerOnChange\)/);
	assert.match(source, /stopSamplerEvents\(\);/, 'the teardown unsubscribes');
});
