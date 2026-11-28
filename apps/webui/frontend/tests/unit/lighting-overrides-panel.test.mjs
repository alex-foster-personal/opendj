/**
 * #14988: an optional overrides endpoint must stay local to the lighting panel.
 * Chromium is the default; set LIGHTING_OVERRIDES_BROWSER=webkit for WebKit.
 * Browser binaries are required, never skipped.
 */
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { chromium, webkit } from 'playwright';
import { expect } from '@playwright/test';
import { compile } from 'svelte/compiler';

import { build } from './esbuild-tsconfig.mjs';

const FRONTEND_ROOT = fileURLToPath(new URL('../../', import.meta.url));
const LIB_ROOT = fileURLToPath(new URL('../../src/lib', import.meta.url));
const BROWSER_NAME = process.env.LIGHTING_OVERRIDES_BROWSER ?? 'chromium';
const HARNESS_URL = 'http://lighting-overrides.harness.test/';
const STATE = {
	blackout: false,
	dimmer: 1,
	colour: 'auto',
	strobe: 'auto',
	mood: 'auto',
	ambient: false
};
let browser;
let bundle;

before(async () => {
	assert.ok(
		['chromium', 'webkit'].includes(BROWSER_NAME),
		'LIGHTING_OVERRIDES_BROWSER must be chromium or webkit'
	);
	const engine = BROWSER_NAME === 'chromium' ? chromium : webkit;
	assert.ok(
		existsSync(engine.executablePath()),
		`Missing ${BROWSER_NAME}; run pnpm exec playwright install ${BROWSER_NAME} in apps/webui/frontend`
	);
	const result = await build({
		stdin: {
			contents: `
				import LightingOverrides from '$lib/components/lighting/LightingOverrides.svelte';
				import { mount, unmount, flushSync } from 'svelte';
				// Synthesized dependency responses exercise the component boundary; the real daemon
				// contract is checked separately by lighting-overrides-real-daemon.test.mjs.
				const state = {
					mode: '404', responses: [], calls: [], pollIntervalMs: 500, serverState: ${JSON.stringify(STATE)}
				};
				function responseFor(mode) {
					if (mode === '404') return { ok: false, status: 404, json: async () => ({ detail: 'Not Found' }) };
					if (mode === '500') return { ok: false, status: 500, json: async () => ({ detail: 'boom' }) };
					if (mode === 'network') throw new Error('network down');
					if (mode === 'post-404') return { ok: false, status: 404, json: async () => ({ detail: 'Not Found' }) };
					return { ok: true, status: 200, json: async () => ({ ...state.serverState }) };
				}
				async function fetchFn(url, init = {}) {
					const method = init.method ?? 'GET';
					state.calls.push({ url, method });
					const mode = state.responses.length ? state.responses.shift() : state.mode;
					if (method === 'POST' && mode !== 'post-404') {
						Object.assign(state.serverState, JSON.parse(init.body));
					}
					return responseFor(mode);
				}
				let component;
				window.lightingOverridesHarness = {
					mount() {
						flushSync(() => {
							component = mount(LightingOverrides, {
								target: document.getElementById('target'),
								props: { baseUrl: '', fetchFn, pollIntervalMs: state.pollIntervalMs }
							});
						});
					},
					async unmount() { if (component) await unmount(component); component = undefined; },
					setMode(mode) { state.mode = mode; state.responses = []; },
					setPollInterval(ms) { state.pollIntervalMs = ms; },
					setResponses(responses) { state.responses = responses; },
					resetCalls() { state.calls = []; },
					calls() { return state.calls.length; },
					postCalls() { return state.calls.filter((call) => call.method === 'POST').length; },
					setServerState(next) { state.serverState = { ...next }; }
				};`,
			resolveDir: FRONTEND_ROOT,
			loader: 'js'
		},
		alias: { $lib: LIB_ROOT },
		bundle: true,
		platform: 'browser',
		conditions: ['browser'],
		format: 'iife',
		write: false,
		define: {
			'import.meta.env.VITE_API_BASE': 'undefined',
			'import.meta.env.DEV': 'false'
		},
		plugins: [
			{
				name: 'lighting-overrides-svelte-client',
				setup(builder) {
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

async function mountPanel(t, mode = '404', { pollIntervalMs = 500 } = {}) {
	const page = await browser.newPage();
	const pageErrors = [];
	page.on('pageerror', (error) => pageErrors.push(error.message));
	let mounted = false;
	t.after(async () => {
		try {
			if (mounted) await page.evaluate(() => window.lightingOverridesHarness.unmount());
		} finally {
			await page.close();
		}
		assert.deepEqual(pageErrors, [], 'component must not throw browser errors');
	});
	await page.route(HARNESS_URL, (route) =>
		route.fulfill({
			contentType: 'text/html',
			body: '<!doctype html><div id="target"></div>'
		})
	);
	await page.goto(HARNESS_URL);
	await page.addScriptTag({ content: bundle });
	await page.evaluate(
		({ initialMode, intervalMs }) => {
			window.lightingOverridesHarness.setMode(initialMode);
			window.lightingOverridesHarness.setPollInterval(intervalMs);
		},
		{ initialMode: mode, intervalMs: pollIntervalMs }
	);
	await page.evaluate(() => window.lightingOverridesHarness.mount());
	mounted = true;
	return page;
}

function panel(page) {
	return page.getByRole('region', { name: 'Lighting overrides' });
}

test('[if] overrides GET is 404 [then] the panel is quiet, disabled and probes once per mount, [else stop].', async (t) => {
	const page = await mountPanel(t);
	await expectUnavailable(page);
	await page.waitForTimeout(1_600);
	assert.equal(await page.evaluate(() => window.lightingOverridesHarness.calls()), 1);
	assert.equal(await panel(page).getByRole('alert').count(), 0);
	assert.equal(
		await panel(page)
			.getByRole('button')
			.evaluateAll((buttons) => buttons.every((button) => button.disabled)),
		true
	);
	assert.equal(
		await panel(page)
			.locator('input')
			.evaluateAll((inputs) => inputs.every((input) => input.disabled)),
		true
	);
});

test('[if] an unavailable panel is remounted after recovery [then] it probes again and enables controls, [else stop].', async (t) => {
	const page = await mountPanel(t);
	await expectUnavailable(page);
	await page.evaluate(() => window.lightingOverridesHarness.unmount());
	await page.evaluate(() => {
		window.lightingOverridesHarness.setMode('valid');
		window.lightingOverridesHarness.resetCalls();
		window.lightingOverridesHarness.mount();
	});
	await expect(panel(page).getByRole('button', { name: 'BLACKOUT - hold' })).toBeEnabled();
	assert.equal(await page.evaluate(() => window.lightingOverridesHarness.calls()), 1);
});

test('[if] an actively polling panel is unmounted [then] later intervals make no requests, [else stop].', async (t) => {
	const page = await mountPanel(t, 'valid', { pollIntervalMs: 50 });
	await expect(panel(page).getByRole('button', { name: 'BLACKOUT - hold' })).toBeEnabled();
	await page.evaluate(() => {
		window.lightingOverridesHarness.resetCalls();
		return window.lightingOverridesHarness.unmount();
	});
	await page.waitForTimeout(180);
	assert.equal(await page.evaluate(() => window.lightingOverridesHarness.calls()), 0);
});

test('[if] valid state is followed by a GET 404 [then] stale state clears, controls disable and polling stops, [else stop].', async (t) => {
	const page = await mountPanel(t, 'valid', { pollIntervalMs: 50 });
	await expect(panel(page).getByText('Master dimmer 100%')).toBeVisible();
	await page.evaluate(() => {
		window.lightingOverridesHarness.setResponses(['404']);
		window.lightingOverridesHarness.resetCalls();
	});
	await expectUnavailable(page);
	await expect(panel(page).getByText('Master dimmer -%')).toBeVisible();
	assert.equal(
		await panel(page)
			.getByRole('button')
			.evaluateAll((buttons) => buttons.every((button) => button.disabled)),
		true
	);
	assert.equal(
		await panel(page)
			.locator('input')
			.evaluateAll((inputs) => inputs.every((input) => input.disabled)),
		true
	);
	await page.waitForTimeout(120);
	assert.equal(await page.evaluate(() => window.lightingOverridesHarness.calls()), 1);
});

test('[if] a GET 404 arrives during a pending blackout hold [then] the hold is cancelled without a POST, [else stop].', async (t) => {
	const page = await mountPanel(t, 'valid', { pollIntervalMs: 50 });
	const blackout = panel(page).getByRole('button', { name: 'BLACKOUT - hold' });
	await expect(blackout).toBeEnabled();
	await page.evaluate(() => window.lightingOverridesHarness.resetCalls());
	await blackout.dispatchEvent('pointerdown');
	await expect(blackout).toHaveClass(/holding/);
	await page.evaluate(() => window.lightingOverridesHarness.setResponses(['404']));
	await expectUnavailable(page);
	await page.waitForTimeout(350);
	assert.equal(await page.evaluate(() => window.lightingOverridesHarness.postCalls()), 0);
});

test('[if] a valid panel later receives a POST 404 [then] stale controls clear and no further write is possible, [else stop].', async (t) => {
	const page = await mountPanel(t, 'valid');
	await expect(panel(page).getByRole('button', { name: 'BLACKOUT - hold' })).toBeEnabled();
	await page.evaluate(() => window.lightingOverridesHarness.setMode('post-404'));
	await panel(page).getByRole('button', { name: 'AUTO', exact: true }).first().click();
	await expectUnavailable(page);
	assert.equal(await page.evaluate(() => window.lightingOverridesHarness.postCalls()), 1);
	await page.waitForTimeout(700);
	assert.equal(await page.evaluate(() => window.lightingOverridesHarness.postCalls()), 1);
});

test('[if] a transient GET failure recovers [then] its panel alert clears and server state renders, [else stop].', async (t) => {
	const page = await mountPanel(t, 'valid');
	await page.evaluate(() => window.lightingOverridesHarness.setResponses(['500', 'valid']));
	await expect(panel(page).getByRole('alert')).toContainText('HTTP 500');
	await expect(panel(page).getByRole('button', { name: 'BLACKOUT - hold' })).toBeEnabled();
	await page.waitForTimeout(650);
	await expect(panel(page).getByRole('alert')).toHaveCount(0);
	await expect(panel(page).getByText('Master dimmer 100%')).toBeVisible();
});

test('[if] a network GET failure recovers [then] the panel alert clears, [else stop].', async (t) => {
	const page = await mountPanel(t, 'valid', { pollIntervalMs: 50 });
	// Hold the failure until the alert is observed. Queuing 'network' then 'valid'
	// in one shot leaves the alert up for only one poll interval (50 ms), which
	// Playwright's 100 ms expect poll often misses on a loaded runner.
	await page.evaluate(() => window.lightingOverridesHarness.setMode('network'));
	await expect(panel(page).getByRole('alert')).toContainText('network down');
	await page.evaluate(() => window.lightingOverridesHarness.setMode('valid'));
	await expect(panel(page).getByRole('alert')).toHaveCount(0);
});

test('[if] a successful POST returns updated server state [then] the panel renders that response, [else stop].', async (t) => {
	const page = await mountPanel(t, 'valid');
	await page.evaluate(() =>
		window.lightingOverridesHarness.setServerState({
			blackout: false,
			dimmer: 0.42,
			colour: 'auto',
			strobe: 'auto',
			mood: 'auto',
			ambient: false
		})
	);
	await panel(page).getByRole('button', { name: 'AUTO', exact: true }).first().click();
	await expect(panel(page).getByText('Master dimmer 42%')).toBeVisible();
});

async function expectUnavailable(page) {
	await expect(
		panel(page).getByText('Lighting overrides are not available in this build.')
	).toBeVisible();
	await expect(panel(page).getByRole('alert')).toHaveCount(0);
}
