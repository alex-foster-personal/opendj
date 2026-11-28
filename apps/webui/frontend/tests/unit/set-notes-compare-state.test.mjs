/**
 * #11590: compare selection invalidates rendered rows and in-flight lookups.
 * Runs the real client component; only the library lookup dependency is doubled.
 * SET_NOTES_COMPARE_BROWSER=webkit exercises WebKit; browsers are required.
 */
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { basename, dirname, join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { chromium, webkit } from 'playwright';
import { compile } from 'svelte/compiler';

import { build } from './esbuild-tsconfig.mjs';

const FRONTEND_ROOT = fileURLToPath(new URL('../../', import.meta.url));
const BROWSER_NAME = process.env.SET_NOTES_COMPARE_BROWSER ?? 'chromium';
const WRAPPER = `
<script>
  import TrackCompare from '$lib/set-notes/TrackCompare.svelte';
  let ids = $state([]);
  export function select(next) { ids = next; }
</script>
<TrackCompare {ids} left={10} top={20} />`;
let browser;
let bundle;

before(async () => {
	assert.ok(['chromium', 'webkit'].includes(BROWSER_NAME), 'unknown compare browser');
	const engine = BROWSER_NAME === 'chromium' ? chromium : webkit;
	assert.ok(existsSync(engine.executablePath()), `Missing ${BROWSER_NAME} browser`);
	const result = await build({
		stdin: {
			contents: `export { default as Wrapper } from 'compare-wrapper';
export { mount, unmount, flushSync, tick } from 'svelte';`,
			resolveDir: FRONTEND_ROOT,
			loader: 'js'
		},
		alias: { $lib: join(FRONTEND_ROOT, 'src/lib') },
		bundle: true,
		platform: 'browser',
		conditions: ['browser'],
		format: 'esm',
		write: false,
		plugins: [
			{
				name: 'compare-client-with-controlled-lookup',
				setup(builder) {
					builder.onResolve({ filter: /^compare-wrapper$/ }, () => ({
						path: 'CompareWrapper.svelte',
						namespace: 'compare-wrapper'
					}));
					builder.onLoad({ filter: /.*/, namespace: 'compare-wrapper' }, () => ({
						contents: compile(WRAPPER, { generate: 'client' }).js.code,
						loader: 'js',
						resolveDir: FRONTEND_ROOT
					}));
					builder.onResolve({ filter: /^\.\/store\.svelte$/ }, ({ importer }) =>
						basename(importer) === 'TrackCompare.svelte'
							? { path: 'lookup', namespace: 'compare-lookup' }
							: undefined
					);
					builder.onLoad({ filter: /.*/, namespace: 'compare-lookup' }, () => ({
						contents: 'export const lookupTrack = id => window.compareLookup(id);',
						loader: 'js'
					}));
					builder.onLoad({ filter: /\.svelte$/ }, async ({ path }) => ({
						contents: compile(await readFile(path, 'utf8'), {
							filename: path,
							generate: 'client',
							css: 'injected'
						}).js.code,
						loader: 'js',
						resolveDir: dirname(path)
					}));
				}
			}
		]
	});
	bundle = result.outputFiles[0].text;
	browser = await engine.launch({ headless: true });
});

after(async () => browser?.close());

async function mountCompare(t) {
	const page = await browser.newPage();
	const errors = [];
	page.on('pageerror', (error) => errors.push(error.message));
	t.after(async () => {
		try {
			await page.evaluate(() => window.compareHarness.unmount());
		} finally {
			await page.close();
		}
		assert.deepEqual(errors, [], 'no browser errors, including after unmount');
	});
	await page.setContent('<!doctype html><html><body></body></html>');
	// Import the compiled component and its real client runtime inside the browser.
	await page.addScriptTag({
		type: 'importmap',
		content: JSON.stringify({
			imports: { svelte: `data:text/javascript;base64,${Buffer.from(bundle).toString('base64')}` }
		})
	});
	await page.evaluate(async () => {
		const { Wrapper, mount, unmount, flushSync, tick } = await import('svelte');
		let component;
		const requests = [];
		window.compareLookup = (id) =>
			new Promise((resolve, reject) => {
				requests.push({ id, resolve, reject, settled: false });
			});
		const snapshot = () => ({
			rows: [...document.querySelectorAll('.sn-compare-name')].map((el) => el.title),
			text: document.querySelector('.sn-compare')?.textContent ?? '',
			pair: document.querySelector('.sn-compare-pair')?.textContent ?? null,
			error: document.querySelector('.sn-compare-error')?.textContent ?? null,
			calls: requests.map((request) => request.id)
		});
		window.compareHarness = {
			select(ids) {
				flushSync(() => component.select(ids));
				return snapshot();
			},
			snapshot,
			async settle(id, value, error = false) {
				const request = requests.find((request) => request.id === id && !request.settled);
				if (!request) throw new Error('No pending lookup for ' + id);
				request.settled = true;
				if (error) request.reject(new Error(value));
				else request.resolve(value);
				await tick();
				await tick();
				flushSync();
				return snapshot();
			},
			async unmount() {
				if (component) {
					await unmount(component);
					component = null;
				}
			}
		};
		flushSync(() => {
			component = mount(Wrapper, { target: document.body });
		});
	});
	return page;
}

const select = (page, ids) => page.evaluate((ids) => window.compareHarness.select(ids), ids);
const snapshot = (page) => page.evaluate(() => window.compareHarness.snapshot());
const settle = (page, id, value, error = false) =>
	page.evaluate(
		([id, value, error]) => window.compareHarness.settle(id, value, error),
		[id, value, error]
	);
// Synthetic metadata used only by this component test's library dependency.
const track = (title, bpm = 120, key = '8A') => ({ title, bpm, key });

test('selection immediately clears rows and pair metrics until the current lookup resolves', async (t) => {
	const page = await mountCompare(t);
	await select(page, ['a', 'b', 'ignored']);
	await settle(page, 'a', track('Imaginary Teapot'));
	let state = await settle(page, 'b', track('Imaginary Moon', 126, '9A'));
	assert.deepEqual(state.calls, ['a', 'b'], 'first-two cap');
	assert.deepEqual(state.rows, ['Imaginary Teapot', 'Imaginary Moon']);
	assert.match(state.pair, /\+6\.0 BPM/);
	assert.match(state.pair, /keys mix/);
	assert.equal(
		await page.locator('.sn-compare-pair span').first().getAttribute('title'),
		"Second song's BPM minus the first's: +5.0% of the first"
	);
	state = await select(page, ['c', 'd']);
	assert.deepEqual(state.rows, [], 'old rows disappear in the selection flush');
	assert.equal(state.pair, null);
	await settle(page, 'c', track('Invented Orbit', 100, '1A'));
	state = await settle(page, 'd', track('Invented Rocket', 90, '8A'));
	assert.deepEqual(state.rows, ['Invented Orbit', 'Invented Rocket']);
	assert.match(state.pair, /-10\.0 BPM/);
	assert.match(state.pair, /keys clash/);
});

test('a new selection immediately clears a prior error', async (t) => {
	const page = await mountCompare(t);
	await select(page, ['failed']);
	assert.match(
		(await settle(page, 'failed', 'lookup unavailable', true)).error,
		/lookup unavailable/
	);
	const pending = await select(page, ['current']);
	assert.equal(pending.error, null, 'old error disappears before a new lookup settles');
	assert.deepEqual(pending.rows, []);
	assert.equal((await settle(page, 'current', track('Imaginary Recovery'))).error, null);
});

test('obsolete successes and failures cannot overwrite a newer selection', async (t) => {
	const page = await mountCompare(t);
	await select(page, ['old-success']);
	await select(page, ['old-error']);
	await select(page, ['new']);
	assert.deepEqual((await settle(page, 'old-success', track('Imaginary Obsolete'))).rows, []);
	await settle(page, 'new', track('Imaginary Current'));
	const state = await settle(page, 'old-error', 'obsolete failure', true);
	assert.deepEqual(state.rows, ['Imaginary Current']);
	assert.equal(state.error, null);
});

test('empty selection clears rows and invalidates pending results', async (t) => {
	const page = await mountCompare(t);
	await select(page, ['shown']);
	await settle(page, 'shown', track('Imaginary Shown'));
	assert.deepEqual((await select(page, [])).rows, []);
	await select(page, ['pending']);
	await select(page, []);
	const state = await settle(page, 'pending', track('Imaginary Late'));
	assert.deepEqual(state.rows, []);
	assert.equal(state.pair, null);
	assert.equal(state.error, null);
});

test('missing tracks and metadata stay unknown', async (t) => {
	const page = await mountCompare(t);
	await select(page, ['missing', 'unknown']);
	await settle(page, 'missing', null);
	let state = await settle(page, 'unknown', track('Imaginary Unknown', null, null));
	assert.deepEqual(state.rows, ['No track missing in this library', 'Imaginary Unknown']);
	assert.equal(state.pair, null);
	assert.match(state.text, /\? BPM/);
	await select(page, ['unknown-one', 'unknown-two']);
	await settle(page, 'unknown-one', track('Invented Unknown One', null, null));
	state = await settle(page, 'unknown-two', track('Invented Unknown Two', null, null));
	assert.match(state.pair, /\? BPM/);
	assert.match(state.pair, /keys \?/);
});

for (const outcome of ['success', 'error']) {
	test(`unmount invalidates a pending ${outcome}`, async (t) => {
		const page = await mountCompare(t);
		await select(page, ['late']);
		await page.evaluate(() => window.compareHarness.unmount());
		await settle(
			page,
			'late',
			outcome === 'success' ? track('Imaginary Unmounted') : 'unmounted failure',
			outcome === 'error'
		);
		const state = await snapshot(page);
		assert.deepEqual(state.rows, []);
		assert.equal(state.error, null);
	});
}
