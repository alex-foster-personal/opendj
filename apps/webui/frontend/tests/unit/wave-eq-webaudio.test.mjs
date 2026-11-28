// requirement: WAVE-EQ-16447
// Real Chromium Web Audio: the shipped deck channel graph on an OfflineAudioContext. Browser binaries are required, never skipped.
// [if] a flat strip reports anything other than unity on every band [then] broken (control: a flat deck must draw exactly as before)
// [if] a low kill does not take the low band well below 0.1 while mid and high stay near 1 [then] broken
// [if] the reported gain differs from a sine rendered through the real strip by more than 0.5 dB (or 0.01 near silence) [then] broken
// [if] the FILTER or CRUSH high-pass do not reshape the bands, or SPACE / ECHO do [then] broken
// [if] an unchanged strip recomputes, or a knob move returns the old gains [then] broken
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { chromium } from 'playwright';

import { build } from './esbuild-tsconfig.mjs';
import { viteUrlSuffixPlugin } from './vite-url-suffix-plugin.mjs';

const FRONTEND_ROOT = fileURLToPath(new URL('../../', import.meta.url));
const LIB_ROOT = fileURLToPath(new URL('../../src/lib', import.meta.url));
const ENTRY = fileURLToPath(new URL('./fixtures/wave-eq-webaudio-entry.ts', import.meta.url));
const FLAT = { eq_low: 0.5, eq_mid: 0.5, eq_high: 0.5, filter: 0.5 };
let browser;
let page;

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
		plugins: [viteUrlSuffixPlugin]
	});
	browser = await chromium.launch({ headless: true });
	page = await browser.newPage();
	const errors = [];
	page.on('pageerror', (e) => errors.push(e.message));
	await page.setContent('<!doctype html><title>wave-eq</title>');
	await page.addScriptTag({ content: result.outputFiles[0].text });
	assert.deepEqual(errors, [], 'the harness bundle must load without errors');
});

after(async () => {
	await browser?.close();
});

const gains = (knobs, effect = 'filter', crushHpHz = null) =>
	page.evaluate(([k, e, c]) => window.waveEqHarness.gains(k, e, c), [knobs, effect, crushHpHz]);
const measure = (knobs) => page.evaluate((k) => window.waveEqHarness.measure(k), knobs);
const db = (g) => 20 * Math.log10(Math.max(g, 1e-9));

function assertMatchesRender(reported, measured, label) {
	const r = [reported.low, reported.mid, reported.high];
	for (let i = 0; i < 3; i++) {
		const ok =
			measured[i] < 0.02
				? Math.abs(r[i] - measured[i]) <= 0.01
				: Math.abs(db(r[i]) - db(measured[i])) <= 0.5;
		assert.ok(
			ok,
			`${label} band ${i}: reported ${r[i].toFixed(4)}, rendered ${measured[i].toFixed(4)}`
		);
	}
}

test('a flat strip passes every band at unity (control)', async () => {
	const g = await gains(FLAT);
	for (const band of ['low', 'mid', 'high'])
		assert.ok(Math.abs(g[band] - 1) < 1e-4, `${band} = ${g[band]}`);
});

test('a low kill drains only the low band, and matches a sine rendered through the real strip', async () => {
	const knobs = { ...FLAT, eq_low: 0 };
	const g = await gains(knobs);
	assert.ok(g.low < 0.1, `low = ${g.low}`);
	assert.ok(g.mid > 0.9 && g.high > 0.98, `mid ${g.mid}, high ${g.high}`);
	assertMatchesRender(g, await measure(knobs), 'low kill');
});

test('mid and high kills and a boost match the rendered strip', async () => {
	for (const knobs of [
		{ ...FLAT, eq_mid: 0 },
		{ ...FLAT, eq_high: 0 },
		{ ...FLAT, eq_low: 1, eq_high: 0.2 }
	]) {
		assertMatchesRender(await gains(knobs), await measure(knobs), JSON.stringify(knobs));
	}
});

test('the FILTER knob reshapes the bands both ways and matches the rendered strip', async () => {
	const lp = { ...FLAT, filter: 0.15 };
	const gl = await gains(lp);
	assert.ok(gl.high < 0.05 && gl.low > 0.8, `low-pass: ${JSON.stringify(gl)}`);
	assertMatchesRender(gl, await measure(lp), 'low-pass');
	const hp = { ...FLAT, filter: 0.85 };
	const gh = await gains(hp);
	assert.ok(gh.low < 0.05 && gh.high > 0.8, `high-pass: ${JSON.stringify(gh)}`);
	assertMatchesRender(gh, await measure(hp), 'high-pass');
});

test('CRUSH draws its high-pass; SPACE and ECHO leave the bands as they are', async () => {
	const cw = { ...FLAT, filter: 0.9 };
	const crushHz = 20 * Math.pow(8000 / 20, (0.8 - 0.02) / 0.98);
	const gc = await gains(cw, 'crush', crushHz);
	assert.ok(gc.low < 0.1 && gc.high > 0.5, `crush CW: ${JSON.stringify(gc)}`);
	const gNoGraph = await gains(cw, 'crush', null);
	assert.deepEqual(
		gNoGraph,
		await gains(FLAT),
		'CRUSH not spliced plays dry, so the bands stay flat'
	);
	for (const effect of ['space', 'echo']) {
		assert.deepEqual(
			await gains({ ...FLAT, filter: 0.1 }, effect),
			await gains(FLAT),
			`${effect} is not a frequency shape`
		);
	}
});

test('gains recompute only when an input moves', async () => {
	const r = await page.evaluate(() => window.waveEqHarness.memoProbe());
	assert.equal(r.sameWhileStill, true, 'an unchanged strip must return the same object');
	assert.equal(r.newAfterMove, true, 'a knob move must return new gains');
	assert.equal(r.sameAfterMove, true);
	assert.ok(r.lowAfter < 0.1);
});
