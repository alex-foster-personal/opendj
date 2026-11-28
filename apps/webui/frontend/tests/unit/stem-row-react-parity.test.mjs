/**
 * #12456: the React StemRow twin carries the track-load reset (RST) chip of
 * the Svelte row: same entry point, armed state, testid, ARIA and click.
 * Both twins mount in real Chromium; callbacks are recording spies only.
 *
 * [if] the React deck island renders a stem row [then ⛔️] unless it has an RST chip
 * [if] reset stems is enabled [then ⛔️] unless the React chip is armed
 * [if] the RST chip is clicked in the React island [then ⛔️] unless the panel opener gets the chip once, without bubbling or mute/solo
 * [if] the Svelte and React rows are compared [then ⛔️] unless the RST chips match attribute for attribute and by position
 */
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { chromium } from 'playwright';
import { compile } from 'svelte/compiler';

import { build } from './esbuild-tsconfig.mjs';

const FRONTEND_ROOT = fileURLToPath(new URL('../../', import.meta.url));
const LIB_ROOT = fileURLToPath(new URL('../../src/lib', import.meta.url));
const HARNESS_URL = 'http://stem-row-react-parity.harness.test/';
const CHIP = '[data-testid="track-load-reset-deck-1"]';
let browser;
let bundle;

before(async () => {
	assert.ok(
		existsSync(chromium.executablePath()),
		'Missing chromium; run pnpm exec playwright install chromium in apps/webui/frontend'
	);
	const result = await build({
		stdin: {
			contents: `
				import SvelteStemRow from '$lib/components/rb/deck/StemRow.svelte';
				import ReactStemRow from '$lib/components/rb/deck/StemRow.tsx';
				import { mount, unmount, flushSync as svelteFlush } from 'svelte';
				import { createElement } from 'react';
				import { createRoot } from 'react-dom/client';
				import { flushSync } from 'react-dom';
				const calls = [];
				const props = (deck, stemsResetOn) => ({
					deck, pending: false, stemsResetOn,
					onMute: async (stem) => { calls.push({ action: 'mute', stem }); },
					onSolo: async (stem) => { calls.push({ action: 'solo', stem }); },
					onGain: (stem, value) => { calls.push({ action: 'gain', stem, value }); },
					onLoad: async () => { calls.push({ action: 'load' }); },
					onQuickMode: async (mode) => { calls.push({ action: 'quick', mode }); },
					onOpenResetConfig: (el) => {
						calls.push({ action: 'reset', isChip: el === document.querySelector('#react ${CHIP}') });
					}
				});
				let svelteRow;
				let reactRoot;
				window.parityHarness = {
					calls,
					mountSvelte(deck, armed) {
						svelteFlush(() => {
							svelteRow = mount(SvelteStemRow, { target: document.getElementById('svelte'), props: props(deck, armed) });
						});
					},
					renderReact(deck, armed) {
						reactRoot ??= createRoot(document.getElementById('react'));
						flushSync(() => reactRoot.render(createElement(ReactStemRow, props(deck, armed))));
					},
					async unmount() {
						if (svelteRow) await unmount(svelteRow);
						reactRoot?.unmount();
					}
				};`,
			resolveDir: FRONTEND_ROOT,
			loader: 'tsx',
			sourcefile: 'stem-row-react-parity-entry.tsx'
		},
		alias: { $lib: LIB_ROOT },
		// wheel-adjust reaches api/base.ts, which reads import.meta.env at module scope.
		define: {
			'import.meta.env.VITE_API_BASE': 'undefined',
			'import.meta.env.DEV': 'false',
			'process.env.NODE_ENV': '"production"'
		},
		bundle: true,
		platform: 'browser',
		conditions: ['browser'],
		format: 'iife',
		loader: { '.css': 'empty', '.tsx': 'tsx', '.ts': 'ts' },
		write: false,
		plugins: [
			{
				name: 'stem-row-parity-svelte-client',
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
	browser = await chromium.launch({ headless: true });
});

after(async () => {
	await browser?.close();
});

// Synthesized props shaped as StemRow.contract.ts; only deck_id and stems are read.
function deck() {
	const stems = ['vocal', 'instrumental', 'drums', 'bass', 'other'];
	return {
		deck_id: 1,
		stems: {
			status: 'ready',
			source: 'demucs',
			model: 'htdemucs',
			layout: 'demucs4',
			available_controls: stems,
			alignment: null,
			error: null,
			load: null,
			controls: Object.fromEntries(
				stems.map((stem) => [stem, { muted: false, solo: false, gain: 0.5, fx_send: 0 }])
			)
		}
	};
}

async function openHarness(t) {
	const page = await browser.newPage();
	const pageErrors = [];
	page.on('pageerror', (error) => pageErrors.push(error.message));
	t.after(async () => {
		try {
			await page.evaluate(() => window.parityHarness?.unmount());
		} finally {
			await page.close();
		}
		assert.deepEqual(pageErrors, [], 'twins must not throw browser errors');
	});
	// A routed origin, not about:blank: wheel-adjust reads window.localStorage at module load.
	await page.route(HARNESS_URL, (route) =>
		route.fulfill({
			contentType: 'text/html',
			body: '<!doctype html><div id="svelte"></div><div id="react"></div>'
		})
	);
	await page.goto(HARNESS_URL);
	await page.addScriptTag({ content: bundle });
	assert.ok(
		await page.evaluate(() => window.parityHarness !== undefined),
		`harness missing; errors ${JSON.stringify(pageErrors)}`
	);
	return page;
}

/** Every attribute the parity check compares, plus the chip's index among the row's buttons. */
function describeChip(page, rootId) {
	return page.evaluate(
		({ rootId, chipSelector }) => {
			const root = document.getElementById(rootId);
			const chip = root.querySelector(chipSelector);
			if (chip === null) return null;
			const buttons = Array.from(root.querySelectorAll('button'));
			return {
				tag: chip.tagName,
				type: chip.getAttribute('type'),
				classes: Array.from(chip.classList)
					.filter((c) => !c.startsWith('svelte-'))
					.sort(),
				testid: chip.getAttribute('data-testid'),
				ariaLabel: chip.getAttribute('aria-label'),
				title: chip.getAttribute('title'),
				text: chip.textContent.trim(),
				resetOpen: chip.hasAttribute('data-track-load-reset-open'),
				index: buttons.indexOf(chip),
				before: buttons[buttons.indexOf(chip) - 1]?.getAttribute('data-testid') ?? null,
				after: buttons[buttons.indexOf(chip) + 1]?.getAttribute('data-testid') ?? null
			};
		},
		{ rootId, chipSelector: CHIP }
	);
}

test('[if] the React deck island renders a stem row [then ⛔️] unless it has the RST chip', async (t) => {
	const page = await openHarness(t);
	await page.evaluate((d) => window.parityHarness.renderReact(d, false), deck());
	const chip = await describeChip(page, 'react');
	assert.ok(chip !== null, 'React stem row has no track-load-reset-deck-1 chip');
	assert.equal(chip.tag, 'BUTTON');
	assert.equal(chip.text, 'RST');
	assert.equal(
		chip.resetOpen,
		true,
		'chip lost data-track-load-reset-open, so the panel would close and reopen'
	);
});

test('[if] reset stems is enabled [then ⛔️] unless the React chip is armed', async (t) => {
	const page = await openHarness(t);
	await page.evaluate((d) => window.parityHarness.renderReact(d, false), deck());
	assert.deepEqual((await describeChip(page, 'react')).classes, ['reset-cfg']);
	await page.evaluate((d) => window.parityHarness.renderReact(d, true), deck());
	assert.deepEqual((await describeChip(page, 'react')).classes, ['armed', 'reset-cfg']);
	await page.evaluate((d) => window.parityHarness.renderReact(d, false), deck());
	assert.deepEqual((await describeChip(page, 'react')).classes, ['reset-cfg']);
});

test('[if] the RST chip is clicked in the React island [then ⛔️] unless it opens the panel once from the chip', async (t) => {
	const page = await openHarness(t);
	await page.evaluate((d) => window.parityHarness.renderReact(d, true), deck());
	await page.evaluate(() => {
		window.parentClicks = 0;
		// On body, above the React root: React delegates on the root itself, so a stopped
		// event still reaches other listeners on that element.
		document.body.addEventListener('click', () => (window.parentClicks += 1));
	});
	await page.locator(`#react ${CHIP}`).click();
	assert.deepEqual(await page.evaluate(() => window.parityHarness.calls), [
		{ action: 'reset', isChip: true }
	]);
	assert.equal(
		await page.evaluate(() => window.parentClicks),
		0,
		'RST click bubbled past the chip (stopPropagation lost)'
	);
});

test('[if] the Svelte and React rows are compared [then ⛔️] unless their RST chips match', async (t) => {
	const page = await openHarness(t);
	for (const armed of [false, true]) {
		await page.evaluate(
			({ d, armed }) => {
				document.getElementById('svelte').replaceChildren();
				window.parityHarness.mountSvelte(d, armed);
				window.parityHarness.renderReact(d, armed);
			},
			{ d: deck(), armed }
		);
		const svelte = await describeChip(page, 'svelte');
		const react = await describeChip(page, 'react');
		assert.ok(svelte !== null, 'Svelte stem row has no RST chip; the reference moved');
		assert.deepEqual(react, svelte, `RST chip differs between twins (armed=${armed})`);
		assert.equal(react.before, 'stem-quick-all-deck-1', 'RST must follow the quick-mode buttons');
	}
});

test('[if] the Deck React island omits the reset props [then ⛔️]', () => {
	const source = readFileSync(
		new URL('../../src/lib/components/rb/Deck.svelte', import.meta.url),
		'utf8'
	);
	const start = source.indexOf("import('./deck/StemRow.tsx')");
	assert.ok(start >= 0, 'Deck.svelte no longer mounts the React StemRow island');
	const island = source.slice(start, source.indexOf('/>', start));
	assert.ok(
		island.includes("stemsResetOn: trackLoadResetEnabled('stems')"),
		'React island lost stemsResetOn'
	);
	assert.ok(
		island.includes("onOpenResetConfig: (el: HTMLElement) => toggleTrackLoadResetPanel('stems'"),
		'React island lost onOpenResetConfig'
	);
});
