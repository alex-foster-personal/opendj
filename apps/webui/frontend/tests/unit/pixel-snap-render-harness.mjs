/** Measured StripWaveform rendering for #15622; all layout and snapping are real. */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { transform } from 'esbuild';
import { chromium } from 'playwright';
import { compile, compileModule } from 'svelte/compiler';
import { build } from './esbuild-tsconfig.mjs';
import { viteUrlSuffixPlugin } from './vite-url-suffix-plugin.mjs';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const LIB = fileURLToPath(new URL('../../src/lib', import.meta.url));
const URL_ORIGIN = 'http://pixel-snap.harness.test/';

async function stripBundle() {
	const result = await build({
		stdin: {
			contents: `
				import StripWaveform from '$lib/components/rb/deck/StripWaveform.svelte';
				import { uiPrefs } from '$lib/rb/prefs.svelte';
				import { mount, unmount, flushSync } from 'svelte';
				let component;
				window.pixelSnapHarness = {
					mount(deck) {
						uiPrefs.lyrics_global = false;
						uiPrefs.show_sections = false;
						flushSync(() => {
							component = mount(StripWaveform, {
								target: document.getElementById('target'),
								props: { deck, pending: false, onSeek: async () => {}, onPlay: async () => {} }
							});
						});
					},
					async unmount() { if (component) await unmount(component); }
				};`,
			resolveDir: ROOT,
			loader: 'js'
		},
		absWorkingDir: ROOT,
		alias: { $lib: LIB },
		define: { 'import.meta.env.DEV': 'false', 'import.meta.env.VITE_API_BASE': 'undefined' },
		bundle: true,
		platform: 'browser',
		conditions: ['browser'],
		format: 'iife',
		loader: { '.css': 'empty' },
		logLevel: 'silent',
		write: false,
		plugins: [
			viteUrlSuffixPlugin,
			{
				name: 'pixel-snap-client',
				setup(builder) {
					// Dependency seam: overview analysis prefetch is unrelated to marker
					// positioning. No daemon is running; never fabricate an analysis response.
					builder.onResolve({ filter: /strip-anlz-prefetch$/ }, () => ({
						path: 'no-analysis-prefetch',
						namespace: 'pixel-snap-dependency'
					}));
					builder.onLoad({ filter: /.*/, namespace: 'pixel-snap-dependency' }, () => ({
						contents: 'export function prefetchDeckStripAnlz() {}',
						loader: 'js'
					}));
					builder.onLoad({ filter: /\.svelte\.(ts|js)$/ }, async ({ path }) => {
						const source = await readFile(path, 'utf8');
						const js = path.endsWith('.ts')
							? (await transform(source, { loader: 'ts' })).code
							: source;
						return {
							contents: compileModule(js, { filename: path, generate: 'client' }).js.code,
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
	return result.outputFiles[0].text;
}

export async function renderMeasuredStrip(deck) {
	const bundle = await stripBundle();
	const browser = await chromium.launch({ headless: true });
	try {
		const context = await browser.newContext({ deviceScaleFactor: 2 });
		try {
			const page = await context.newPage();
			const pageErrors = [];
			page.on('pageerror', (error) => pageErrors.push(error.message));
			await page.route('**/*', (route) => {
				assert.equal(route.request().url(), URL_ORIGIN, 'unexpected harness network request');
				return route.fulfill({
					contentType: 'text/html',
					body: `<!doctype html>
					<style>button.strip { width:165px !important; height:30px !important;
						box-sizing:content-box !important; padding:0 !important; }</style>
					<div id="target"></div>`
				});
			});
			await page.goto(URL_ORIGIN);
			await page.addScriptTag({ content: bundle });
			try {
				await page.evaluate((props) => window.pixelSnapHarness.mount(props), deck);
				// The 30px height exceeds the canvas minimum once measured at DPR 2.
				// Its backing height proves the real dimension bindings have flushed.
				// Wait for measurement, not the expected marker value, so mutations
				// fail the position assertion rather than timing out during setup.
				await page.waitForFunction(
					() => document.querySelector('.strip canvas')?.height === 60,
					null,
					{ timeout: 5000 }
				);
				const measured = await page.evaluate(() => ({
					width: document.querySelector('.strip').clientWidth,
					dpr: window.devicePixelRatio,
					left: parseFloat(document.querySelector('.pos').style.left),
					played: parseFloat(document.querySelector('.played').style.width)
				}));
				assert.deepEqual(pageErrors, [], 'render must not throw browser errors');
				return measured;
			} finally {
				await page.evaluate(() => window.pixelSnapHarness.unmount());
				assert.deepEqual(pageErrors, [], 'unmount must not throw browser errors');
			}
		} finally {
			await context.close();
		}
	} finally {
		await browser.close();
	}
}
