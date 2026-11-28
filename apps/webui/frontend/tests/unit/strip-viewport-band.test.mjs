// requirement: WAVEZOOM-16449
// Real Chromium compositing: the shipped strip painter plus the viewport band layer. Browser binaries are required, never skipped.
// [if] the band does not lighten the strip inside the zoomed span with sections on AND off [then] broken
// [if] the band changes any pixel outside the zoomed span [then] broken
// [if] the waveform is not still readable through the band (band columns differ from each other where bars differ) [then] broken
// [if] a span covering the whole track, off the track, or missing shows a band [then] broken
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { transform } from 'esbuild';
import { chromium } from 'playwright';
import { compileModule } from 'svelte/compiler';

import { build } from './esbuild-tsconfig.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';
import { viteUrlSuffixPlugin } from './vite-url-suffix-plugin.mjs';

const FRONTEND_ROOT = fileURLToPath(new URL('../../', import.meta.url));
const LIB_ROOT = fileURLToPath(new URL('../../src/lib', import.meta.url));
const ENTRY = fileURLToPath(new URL('./fixtures/strip-viewport-band-entry.ts', import.meta.url));
let browser;
let page;

/** The strip painter's imports reach rune modules: compile them as Svelte does for the client. */
const runeModulePlugin = {
	name: 'strip-band-rune-modules',
	setup(b) {
		b.onLoad({ filter: /\.svelte\.ts$/ }, async (args) => {
			const ts = await transform(readFileSync(args.path, 'utf8'), {
				loader: 'ts',
				sourcefile: args.path
			});
			const out = compileModule(ts.code, {
				generate: 'client',
				filename: args.path.replace(/\.ts$/, '.js')
			});
			return { contents: out.js.code, loader: 'js', resolveDir: dirname(args.path) };
		});
	}
};

before(async () => {
	assert.ok(
		existsSync(chromium.executablePath()),
		'Missing chromium; run pnpm exec playwright install chromium in apps/webui/frontend'
	);
	const result = await build({
		entryPoints: [ENTRY],
		absWorkingDir: FRONTEND_ROOT,
		alias: { $lib: LIB_ROOT },
		bundle: true,
		platform: 'browser',
		format: 'iife',
		write: false,
		conditions: ['browser'],
		plugins: [viteUrlSuffixPlugin, runeModulePlugin]
	});
	browser = await chromium.launch({ headless: true });
	page = await browser.newPage({ viewport: { width: 420, height: 60 }, deviceScaleFactor: 1 });
	const errors = [];
	page.on('pageerror', (e) => errors.push(e.message));
	await page.setContent('<!doctype html><title>strip band</title>');
	await page.addScriptTag({ content: result.outputFiles[0].text });
	assert.deepEqual(errors, [], 'the harness bundle must load without errors');
});

after(async () => {
	await browser?.close();
});

/** Per-column mean luminance of the strip, as composited by Chromium. */
async function columns(sectionsOn, withBand) {
	await page.evaluate(([s, b]) => window.stripBandHarness.mount(s, b), [sectionsOn, withBand]);
	const png = (await page.locator('#strip').screenshot()).toString('base64');
	return page.evaluate(async (b64) => {
		const img = new Image();
		img.src = `data:image/png;base64,${b64}`;
		await img.decode();
		const c = document.createElement('canvas');
		c.width = img.width;
		c.height = img.height;
		const ctx = c.getContext('2d');
		ctx.drawImage(img, 0, 0);
		const d = ctx.getImageData(0, 0, c.width, c.height).data;
		const out = [];
		for (let x = 0; x < c.width; x++) {
			let sum = 0;
			for (let y = 0; y < c.height; y++) {
				const i = (y * c.width + x) * 4;
				sum += 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2];
			}
			out.push(sum / c.height);
		}
		return out;
	}, png);
}

for (const sectionsOn of [true, false]) {
	test(`the band lightens only the zoomed span, sections ${sectionsOn ? 'on' : 'off (control)'}`, async () => {
		const base = await columns(sectionsOn, false);
		const band = await columns(sectionsOn, true);
		// Inside: 60..90 s of 240 s on 400 px is x 100..150; skip the 1 px edge lines.
		for (let x = 102; x < 148; x++)
			assert.ok(band[x] > base[x] + 4, `x ${x}: ${base[x].toFixed(1)} -> ${band[x].toFixed(1)}`);
		for (const x of [0, 50, 98, 152, 250, 399])
			assert.ok(Math.abs(band[x] - base[x]) < 0.5, `outside x ${x} changed`);
		const inside = band.slice(102, 148);
		assert.ok(
			Math.max(...inside) - Math.min(...inside) > 3,
			'the waveform still reads through the band'
		);
	});
}

test('no band for a missing span, no track length, a span off the track, or the whole track', async () => {
	const m = await loadTypeScriptModule('src/lib/rb/wave-visible-span.ts');
	assert.equal(m.viewportBandPct(null, 1000), null);
	assert.equal(m.viewportBandPct({ startMs: 0, endMs: 10 }, null), null);
	assert.equal(m.viewportBandPct({ startMs: 2000, endMs: 3000 }, 1000), null);
	assert.equal(m.viewportBandPct({ startMs: -500, endMs: 5000 }, 1000), null);
	assert.deepEqual(
		m.viewportBandPct({ startMs: -100, endMs: 250 }, 1000),
		{ leftPct: 0, widthPct: 25 },
		'clamped at the track start'
	);
	assert.throws(() => m.publishWaveVisibleSpan(1, 10, 10), /end > start/);
});
