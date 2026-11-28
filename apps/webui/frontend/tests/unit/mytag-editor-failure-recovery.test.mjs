import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { transform } from 'esbuild';
import { chromium } from 'playwright';
import { compile, compileModule } from 'svelte/compiler';

import { build } from './esbuild-tsconfig.mjs';
import { viteUrlSuffixPlugin } from './vite-url-suffix-plugin.mjs';

const FRONTEND_ROOT = fileURLToPath(new URL('../../', import.meta.url));
const LIB_ROOT = fileURLToPath(new URL('../../src/lib', import.meta.url));
const HARNESS_URL = 'http://127.0.0.1:43164/';
const WRAPPER_PATH = 'mytag-editor-recovery-wrapper.svelte';
const WRAPPER_SOURCE = `<script lang="ts">
	import MyTagEditorModal from '$lib/components/rb/MyTagEditorModal.svelte';
	import ToastStack from '$lib/components/rb/ToastStack.svelte';
	import { toasts } from '$lib/stores.svelte';
	import { selectVisibleToasts } from '$lib/toast-tray-policy';

	let { stableIds }: { stableIds: string[] } = $props();
</script>

<!-- The catalog and selected id are synthesized dependency data for this harness. -->
<MyTagEditorModal {stableIds} onclose={() => {}} onapplied={() => {}} />
<ToastStack items={selectVisibleToasts(toasts)} />`;

let browser;
let bundle;

const runeModulePlugin = {
	name: 'mytag-editor-rune-modules',
	setup(builder) {
		builder.onLoad({ filter: /\.svelte\.ts$/ }, async ({ path }) => {
			const typed = await transform(await readFile(path, 'utf8'), {
				loader: 'ts',
				sourcefile: path
			});
			const compiled = compileModule(typed.code, {
				generate: 'client',
				filename: path.replace(/\.ts$/, '.js')
			});
			return {
				contents: compiled.js.code,
				loader: 'js',
				resolveDir: dirname(path)
			};
		});
	}
};

before(async () => {
	assert.ok(
		existsSync(chromium.executablePath()),
		'Missing chromium; run pnpm exec playwright install chromium in apps/webui/frontend'
	);
	const result = await build({
		stdin: {
			contents: `
				import { mount, unmount, flushSync } from 'svelte';
				import RecoveryWrapper from '${WRAPPER_PATH}';
				let component;
				window.myTagEditorHarness = {
					mount() {
						flushSync(() => {
							component = mount(RecoveryWrapper, {
								target: document.getElementById('target'),
								props: { stableIds: ['stable-id-1'] }
							});
						});
					},
					async unmount() {
						if (component !== undefined) await unmount(component);
					}
				};`,
			resolveDir: FRONTEND_ROOT,
			loader: 'js'
		},
		alias: { $lib: LIB_ROOT },
		define: { 'import.meta.env.VITE_API_BASE': 'undefined', 'import.meta.env.DEV': 'false' },
		bundle: true,
		conditions: ['browser'],
		format: 'iife',
		platform: 'browser',
		plugins: [
			viteUrlSuffixPlugin,
			{
				name: 'mytag-editor-wrapper',
				setup(builder) {
					builder.onResolve({ filter: new RegExp(`^${WRAPPER_PATH}$`) }, () => ({
						path: WRAPPER_PATH,
						namespace: 'mytag-editor-wrapper'
					}));
					builder.onLoad({ filter: /.*/, namespace: 'mytag-editor-wrapper' }, () => ({
						contents: compile(WRAPPER_SOURCE, {
							filename: WRAPPER_PATH,
							generate: 'client',
							css: 'injected'
						}).js.code,
						loader: 'js',
						resolveDir: FRONTEND_ROOT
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
			},
			runeModulePlugin
		],
		write: false
	});
	bundle = result.outputFiles[0].text;
	browser = await chromium.launch({ headless: true });
});

after(async () => {
	await browser?.close();
});

async function installFetchHarness(page) {
	await page.evaluate(() => {
		const calls = [];
		const unexpected = [];
		const pending = new Map();
		const failureMessages = {
			rename: 'rename store offline',
			delete: 'delete store offline',
			assign: 'assign store offline'
		};
		const failureCodes = {
			rename: 'rename_failed',
			delete: 'delete_failed',
			assign: 'assign_failed'
		};
		const json = (body, status = 200) =>
			new Response(JSON.stringify(body), {
				status,
				headers: { 'content-type': 'application/json' }
			});
		const failureKey = (method, pathname) => {
			if (method === 'PATCH' && pathname === '/api/v1/mytags/Peak') return 'rename';
			if (method === 'DELETE' && pathname === '/api/v1/mytags/Peak') return 'delete';
			if (method === 'POST' && pathname === '/api/v1/mytags/assignments') return 'assign';
			return null;
		};
		window.__myTagFetch = {
			calls,
			unexpected,
			release(key) {
				const resolve = pending.get(key);
				if (resolve === undefined) throw new Error(`no pending ${key} request`);
				pending.delete(key);
				resolve(
					json(
						{
							detail: {
								error: failureCodes[key],
								code: failureCodes[key],
								message: failureMessages[key]
							}
						},
						500
					)
				);
			}
		};
		window.fetch = async (input, init) => {
			const request = input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			const method = request.method;
			const pathname = url.pathname;
			const key = failureKey(method, pathname);
			const bodyText = await request.clone().text();
			const body = bodyText === '' ? null : JSON.parse(bodyText);
			if (key !== null) {
				calls.push({ key, method, pathname, body });
				return new Promise((resolve) => pending.set(key, resolve));
			}
			if (method === 'GET' && pathname === '/api/v1/mytags') {
				return json({
					tags: [{ name: 'Peak', track_count: 3 }],
					catalog_revision: 'r1'
				});
			}
			if (method === 'GET' && pathname === '/api/v1/settings') return json({ groups: [] });
			if (method === 'POST' && pathname === '/api/v1/client-errors') {
				return json({ event_id: 'event-1', error_id: null, sentry_event_id: null });
			}
			const message = `unexpected request: ${method} ${pathname}`;
			unexpected.push(message);
			throw new Error(message);
		};
	});
}

async function mountEditor(t) {
	const page = await browser.newPage();
	const pageErrors = [];
	page.on('pageerror', (error) => pageErrors.push(error.message));
	let mounted = false;
	t.after(async () => {
		try {
			if (mounted) await page.evaluate(() => window.myTagEditorHarness.unmount());
			await assertNoUnexpectedRequests(page);
		} finally {
			await page.close();
			assert.deepEqual(pageErrors, [], 'component must not throw browser errors');
		}
	});
	await page.route(HARNESS_URL, (route) =>
		route.fulfill({
			contentType: 'text/html',
			body: '<!doctype html><title>MyTag editor recovery</title><div id="target"></div>'
		})
	);
	await page.goto(HARNESS_URL);
	await installFetchHarness(page);
	await page.addScriptTag({ content: bundle });
	assert.equal(
		await page.evaluate(() => window.myTagEditorHarness !== undefined),
		true,
		'harness bundle did not define its lifecycle API'
	);
	await page.evaluate(() => window.myTagEditorHarness.mount());
	mounted = true;
	await page.getByText('Peak', { exact: true }).waitFor();
	return page;
}

async function waitForCall(page, key) {
	await page.waitForFunction(
		(wanted) => window.__myTagFetch.calls.some((call) => call.key === wanted),
		key
	);
	return page.evaluate(
		(wanted) => window.__myTagFetch.calls.find((call) => call.key === wanted),
		key
	);
}

async function releaseFailure(page, key) {
	await page.evaluate((wanted) => window.__myTagFetch.release(wanted), key);
}

async function assertNoUnexpectedRequests(page) {
	assert.deepEqual(await page.evaluate(() => window.__myTagFetch.unexpected), []);
}

test('failed rename re-enables Save, keeps the typed name, and shows the error', async (t) => {
	const page = await mountEditor(t);
	const row = page.locator('.mt-catalog li').first();
	await row.getByRole('button', { name: 'Rename' }).click();
	const input = row.locator('input[type="text"]');
	await input.fill('Peak Time');
	const save = row.getByRole('button', { name: 'Save' });
	await save.click();
	const call = await waitForCall(page, 'rename');
	assert.deepEqual(call.body, { name: 'Peak Time', merge: false });
	assert.equal(await save.isDisabled(), true, 'Save must be disabled while rename is pending');
	await releaseFailure(page, 'rename');
	await page.getByRole('status').filter({ hasText: 'rename store offline' }).waitFor();
	assert.equal(await input.inputValue(), 'Peak Time');
	assert.equal(await save.isDisabled(), false);
	await assertNoUnexpectedRequests(page);
});

test('failed remove-everywhere keeps Peak listed, shows the error, and re-enables Delete', async (t) => {
	const page = await mountEditor(t);
	await page.evaluate(() => {
		window.confirm = () => true;
	});
	const row = page.locator('.mt-catalog li').first();
	const remove = row.getByRole('button', { name: 'Delete' });
	await remove.click();
	await waitForCall(page, 'delete');
	assert.equal(await remove.isDisabled(), true, 'Delete must be disabled while removal is pending');
	await releaseFailure(page, 'delete');
	await page.getByRole('status').filter({ hasText: 'delete store offline' }).waitFor();
	assert.equal(await row.locator('.mt-name').textContent(), 'Peak');
	assert.equal(await remove.isDisabled(), false);
	await assertNoUnexpectedRequests(page);
});

test('failed assign keeps both choices and re-enables Apply to selection for retry', async (t) => {
	const page = await mountEditor(t);
	const add = page.getByLabel('Add', { exact: true });
	const remove = page.getByLabel('Remove', { exact: true });
	await add.fill('Peak Time');
	await remove.fill('Peak');
	const apply = page.getByRole('button', { name: 'Apply to selection' });
	await apply.click();
	const call = await waitForCall(page, 'assign');
	assert.deepEqual(call.body, {
		stable_ids: ['stable-id-1'],
		add: ['Peak Time'],
		remove: ['Peak']
	});
	assert.equal(
		await apply.isDisabled(),
		true,
		'Apply must be disabled while assignment is pending'
	);
	await releaseFailure(page, 'assign');
	await page.locator('.mt-error').filter({ hasText: 'assign store offline' }).waitFor();
	assert.equal(await add.inputValue(), 'Peak Time');
	assert.equal(await remove.inputValue(), 'Peak');
	assert.equal(await apply.isDisabled(), false);
	await assertNoUnexpectedRequests(page);
});
