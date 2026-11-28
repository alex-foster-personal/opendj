// requirement: FXECHO-10722
// [if] OFF or level 0 changes a sample [then] the unit is not bit-exact dry, [else stop].
// [if] a live kernel swap clicks above 1.5 [then] the send/tail fade failed, [else stop].
// requirement: FXECHO-16967
// [if] two renders of one swap differ in any check [then] a kernel graph is not reproducible, [else stop].
// Real production insert and kernels through #9774's OfflineAudioContext harness.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { chromium } from 'playwright';

import { build } from './esbuild-tsconfig.mjs';

const ROOT = fileURLToPath(new URL('../..', import.meta.url));
const EFFECTS = ['spiral', 'helix', 'reverse_delay', 'multitap', 'tape'];
let browser;
let page;
const errors = [];

before(async () => {
	const result = await build({
		stdin: {
			contents: `
				export * as harness from './tests/e2e/support/fx-render-harness';
				export * as insert from './src/lib/rb/beat-fx-insert';
				export * as unit from './src/lib/rb/beat-fx-unit';
				export { parseBeatFxCommand } from './src/lib/rb/beat-fx';
				export { loadReverseDelayWorklet } from './src/lib/rb/fx/reverse-delay-kernel';`,
			resolveDir: ROOT,
			loader: 'ts'
		},
		alias: { $lib: `${ROOT}/src/lib` },
		bundle: true,
		platform: 'browser',
		format: 'iife',
		globalName: '__timeFx',
		write: false,
		plugins: [
			{
				name: 'real-worklet-url',
				setup(bundler) {
					bundler.onResolve({ filter: /\?url$/ }, (args) => {
						const source = args.path.replace(/\?url$/, '');
						return {
							path: source.startsWith('$lib/')
								? join(ROOT, 'src/lib', source.slice('$lib/'.length))
								: resolve(args.resolveDir, source),
							namespace: 'worklet-url'
						};
					});
					bundler.onLoad({ filter: /.*/, namespace: 'worklet-url' }, (args) => ({
						// Worklet fetches cannot rely on page routing. Keep the actual processor
						// bytes, but expose them as a browser-owned URL without a dev server.
						contents: `export default URL.createObjectURL(new Blob([${JSON.stringify(
							readFileSync(args.path, 'utf8')
						)}], { type: 'text/javascript' }));`,
						loader: 'js'
					}));
				}
			}
		]
	});
	browser = await chromium.launch({ headless: true });
	page = await browser.newPage();
	page.on('pageerror', (error) => errors.push(error.message));
	page.on('console', (message) => {
		if (message.type() === 'error') errors.push(message.text());
	});
	await page.route('http://localhost/', (route) =>
		route.fulfill({
			contentType: 'text/html',
			body: '<!doctype html><title>time FX render</title><link rel="icon" href="data:,">'
		})
	);
	await page.goto('http://localhost/');
	await page.addScriptTag({ content: result.outputFiles[0].text });
});

after(async () => {
	await browser?.close();
});

async function render(effect, level, enabled, next = null, abrupt = false) {
	return page.evaluate(
		async ({ effect, level, enabled, next, abrupt }) => {
			const { harness, insert, unit, parseBeatFxCommand, loadReverseDelayWorklet } =
				window.__timeFx;
			const factory = async (ctx, input, output) => {
				// Load the real processor, including when the first selection is another effect.
				await loadReverseDelayWorklet(ctx);
				const graph = insert.buildBeatFxInsert(ctx, output);
				insert.wireBeatFxChannel(graph, 1, input).connect(output);
				const state = { ...unit.DEFAULT_BEAT_FX_UNIT, host: null, tempo_bpm: 120 };
				return async (event) => {
					const old = graph.slot;
					unit.applyBeatFxUnitCommand(
						state,
						parseBeatFxCommand({ type: 'beat_fx', ...event.command }),
						ctx.currentTime
					);
					insert.syncBeatFxInsert(graph, state, ctx.currentTime);
					// Positive control: recreate the original immediate tail disposal defect.
					if (abrupt && old && old !== graph.slot) {
						old.returnGain.gain.cancelScheduledValues(ctx.currentTime);
						old.returnGain.gain.setValueAtTime(0, ctx.currentTime);
					}
					// Selection queues the real slot's splice on the module promise, even
					// after preload. Let that callback finish before offline audio advances.
					await loadReverseDelayWorklet(ctx);
				};
			};
			const events = [{ t: 0, command: { effect, level, enabled, beats: 1 / 4 } }];
			if (next) events.push({ t: 0.8, command: { effect: next } });
			const result = await harness.renderEffect(
				factory,
				{ kind: 'sweep', fromHz: 220, toHz: 221, seconds: 1.5, level: 0.1 },
				{
					events,
					moves: next ? [0.8] : [],
					settled: [
						[0.45, 0.75],
						[1.1, 1.4]
					]
				}
			);
			return { checks: result.checks, failures: harness.failures(result.checks) };
		},
		{ effect, level, enabled, next, abrupt }
	);
}

test(
	'every registered time slot is bit-exact dry at level 0 or OFF, and audible when enabled',
	{ timeout: 120_000 },
	async () => {
		for (const effect of EFFECTS) {
			for (const [level, enabled] of [
				[0, true],
				[0.6, false]
			]) {
				const result = await render(effect, level, enabled);
				assert.equal(result.checks.detentMaxAbsDiff, 0, `${effect} ${level}/${enabled}`);
				assert.deepEqual(result.failures, [], effect);
			}
			assert.ok(
				(await render(effect, 0.6, true)).checks.detentMaxAbsDiff > 1e-4,
				`${effect} must actually render wet`
			);
		}
		assert.deepEqual(errors, []);
	}
);

test(
	'every live time-slot swap stays within the 1.5 click budget; abrupt tail cut fails',
	{ timeout: 120_000 },
	async () => {
		for (const effect of EFFECTS) {
			for (const next of EFFECTS.filter((name) => name !== effect)) {
				const result = await render(effect, 0.6, true, next);
				assert.deepEqual(
					result.failures,
					[],
					`${effect} -> ${next}: ${JSON.stringify(result.checks)}`
				);
			}
		}
		const control = await render('helix', 0.6, true, 'reverse_delay', true);
		assert.ok(
			control.checks.clickRatios[0] > 1.5,
			'the click detector must see an abrupt old tail cut'
		);
		assert.deepEqual(errors, []);
	}
);

test(
	'a spiral swap renders bit-identically every time (issue #16962)',
	{ timeout: 120_000 },
	async () => {
		// Spiral's allpasses once tapped their loop sum, so Chromium ran each loop either way round per
		// build and this pair clicked 0.3 or 3.2 at random. Six renders caught that nearly every time.
		const first = await render('spiral', 0.6, true, 'helix');
		for (let i = 1; i < 6; i++) {
			assert.deepEqual(
				(await render('spiral', 0.6, true, 'helix')).checks,
				first.checks,
				`render ${i}`
			);
		}
		assert.deepEqual(errors, []);
	}
);
