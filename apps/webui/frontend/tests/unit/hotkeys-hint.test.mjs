/** Issue #15679: real hint helper, mounted Svelte pill and overlay state.
 * Setup HTTP responses below are synthesized dependency data, not release evidence.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { after, afterEach, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { transformSync } from 'esbuild';
import { chromium } from 'playwright';
import { compile, compileModule } from 'svelte/compiler';
import { build } from './esbuild-tsconfig.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';
import { viteUrlSuffixPlugin } from './vite-url-suffix-plugin.mjs';

const root = fileURLToPath(new URL('../..', import.meta.url));
const helperPath = 'src/lib/components/rb/hotkeys/hotkeys-hint.ts';
const originalStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
let hint;
let browser;
let bundle;

function installStorage(storage) {
	Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: storage });
}

function memoryStorage() {
	const items = new Map();
	return {
		getItem: (key) => items.get(key) ?? null,
		setItem: (key, value) => items.set(key, String(value))
	};
}

before(async () => {
	hint = await loadTypeScriptModule(helperPath);
});

afterEach(() => {
	if (originalStorage) Object.defineProperty(globalThis, 'localStorage', originalStorage);
	else delete globalThis.localStorage;
});

test('if wizard, dev mode or seen differs from false then the hint is suppressed', () => {
	for (const should_show_wizard of [false, true, undefined]) {
		for (const dev_mode of [false, true, undefined]) {
			for (const seen of [false, true, undefined]) {
				assert.equal(
					hint.shouldShowHotkeysHint({ should_show_wizard, dev_mode }, seen),
					should_show_wizard === false && dev_mode === false && seen === false
				);
			}
		}
	}
	assert.equal(hint.shouldShowHotkeysHint(null, false), false);
	assert.equal(
		hint.shouldShowHotkeysHint(
			{ should_show_wizard: false, dev_mode: false, dismissed: true },
			false
		),
		true
	);
});

test('if dismissed then the single-key marker survives a new helper import', async () => {
	const storage = memoryStorage();
	installStorage(storage);
	assert.equal(hint.hotkeysHintSeen(), false);
	assert.equal(hint.hotkeysHintSeen(), false, 'checking eligibility must not consume the hint');
	hint.markHotkeysHintSeen();
	assert.equal(storage.getItem(hint.HOTKEYS_HINT_SEEN_KEY), '1');
	assert.equal(hint.hotkeysHintSeen(), true);
	const reloaded = await loadTypeScriptModule(helperPath);
	assert.equal(reloaded.hotkeysHintSeen(), true);
	assert.equal(
		reloaded.shouldShowHotkeysHint(
			{ should_show_wizard: false, dev_mode: false },
			reloaded.hotkeysHintSeen()
		),
		false
	);
});

test('if storage is absent or throws on access, read or write then hide without throwing', () => {
	const denied = () => {
		throw new Error('storage denied');
	};
	delete globalThis.localStorage;
	assert.equal(hint.hotkeysHintSeen(), true);
	assert.doesNotThrow(() => hint.markHotkeysHintSeen());
	Object.defineProperty(globalThis, 'localStorage', { configurable: true, get: denied });
	assert.equal(hint.hotkeysHintSeen(), true);
	assert.doesNotThrow(() => hint.markHotkeysHintSeen());
	for (const storage of [
		{ getItem: denied, setItem: denied },
		{ getItem: () => null, setItem: denied }
	]) {
		installStorage(storage);
		assert.equal(hint.hotkeysHintSeen(), true);
		assert.doesNotThrow(() => hint.markHotkeysHintSeen());
	}
	const storage = memoryStorage();
	installStorage(storage);
	assert.equal(hint.hotkeysHintSeen(), false);
	storage.setItem = denied;
	assert.doesNotThrow(() => hint.markHotkeysHintSeen());
	assert.equal(hint.hotkeysHintSeen(), true);
});

// Compile the component and rune modules into ONE real client runtime.
async function prepareClient() {
	const result = await build({
		absWorkingDir: root,
		stdin: {
			contents: `import { mount, unmount, flushSync } from 'svelte';
import Pill from './src/lib/components/rb/hotkeys/HotkeysHintPill.svelte';
import { showHotkeysOverlay, hideHotkeysOverlay } from './src/lib/components/rb/hotkeys/hotkeys-overlay.svelte';
import { hotkeysHintSeen, HOTKEYS_HINT_SEEN_KEY } from './${helperPath}';
let component;
window.hintHarness = {
 mount() { flushSync(() => { component = mount(Pill, { target: document.body }); }); },
 async unmount() { await unmount(component); },
 open() { flushSync(showHotkeysOverlay); },
 close() { flushSync(hideHotkeysOverlay); },
 seen: hotkeysHintSeen,
 key: HOTKEYS_HINT_SEEN_KEY
};`,
			resolveDir: root
		},
		alias: { $lib: `${root}/src/lib` },
		define: { 'import.meta.env': '{}' },
		bundle: true,
		conditions: ['browser'],
		format: 'iife',
		platform: 'browser',
		write: false,
		plugins: [
			viteUrlSuffixPlugin,
			{
				name: 'hotkeys-hint-client',
				setup(builder) {
					builder.onLoad({ filter: /\.svelte\.ts$/ }, ({ path }) => ({
						contents: compileModule(
							transformSync(readFileSync(path, 'utf8'), { loader: 'ts' }).code,
							{ filename: path, generate: 'client' }
						).js.code,
						resolveDir: dirname(path)
					}));
					builder.onLoad({ filter: /\.svelte$/ }, ({ path }) => ({
						contents: compile(readFileSync(path, 'utf8'), {
							filename: path,
							generate: 'client',
							css: 'injected'
						}).js.code,
						resolveDir: dirname(path)
					}));
				}
			}
		]
	});
	bundle = result.outputFiles[0].text;
	browser = await chromium.launch({ headless: true });
}

after(async () => {
	await browser?.close();
});

async function openClient(t, status = { should_show_wizard: false, dev_mode: false }) {
	if (!browser) await prepareClient();
	const page = await browser.newPage({ viewport: { width: 360, height: 640 } });
	page.setDefaultTimeout(5_000);
	const errors = [];
	page.on('pageerror', (error) => errors.push(error.message));
	t.after(async () => {
		await page.close();
		assert.deepEqual(errors, []);
	});
	await page.route('http://hint.test/**', async (route) => {
		const path = new URL(route.request().url()).pathname;
		if (path === '/api/v1/setup/status') {
			await route.fulfill({ json: typeof status === 'function' ? await status() : status });
		} else if (path === '/api/v1/health') {
			await route.fulfill({
				json: { contract_rev: '1', engine_version: 'test', boot_id: 'hint-test' }
			});
		} else {
			await route.fulfill({
				contentType: 'text/html',
				body: '<!doctype html><html><body></body></html>'
			});
		}
	});
	await page.goto('http://hint.test/');
	await page.addScriptTag({ content: bundle });
	return page;
}

test('if Dismiss is clicked then the mounted hint disappears permanently and fits a narrow screen', async (t) => {
	const page = await openClient(t);
	await page.evaluate(() => window.hintHarness.mount());
	const pill = page.getByTestId('hotkeys-hint');
	await pill.waitFor();
	assert.match(await pill.textContent(), /Press \? for shortcuts, Space plays/);
	const box = await pill.boundingBox();
	assert.ok(box.x >= 0 && box.x + box.width <= 360);
	assert.equal(await page.evaluate(() => document.activeElement === document.body), true);
	await page.getByRole('button', { name: 'Dismiss', exact: true }).click();
	assert.equal(await pill.count(), 0);
	assert.equal(await page.evaluate(() => window.hintHarness.seen()), true);
	await page.evaluate(async () => {
		await window.hintHarness.unmount();
		window.hintHarness.mount();
	});
	assert.equal(await pill.count(), 0);
	await page.reload();
	await page.addScriptTag({ content: bundle });
	await page.evaluate(() => window.hintHarness.mount());
	assert.equal(await pill.count(), 0);
});

test('if the real overlay opens then the mounted pill is consumed, including an initially open overlay', async (t) => {
	for (const initiallyOpen of [false, true]) {
		const page = await openClient(t);
		if (initiallyOpen) await page.evaluate(() => window.hintHarness.open());
		await page.evaluate(() => window.hintHarness.mount());
		if (!initiallyOpen) {
			await page.getByTestId('hotkeys-hint').waitFor();
			await page.evaluate(() => window.hintHarness.open());
		}
		await page.waitForFunction(() => window.hintHarness.seen());
		assert.equal(await page.getByTestId('hotkeys-hint').count(), 0);
		await page.evaluate(async () => {
			window.hintHarness.close();
			await window.hintHarness.unmount();
			window.hintHarness.mount();
		});
		assert.equal(await page.getByTestId('hotkeys-hint').count(), 0);
	}
});

test(
	'if status arrives after unmount then it cannot show or consume the hint',
	{ timeout: 15_000 },
	async (t) => {
		let answer;
		const pending = new Promise((resolve) => {
			answer = resolve;
		});
		const page = await openClient(t, () => pending);
		const request = page.waitForRequest('**/api/v1/setup/status');
		await page.evaluate(() => window.hintHarness.mount());
		await request;
		await page.evaluate(() => window.hintHarness.unmount());
		answer({ should_show_wizard: false, dev_mode: false });
		assert.equal(await page.getByTestId('hotkeys-hint').count(), 0);
		assert.equal(await page.evaluate(() => window.hintHarness.seen()), false);
	}
);

test('if setup is unfinished or development mode then the mounted pill stays hidden', async (t) => {
	for (const status of [
		{ should_show_wizard: true, dev_mode: false },
		{ should_show_wizard: false, dev_mode: true }
	]) {
		const page = await openClient(t, status);
		const response = page.waitForResponse('**/api/v1/setup/status');
		await page.evaluate(() => window.hintHarness.mount());
		await response;
		assert.equal(await page.getByTestId('hotkeys-hint').count(), 0);
		assert.equal(await page.evaluate(() => window.hintHarness.seen()), false);
	}
});

test('if storage becomes unwritable after mounting then Dismiss still hides without a page error', async (t) => {
	const page = await openClient(t);
	await page.evaluate(() => window.hintHarness.mount());
	await page.getByTestId('hotkeys-hint').waitFor();
	await page.evaluate(() => {
		Storage.prototype.setItem = () => {
			throw new Error('storage denied');
		};
	});
	await page.getByRole('button', { name: 'Dismiss', exact: true }).click();
	assert.equal(await page.getByTestId('hotkeys-hint').count(), 0);
});
