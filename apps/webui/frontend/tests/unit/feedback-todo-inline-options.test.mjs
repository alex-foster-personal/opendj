/** Real panel/store clicks; only HTTP responses below are synthesized dependencies. */
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { expect } from '@playwright/test';
import { transform } from 'esbuild';
import { chromium, webkit } from 'playwright';
import { compile, compileModule } from 'svelte/compiler';

import { build } from './esbuild-tsconfig.mjs';

const ROOT = fileURLToPath(new URL('../../', import.meta.url));
const LIB = resolve(ROOT, 'src/lib');
const HARNESS_URL = 'http://feedback.harness.test/';
const BROWSER = process.env.FEEDBACK_TODO_BROWSER ?? 'chromium';
let browser;
let bundle;

before(async () => {
	assert.ok(
		['chromium', 'webkit'].includes(BROWSER),
		'FEEDBACK_TODO_BROWSER must be chromium or webkit'
	);
	const engine = BROWSER === 'chromium' ? chromium : webkit;
	assert.ok(
		existsSync(engine.executablePath()),
		`Missing ${BROWSER}; install the Playwright browser`
	);
	const result = await build({
		stdin: {
			contents: `
				import Panel from '$lib/components/rb/FeedbackPanel.svelte';
				import { feedbackState } from '$lib/rb/feedback-store.svelte';
				import { mount, unmount, flushSync } from 'svelte';
				let component;
				window.feedbackHarness = {
					mount(todos) {
						flushSync(() => {
							feedbackState.todos = todos;
							feedbackState.availability = 'ok';
							feedbackState.panelOpen = true;
							component = mount(Panel, { target: document.getElementById('target') });
						});
					},
					unmount: () => unmount(component)
				};`,
			resolveDir: ROOT,
			loader: 'js'
		},
		alias: { $lib: LIB },
		bundle: true,
		platform: 'browser',
		conditions: ['browser'],
		format: 'iife',
		write: false,
		define: {
			'import.meta.env.VITE_API_BASE': JSON.stringify(HARNESS_URL.slice(0, -1)),
			'import.meta.env.DEV': 'false'
		},
		plugins: [
			{
				name: 'feedback-client',
				setup(builder) {
					builder.onResolve({ filter: /\.svelte$/ }, ({ path, resolveDir }) => {
						const full = path.startsWith('$lib/')
							? resolve(LIB, path.slice(5))
							: resolve(resolveDir, path);
						if (existsSync(`${full}.ts`)) return { path: `${full}.ts` };
					});
					builder.onLoad({ filter: /\.svelte\.ts$/ }, async ({ path }) => {
						const source = await transform(await readFile(path, 'utf8'), { loader: 'ts' });
						return {
							contents: compileModule(source.code, { filename: path, generate: 'client' }).js.code,
							loader: 'js',
							resolveDir: dirname(path)
						};
					});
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

after(async () => {
	await browser?.close();
});

function todo(id, options_display, options = ['ship', 'iterate']) {
	// Synthesized HTTP payload; the real disk/API contract has route coverage.
	return {
		id,
		title: `Review ${id}`,
		detail: null,
		options,
		options_display,
		chosen_option: null,
		done: false,
		feedback: '',
		created_at: '',
		updated_at: '',
		build: {}
	};
}

async function mountPanel(t, todos, { refuse = false } = {}) {
	const page = await browser.newPage();
	const errors = [];
	const patches = [];
	page.on('pageerror', (error) => errors.push(error.message));
	t.after(async () => {
		try {
			await page.evaluate(() => window.feedbackHarness.unmount());
		} finally {
			await page.close();
		}
		assert.deepEqual(errors, [], 'panel/store must run without browser exceptions');
	});
	await page.route(`${HARNESS_URL}**`, async (route) => {
		const request = route.request();
		if (request.method() !== 'PATCH') {
			assert.equal(request.url(), HARNESS_URL, 'unexpected dependency request');
			return route.fulfill({
				contentType: 'text/html',
				body: '<!doctype html><div id="target"></div>'
			});
		}
		const body = request.postDataJSON();
		patches.push({ path: new globalThis.URL(request.url()).pathname, body });
		const item = todos.find((item) => request.url().endsWith(`/${item.id}`));
		assert.ok(item, 'PATCH must target a rendered todo');
		if (refuse)
			return route.fulfill({
				status: 422,
				json: { detail: { code: 'FEEDBACK_INVALID', message: 'choice refused' } }
			});
		Object.assign(item, body);
		return route.fulfill({ json: item });
	});
	await page.goto(HARNESS_URL);
	await page.addScriptTag({ content: bundle });
	await page.evaluate((items) => window.feedbackHarness.mount(items), todos);
	return {
		page,
		patches,
		row: (id) => page.locator('.fb-todo').filter({ hasText: `Review ${id}` })
	};
}

test('[if] inline is selected [then] row buttons PATCH each choice and show accepted state, [else stop].', async (t) => {
	const { page, row, patches } = await mountPanel(t, [
		todo('short', 'inline'),
		todo('other', 'inline')
	]);
	await expect(row('short').getByRole('button', { name: 'choose...' })).toHaveCount(0);
	await expect(page.getByRole('dialog', { name: 'Choose an option' })).toHaveCount(0);
	for (const option of ['ship', 'iterate']) {
		const button = row('short').getByRole('button', { name: option, exact: true });
		await button.click();
		await expect(button).toHaveAttribute('aria-pressed', 'true');
		await expect(
			row('short').getByRole('button', {
				name: option === 'ship' ? 'iterate' : 'ship',
				exact: true
			})
		).toHaveAttribute('aria-pressed', 'false');
	}
	assert.deepEqual(
		patches,
		['ship', 'iterate'].map((chosen_option) => ({
			path: '/api/v1/feedback/todos/short',
			body: { chosen_option }
		}))
	);
	await expect(row('other').getByRole('button', { name: 'ship', exact: true })).toHaveAttribute(
		'aria-pressed',
		'false'
	);
	await expect(page.getByRole('dialog', { name: 'Choose an option' })).toHaveCount(0);
});

test('[if] mode conflicts with label length [then] explicit mode wins and modal saves or cancels, [else stop].', async (t) => {
	const long =
		'An explanatory answer that stays inline because its seeder explicitly selected inline';
	const { page, row, patches } = await mountPanel(t, [
		todo('long', 'inline', [long]),
		todo('modal', 'modal')
	]);
	await expect(row('long').getByRole('button', { name: long })).toBeVisible();
	await expect(row('long').getByRole('button', { name: 'choose...' })).toHaveCount(0);
	await expect(row('modal').getByRole('button', { name: 'ship', exact: true })).toHaveCount(0);
	await row('modal').getByRole('button', { name: 'choose...' }).click();
	await page
		.getByRole('dialog', { name: 'Choose an option' })
		.getByRole('button', { name: 'Cancel' })
		.click();
	assert.deepEqual(patches, []);
	await row('modal').getByRole('button', { name: 'choose...' }).click();
	await page
		.getByRole('dialog', { name: 'Choose an option' })
		.getByRole('button', { name: 'ship', exact: true })
		.click();
	await expect(page.getByRole('dialog', { name: 'Choose an option' })).toHaveCount(0);
	await expect(row('modal').getByRole('button', { name: 'ship', exact: true })).toBeVisible();
	assert.deepEqual(patches, [
		{ path: '/api/v1/feedback/todos/modal', body: { chosen_option: 'ship' } }
	]);
});

test('[if] options are empty or mode is omitted [then] empty is inert and legacy uses modal, [else stop].', async (t) => {
	const { page, row, patches } = await mountPanel(t, [
		todo('empty-inline', 'inline', []),
		todo('empty-modal', 'modal', []),
		todo('legacy', undefined)
	]);
	await expect(row('empty-inline').getByRole('button')).toHaveCount(0);
	await expect(row('empty-modal').getByRole('button')).toHaveCount(0);
	await row('legacy').getByRole('button', { name: 'choose...' }).click();
	await expect(page.getByRole('dialog', { name: 'Choose an option' })).toBeVisible();
	assert.deepEqual(patches, []);
});

test('[if] an inline PATCH is refused [then] selection stays unchanged and error is visible, [else stop].', async (t) => {
	const item = { ...todo('refused', 'inline'), chosen_option: 'ship' };
	const { page, row, patches } = await mountPanel(t, [item], { refuse: true });
	await row('refused').getByRole('button', { name: 'iterate', exact: true }).click();
	await expect(page.locator('.fb-error')).toContainText('choice refused');
	await expect(row('refused').getByRole('button', { name: 'ship', exact: true })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await expect(
		row('refused').getByRole('button', { name: 'iterate', exact: true })
	).toHaveAttribute('aria-pressed', 'false');
	assert.equal(patches.length, 1);
});
