import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { chromium } from 'playwright';
import { transform } from 'esbuild';
import { compile, compileModule } from 'svelte/compiler';

import { build } from './esbuild-tsconfig.mjs';
import { viteUrlSuffixPlugin } from './vite-url-suffix-plugin.mjs';

const FRONTEND_ROOT = fileURLToPath(new URL('../../', import.meta.url));
const LIB_ROOT = fileURLToPath(new URL('../../src/lib', import.meta.url));
const HARNESS_URL = 'http://suggest-next-recovery.harness.test/';

let browser;
let bundle;

/** Client-compile every real Svelte component and rune module reached by the strip. */
const svelteClientPlugin = {
	name: 'suggest-next-strip-recovery-svelte-client',
	setup(builder) {
		builder.onLoad({ filter: /\.svelte\.ts$/ }, async ({ path }) => {
			const typed = await transform(readFileSync(path, 'utf8'), {
				loader: 'ts',
				sourcefile: path
			});
			const compiled = compileModule(typed.code, {
				generate: 'client',
				filename: path.replace(/\.ts$/, '.js')
			});
			return { contents: compiled.js.code, loader: 'js', resolveDir: dirname(path) };
		});
		builder.onLoad({ filter: /\.svelte$/ }, ({ path }) => {
			const compiled = compile(readFileSync(path, 'utf8'), {
				filename: path,
				generate: 'client',
				css: 'injected'
			});
			return { contents: compiled.js.code, loader: 'js', resolveDir: dirname(path) };
		});
	}
};

before(async () => {
	assert.ok(
		existsSync(chromium.executablePath()),
		'Missing Chromium; run pnpm exec playwright install chromium in apps/webui/frontend'
	);

	const harnessSource = `
import SuggestNextStrip from '$lib/components/rb/SuggestNextStrip.svelte';
import { flushSync, mount, unmount } from 'svelte';

let component;
const callbackLog = [];
let props = $state({
  stableId: null,
  sessionIds: ['library-session'],
  topN: 8,
  targetLabel: 'CH 2',
  playTargetLabel: 'CH 2'
});

props.oncandidates = (candidates) => {
  callbackLog.push(JSON.parse(JSON.stringify(candidates)));
};

window.suggestNextStripHarness = {
  callbacks: callbackLog,
  mount(stableId) {
    props.stableId = stableId;
    flushSync(() => {
      component = mount(SuggestNextStrip, {
        target: document.getElementById('target'),
        props
      });
    });
  },
  setStableId(stableId) {
    props.stableId = stableId;
    flushSync();
  },
  async unmount() {
    if (component) await unmount(component);
    component = undefined;
  }
};`;
	const compiledHarness = compileModule(harnessSource, {
		generate: 'client',
		filename: 'suggest-next-strip-recovery-harness.svelte.js'
	});
	const result = await build({
		stdin: {
			contents: compiledHarness.js.code,
			resolveDir: FRONTEND_ROOT,
			loader: 'js',
			sourcefile: 'suggest-next-strip-recovery-harness.js'
		},
		absWorkingDir: FRONTEND_ROOT,
		alias: { $lib: LIB_ROOT },
		bundle: true,
		conditions: ['browser'],
		define: {
			'import.meta.env.DEV': 'false',
			'import.meta.env.VITE_API_BASE': JSON.stringify('https://suggest-next-recovery.harness.test')
		},
		format: 'iife',
		logLevel: 'silent',
		platform: 'browser',
		plugins: [viteUrlSuffixPlugin, svelteClientPlugin],
		target: 'es2022',
		write: false
	});
	bundle = result.outputFiles[0].text;
	browser = await chromium.launch({ headless: true });
});

after(async () => {
	await browser?.close();
});

function current(stableId) {
	return {
		stable_id: stableId,
		title: `Current ${stableId}`,
		artist: 'Current Artist',
		bpm: 128,
		key_camelot: '8A',
		energy: 7
	};
}

function candidate(stableId, title, artist, energy) {
	return {
		stable_id: stableId,
		title,
		artist,
		bpm: 128,
		key_camelot: '8A',
		energy,
		score: 0.9,
		rationale_tags: ['pair_key'],
		rationale_numbers: { bpm_delta: 0 },
		explain_text: `${title} follows the current track`
	};
}

// These response bodies are synthesized dependency fixtures, not captured recommendation results.
function suggestion(stableId, candidates) {
	return {
		current: current(stableId),
		context_source: 'library',
		context_size: 4,
		candidates,
		pressure: {
			score: 0.5,
			cue: 'unknown',
			scored_tracks: 4,
			skipped_unknown: 0,
			cue_label: 'Unknown',
			advisory: '',
			limitation: ''
		}
	};
}

function publicCandidate({
	stable_id,
	title,
	artist,
	bpm,
	key_camelot,
	energy,
	rationale_tags,
	explain_text
}) {
	return {
		stable_id,
		title,
		artist,
		bpm,
		key_camelot,
		energy,
		rating: null,
		rationale_tags: [...rationale_tags],
		explain_text
	};
}

async function mountStrip(t, queue) {
	const page = await browser.newPage();
	const pageErrors = [];
	page.on('pageerror', (error) => pageErrors.push(error.message));

	let mounted = false;
	t.after(async () => {
		try {
			if (mounted) await page.evaluate(() => window.suggestNextStripHarness.unmount());
		} finally {
			await page.close();
		}
		assert.deepEqual(pageErrors, [], 'the mounted strip must not throw browser errors');
	});

	await page.addInitScript(() => {
		const queue = [];
		const requests = [];
		const unexpected = [];
		let deferredResolve;
		const makeResponse = (entry) =>
			new Response(JSON.stringify(entry.body), {
				status: entry.status,
				headers: { 'content-type': 'application/json' }
			});

		window.suggestNextFetchHarness = {
			requests,
			unexpected,
			configure(entries) {
				queue.push(...entries);
			},
			resolveDeferred() {
				if (!deferredResolve) return false;
				const resolve = deferredResolve;
				deferredResolve = undefined;
				resolve();
				return true;
			},
			deferredPending() {
				return deferredResolve !== undefined;
			},
			remaining() {
				return queue.length;
			}
		};

		window.fetch = async (input, init) => {
			const request = input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			if (request.method !== 'POST' || url.pathname !== '/api/v1/copilot/suggest-next') {
				unexpected.push({ method: request.method, pathname: url.pathname });
				throw new Error(`unexpected fetch: ${request.method} ${url.pathname}`);
			}
			let body;
			try {
				body = await request.clone().json();
			} catch (error) {
				unexpected.push({
					method: request.method,
					pathname: url.pathname,
					reason: 'request body is not valid JSON',
					error: error instanceof Error ? error.message : String(error)
				});
				throw error;
			}
			const entry = queue.shift();
			if (!entry) {
				unexpected.push({ method: request.method, pathname: url.pathname, reason: 'empty queue' });
				throw new Error('suggest-next fetch queue exhausted');
			}
			requests.push({ method: request.method, pathname: url.pathname, body });
			if (!entry.deferred) return makeResponse(entry);
			return new Promise((resolve) => {
				deferredResolve = () => resolve(makeResponse(entry));
			});
		};
	});

	await page.route(HARNESS_URL, (route) =>
		route.fulfill({
			contentType: 'text/html',
			body: '<!doctype html><div id="target"></div>'
		})
	);
	await page.goto(HARNESS_URL);
	await page.evaluate((entries) => window.suggestNextFetchHarness.configure(entries), queue);
	await page.addScriptTag({ content: bundle });
	assert.equal(
		await page.evaluate(() => window.suggestNextStripHarness !== undefined),
		true,
		'the strip harness bundle must load'
	);
	await page.evaluate((stableId) => window.suggestNextStripHarness.mount(stableId), 'track-a');
	mounted = true;
	return page;
}

const candidateA1 = candidate('candidate-a1', 'First Candidate', 'First Artist', 6);
const candidateA2 = candidate('candidate-a2', 'Second Candidate', 'Second Artist', 7);
const candidateC1 = candidate('candidate-c1', 'Recovered Candidate', 'Recovered Artist', 8);
const expectedA = [publicCandidate(candidateA1), publicCandidate(candidateA2)];
const expectedC = [publicCandidate(candidateC1)];

test('suggest-next strip clears stale rows on error and recovers on the next request', async (t) => {
	const page = await mountStrip(t, [
		{ status: 200, body: suggestion('track-a', [candidateA1, candidateA2]) },
		{ status: 500, deferred: true, body: { error: 'boom', message: 'engine exploded' } },
		{ status: 200, body: suggestion('track-c', [candidateC1]) }
	]);

	// [if] the first request succeeds with two candidates [then] the mounted strip shows both and publishes them.
	await page.waitForFunction(
		() =>
			document.querySelectorAll('button.cand-btn').length === 2 &&
			window.suggestNextStripHarness.callbacks.length === 1
	);
	assert.deepEqual(
		await page
			.locator('button.cand-btn')
			.evaluateAll((buttons) => buttons.map((button) => button.getAttribute('data-stable-id'))),
		['candidate-a1', 'candidate-a2']
	);
	assert.deepEqual(await page.locator('button.cand-btn').allTextContents(), [
		'First Candidate · First Artist · E6 pair key',
		'Second Candidate · Second Artist · E7 pair key'
	]);
	assert.equal(await page.locator('[role="alert"]').count(), 0);
	assert.equal(await page.getByText('ranking candidates…').count(), 0);
	assert.deepEqual(
		await page.evaluate(() => window.suggestNextStripHarness.callbacks.at(-1)),
		expectedA
	);

	// [if] the next request is still in flight [then] loading replaces the old tiles immediately.
	await page.evaluate(() => window.suggestNextStripHarness.setStableId('track-b'));
	await page.waitForFunction(
		() =>
			window.suggestNextFetchHarness.requests.length === 2 &&
			document.body.textContent.includes('ranking candidates…')
	);
	assert.equal(await page.locator('button.cand-btn').count(), 0);
	assert.equal(await page.locator('li.cand').count(), 0);
	assert.equal(await page.getByText('First Candidate').count(), 0);
	assert.equal(await page.getByText('Second Candidate').count(), 0);
	assert.equal(await page.locator('[role="alert"]').count(), 0);
	assert.equal(await page.evaluate(() => window.suggestNextFetchHarness.deferredPending()), true);
	assert.equal(
		await page.evaluate(() => window.suggestNextFetchHarness.requests.at(-1).body.stable_id),
		'track-b'
	);

	// [if] the in-flight request fails [then] the strip stays empty, shows the mapped error, and clears callbacks.
	assert.equal(await page.evaluate(() => window.suggestNextFetchHarness.resolveDeferred()), true);
	await page.waitForFunction(
		() =>
			document.querySelector('[role="alert"]') !== null &&
			window.suggestNextStripHarness.callbacks.length === 2
	);
	assert.equal(await page.locator('button.cand-btn').count(), 0);
	assert.equal(await page.locator('li.cand').count(), 0);
	assert.equal(await page.getByText('ranking candidates…').count(), 0);
	assert.equal(
		await page.getByRole('alert').textContent(),
		'suggest-next failed: boom: engine exploded'
	);
	assert.deepEqual(await page.evaluate(() => window.suggestNextStripHarness.callbacks.at(-1)), []);

	// [if] a later request succeeds [then] the error disappears and only the recovered candidate renders.
	await page.evaluate(() => window.suggestNextStripHarness.setStableId('track-c'));
	await page.waitForFunction(
		() =>
			document.querySelectorAll('button.cand-btn').length === 1 &&
			window.suggestNextStripHarness.callbacks.length === 3
	);
	assert.deepEqual(
		await page
			.locator('button.cand-btn')
			.evaluateAll((buttons) => buttons.map((button) => button.getAttribute('data-stable-id'))),
		['candidate-c1']
	);
	assert.equal(await page.getByText('Recovered Candidate').count(), 1);
	assert.equal(await page.getByText('First Candidate').count(), 0);
	assert.equal(await page.getByText('Second Candidate').count(), 0);
	assert.equal(await page.locator('[role="alert"]').count(), 0);
	assert.equal(await page.getByText('ranking candidates…').count(), 0);
	assert.deepEqual(
		await page.evaluate(() => window.suggestNextStripHarness.callbacks.at(-1)),
		expectedC
	);

	assert.deepEqual(
		await page.evaluate(() =>
			window.suggestNextFetchHarness.requests.map((request) => request.body.stable_id)
		),
		['track-a', 'track-b', 'track-c']
	);
	assert.equal(await page.evaluate(() => window.suggestNextFetchHarness.remaining()), 0);
	assert.equal(await page.evaluate(() => window.suggestNextFetchHarness.deferredPending()), false);
	assert.deepEqual(await page.evaluate(() => window.suggestNextFetchHarness.unexpected), []);
});
