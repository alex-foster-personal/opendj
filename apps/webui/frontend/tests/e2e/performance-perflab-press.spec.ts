import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { fixtureManifestExists, primaryFixtureStableId } from './support/fixture-manifest';

interface PressRow {
	action: string;
	t0: number | null;
	press_error: string | null;
	input: { control: string; event: string } | null;
	reflected_ms: number | null;
	rendered_ms: number | null;
	next_frame_ms: number | null;
	detectors: string[];
}

interface PressOptions {
	action: string;
	deck: number;
	FADER_OPEN: number;
	EQ_UNITY: number;
	attribution?: boolean;
	inputTimeoutMs?: number;
}

interface PerflabObserverStats {
	created: number;
	live: Set<MutationObserver>;
}

interface PerflabPageWindow {
	__perflabArmed: string | null;
	__perflabObserverStats: PerflabObserverStats;
	__perflabRenderedControl: (...args: unknown[]) => boolean;
	__perflabOrdering: { mode: string; writeAt: number } | null;
	MutationObserver: typeof MutationObserver;
	musicDjToolsPerformance: {
		query: () => unknown;
	};
}

interface PerfLabModule {
	PRESS_INIT: string;
	press(page: Page, options: PressOptions): Promise<PressRow>;
}

const perfLab = (await import(
	new URL('../../../../../scripts/perf/lab/press.mjs', import.meta.url).href
)) as unknown as PerfLabModule;
const UI_BASE = (process.env.PERFORMANCE_E2E_BASE_URL ?? '').replace(/\/$/, '');
const FIXTURE_MANIFEST = fileURLToPath(
	new URL('./fixtures/performance-playwright-data/fixture-manifest.json', import.meta.url)
);
const FADER_OPEN = 1;
const EQ_UNITY = 0.5;

async function waitForPerformanceIpc(page: Page): Promise<void> {
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1, null, {
		timeout: 60_000
	});
}

async function state(page: Page): Promise<{
	decks: Record<number, { stable_id: string | null; playing: boolean; transport_pending: boolean }>;
	mixer: { channels: Record<number, { fader: number; eq_low: number }> };
}> {
	return page.evaluate(() => window.musicDjToolsPerformance!.query());
}

async function command(page: Page, message: unknown): Promise<void> {
	await page.evaluate(async (commandMessage) => {
		await window.musicDjToolsPerformance!.dispatch(commandMessage);
	}, message);
}

async function prepare(page: Page): Promise<void> {
	if (process.env.PERFORMANCE_E2E_FIXTURE === '0') {
		test.skip(
			true,
			'UNAVAILABLE: this production press spec requires the disposable performance fixture'
		);
	}
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.addInitScript({ content: perfLab.PRESS_INIT });
	await page.goto(`${UI_BASE}/performance`);
	await expect(page.getByLabel('Open DJ launch animation')).toBeHidden({ timeout: 30_000 });
	await waitForPerformanceIpc(page);
	expect(fixtureManifestExists(FIXTURE_MANIFEST)).toBe(true);
	const stableId = primaryFixtureStableId(FIXTURE_MANIFEST);
	await command(page, { type: 'load', deck: 1, stable_id: stableId });
	await expect
		.poll(async () => (await state(page)).decks[1]?.stable_id, { timeout: 30_000 })
		.toBe(stableId);
	await expect
		.poll(async () => (await state(page)).decks[1]?.transport_pending, { timeout: 30_000 })
		.toBe(false);
}

async function countPressObservers(page: Page): Promise<void> {
	await page.evaluate(() => {
		const target = window as unknown as PerflabPageWindow;
		const RealObserver = window.MutationObserver;
		const stats: PerflabObserverStats = { created: 0, live: new Set<MutationObserver>() };
		target.__perflabObserverStats = stats;
		target.MutationObserver = class extends RealObserver {
			observe(node: Node, options?: MutationObserverInit): void {
				if (options?.attributes) {
					stats.created += 1;
					stats.live.add(this);
				}
				super.observe(node, options);
			}
			disconnect(): void {
				stats.live.delete(this);
				super.disconnect();
			}
		} as unknown as typeof MutationObserver;
	});
}

async function observerStats(page: Page): Promise<{ created: number; live: number }> {
	return page.evaluate(() => {
		const stats = (window as unknown as PerflabPageWindow).__perflabObserverStats;
		return { created: stats.created, live: stats.live.size };
	});
}

async function installOrderingProbe(page: Page, mode: string): Promise<void> {
	await page.evaluate((writeMode) => {
		const target = window as unknown as PerflabPageWindow;
		target.__perflabOrdering = null;
		const play = document.querySelector('[data-testid="play-deck-1"]');
		if (!play) throw new Error('production play control is missing');
		const write = () => {
			target.__perflabOrdering = { mode: writeMode, writeAt: performance.now() };
		};
		play.addEventListener(
			'click',
			() => {
				if (writeMode === 'sync') write();
				else if (writeMode === 'microtask') queueMicrotask(write);
				else requestAnimationFrame(write);
			},
			{ capture: true, once: true }
		);
	}, mode);
}

function assertMeasured(row: PressRow, control: string, event: string): void {
	expect(row.press_error, `${row.action} must reach the production handler`).toBeNull();
	expect(row.input).toEqual({ control, event });
	for (const value of [row.reflected_ms, row.rendered_ms, row.next_frame_ms]) {
		expect(value).not.toBeNull();
		if (value === null) throw new Error(`${row.action} did not produce a timing`);
		expect(Number.isFinite(value) && value >= 0).toBe(true);
	}
	expect(row.next_frame_ms).toBe(row.rendered_ms);
}

async function press(
	page: Page,
	action: string,
	attribution: boolean,
	inputTimeoutMs?: number
): Promise<PressRow> {
	const options: PressOptions = {
		action,
		deck: 1,
		FADER_OPEN,
		EQ_UNITY,
		attribution
	};
	if (inputTimeoutMs !== undefined) options.inputTimeoutMs = inputTimeoutMs;
	return perfLab.press(page, options);
}

test('perf-lab presses the production controls in both timing passes', async ({ page }) => {
	test.setTimeout(120_000);
	await prepare(page);

	for (const attribution of [false, true]) {
		await command(page, { type: 'play', deck: 1, playing: false });
		await expect.poll(async () => (await state(page)).decks[1]?.playing).toBe(false);
		const play = await press(page, 'play', attribution);
		assertMeasured(play, 'play-deck-1', 'click');
		await expect(page.getByTestId('play-deck-1')).toHaveAttribute('aria-pressed', 'true');

		await command(page, { type: 'play', deck: 1, playing: false });
		await expect.poll(async () => (await state(page)).decks[1]?.playing).toBe(false);
		await command(page, { type: 'play', deck: 1, playing: true });
		await expect.poll(async () => (await state(page)).decks[1]?.playing).toBe(true);
		const pause = await press(page, 'pause', attribution);
		assertMeasured(pause, 'play-deck-1', 'click');
		await expect(page.getByTestId('play-deck-1')).toHaveAttribute('aria-pressed', 'false');

		await command(page, { type: 'fader', deck: 1, value: FADER_OPEN });
		const faderCut = await press(page, 'fader_cut', attribution);
		assertMeasured(faderCut, 'channel-1-fader', 'pointerdown');
		await expect(page.getByTestId('channel-1-fader')).toHaveAttribute('aria-valuenow', '0');

		await command(page, { type: 'fader', deck: 1, value: 0 });
		const faderOpen = await press(page, 'fader_open', attribution);
		assertMeasured(faderOpen, 'channel-1-fader', 'pointerdown');
		await expect(page.getByTestId('channel-1-fader')).toHaveAttribute('aria-valuenow', '1');

		await command(page, { type: 'eq', deck: 1, band: 'low', value: EQ_UNITY });
		const eqKill = await press(page, 'eq_low_kill', attribution);
		assertMeasured(eqKill, 'knob-1:low', 'pointermove');
		await expect(page.getByTestId('knob-1:low')).toHaveAttribute('aria-valuenow', '0');

		await command(page, { type: 'eq', deck: 1, band: 'low', value: 0 });
		const eqRestore = await press(page, 'eq_low_restore', attribution);
		assertMeasured(eqRestore, 'knob-1:low', 'dblclick');
		await expect(page.getByTestId('knob-1:low')).toHaveAttribute('aria-valuenow', String(EQ_UNITY));
	}
});

test('a production handler workload is inside the measured press', async ({ page }) => {
	test.setTimeout(90_000);
	await prepare(page);
	await command(page, { type: 'play', deck: 1, playing: false });
	await page.evaluate(() => {
		window.addEventListener(
			'click',
			() => {
				const start = performance.now();
				while (performance.now() - start < 20) {
					// Deliberate instrument-only workload before the real component handler.
				}
			},
			true
		);
	});
	const row = await press(page, 'play', false);
	assertMeasured(row, 'play-deck-1', 'click');
	expect(row.reflected_ms).not.toBeNull();
	expect(row.reflected_ms as number).toBeGreaterThanOrEqual(18);
});

test('a missing production control is unknown while its neighbor remains usable', async ({
	page
}) => {
	test.setTimeout(90_000);
	await prepare(page);
	await page.getByTestId('play-deck-1').evaluate((node) => node.remove());
	const missing = await press(page, 'play', false);
	expect(missing.press_error).toContain('control play-deck-1: 0 elements');
	expect(missing.rendered_ms).toBeNull();
	expect(missing.next_frame_ms).toBeNull();

	await command(page, { type: 'fader', deck: 1, value: 0 });
	const neighbor = await press(page, 'fader_open', false);
	assertMeasured(neighbor, 'channel-1-fader', 'pointerdown');
});

test('the production endpoint follows sync, microtask, and rAF writes in both passes', async ({
	page
}) => {
	test.setTimeout(120_000);
	await prepare(page);
	for (const attribution of [false, true]) {
		for (const mode of ['sync', 'microtask', 'raf']) {
			await command(page, { type: 'play', deck: 1, playing: false });
			await expect.poll(async () => (await state(page)).decks[1]?.playing).toBe(false);
			await installOrderingProbe(page, mode);
			const row = await press(page, 'play', attribution);
			assertMeasured(row, 'play-deck-1', 'click');
			const ordering = await page.evaluate(
				() => (window as unknown as PerflabPageWindow).__perflabOrdering
			);
			expect(ordering?.mode).toBe(mode);
			if (row.t0 === null || row.rendered_ms === null || ordering === null) {
				throw new Error(
					`${mode} ${attribution ? 'attribution' : 'budget'} ordering did not produce a boundary`
				);
			}
			expect(row.t0 + row.rendered_ms).toBeGreaterThanOrEqual(ordering.writeAt);
		}
	}
});

test('the production render observer is cleaned up on every exit path', async ({ page }) => {
	test.setTimeout(120_000);
	await prepare(page);
	await countPressObservers(page);
	await command(page, { type: 'play', deck: 1, playing: false });
	const success = await press(page, 'play', true);
	assertMeasured(success, 'play-deck-1', 'click');
	expect(await observerStats(page)).toEqual({ created: 1, live: 0 });

	await prepare(page);
	await countPressObservers(page);
	await page.evaluate(() => {
		(window as unknown as PerflabPageWindow).__perflabRenderedControl = () => false;
	});
	await command(page, { type: 'play', deck: 1, playing: false });
	const noRender = await press(page, 'play', true);
	expect(noRender.press_error).toBeNull();
	expect(noRender.rendered_ms).toBeNull();
	expect(await observerStats(page)).toEqual({ created: 1, live: 0 });

	await prepare(page);
	await countPressObservers(page);
	await page.evaluate(() => {
		const target = window as unknown as PerflabPageWindow;
		let armed: string | null = null;
		Object.defineProperty(target, '__perflabArmed', {
			configurable: true,
			get: () => armed,
			set: (value: string | null) => {
				armed = value;
				if (value) {
					const cover = document.createElement('div');
					cover.dataset.perflabInputBlocker = 'true';
					cover.style.cssText = 'position:fixed;inset:0;z-index:2147483647';
					document.body.append(cover);
				}
			}
		});
	});
	await command(page, { type: 'play', deck: 1, playing: false });
	const noInput = await press(page, 'play', false, 100);
	expect(noInput.press_error).toContain('no click reached it');
	expect(noInput.rendered_ms).toBeNull();
	expect(await observerStats(page)).toEqual({ created: 1, live: 0 });

	await prepare(page);
	await countPressObservers(page);
	await page.evaluate(() => {
		(window as unknown as PerflabPageWindow).musicDjToolsPerformance.query = () => {
			throw new Error('planted query exception');
		};
	});
	await command(page, { type: 'play', deck: 1, playing: false });
	await expect(press(page, 'play', true)).rejects.toThrow('planted query exception');
	expect(await observerStats(page)).toEqual({ created: 1, live: 0 });
});

test('production attribution includes the showing frame and excludes the following frame', async ({
	page
}) => {
	test.setTimeout(180_000);
	await prepare(page);
	await command(page, { type: 'play', deck: 1, playing: false });
	await page.evaluate(() => {
		const play = document.querySelector('[data-testid="play-deck-1"]');
		if (!play) throw new Error('production play control is missing');
		const observer = new MutationObserver(() => {
			const style = document.createElement('style');
			style.textContent =
				'[data-testid="play-deck-1"] { filter: blur(1px); box-shadow: 0 0 18px 6px #f00; }';
			document.head.append(style);
			const start = performance.now();
			while (performance.now() - start < 15) {
				// Showing-frame work is deliberately planted on the real control.
			}
			requestAnimationFrame(() => {
				requestAnimationFrame(() => {
					const followingStart = performance.now();
					while (performance.now() - followingStart < 40) {
						// This must remain outside the press window.
					}
				});
			});
		});
		observer.observe(play, { attributes: true, attributeFilter: ['aria-pressed'] });
		document.addEventListener(
			'click',
			() => {
				const start = performance.now();
				while (performance.now() - start < 30) {
					// Harness work is separated by the existing probe measure.
				}
				performance.measure('perflab:probe', { start, end: performance.now() });
			},
			true
		);
	});

	const cdp = await page.context().newCDPSession(page);
	const categories = [
		'toplevel',
		'blink',
		'blink.user_timing',
		'devtools.timeline',
		'v8',
		'v8.execute',
		'input',
		'cc',
		'disabled-by-default-devtools.timeline'
	];
	await cdp.send('Tracing.start', {
		transferMode: 'ReturnAsStream',
		streamFormat: 'proto',
		traceConfig: { includedCategories: categories }
	});
	const row = await press(page, 'play', true);
	assertMeasured(row, 'play-deck-1', 'click');
	const tracingComplete = new Promise<{ stream: string }>((resolve) =>
		cdp.once('Tracing.tracingComplete', (payload: unknown) =>
			resolve(payload as { stream: string })
		)
	);
	await cdp.send('Tracing.end');
	const { stream } = await tracingComplete;

	const traceDir = mkdtempSync(join(tmpdir(), 'opendj-perflab-'));
	const tracePath = join(traceDir, 'trace.pftrace');
	try {
		const chunks: Buffer[] = [];
		for (;;) {
			const response = (await cdp.send('IO.read', {
				handle: stream,
				size: 8 << 20
			})) as unknown as {
				data?: string;
				base64Encoded?: boolean;
				eof?: boolean;
			};
			if (response.data) {
				chunks.push(Buffer.from(response.data, response.base64Encoded ? 'base64' : 'utf8'));
			}
			if (response.eof) break;
		}
		writeFileSync(tracePath, Buffer.concat(chunks));
		const analyzerPath = fileURLToPath(
			new URL('../../../../../scripts/perf/lab/analyze.py', import.meta.url)
		);
		const analysisCode = `
import importlib.util, json, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("perflab_analyze", sys.argv[1])
analyze = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analyze)
run = Path(sys.argv[2])
trace = analyze.open_trace(run)
assert trace is not None, "no trace.pftrace"
attributed, harness = analyze._press_window_attribution(trace)
windows = analyze.q(trace, "select name, dur from slice where name like 'perflab:latency:%' and dur > 0")
print(json.dumps({"attributed": attributed, "harness": harness, "windows": windows}))
`;
		const analysis = execFileSync(
			'uv',
			[
				'run',
				'--offline',
				'--no-project',
				'--with',
				'perfetto>=0.11',
				'--with',
				'psutil',
				'python',
				'-I',
				'-c',
				analysisCode,
				analyzerPath,
				traceDir
			],
			{ cwd: fileURLToPath(new URL('../../../../../', import.meta.url)), encoding: 'utf8' }
		);
		const result = JSON.parse(analysis.trim().split('\n').at(-1) ?? '{}') as {
			attributed: Record<string, Record<string, number>>;
			harness: Record<string, number>;
			windows: Array<{ name: string; dur: number }>;
		};
		const attributedPlay = result.attributed.play ?? {};
		expect((attributedPlay.style ?? 0) + (attributedPlay.paint ?? 0)).toBeGreaterThan(0);
		expect(result.harness.play ?? 0).toBeGreaterThan(0);
		const playWindows = result.windows.filter((window) => window.name === 'perflab:latency:play');
		expect(playWindows.length).toBeGreaterThan(0);
		expect(Math.max(...playWindows.map((window) => window.dur)) / 1_000_000).toBeLessThan(500);
		expect(row.detectors ?? []).toEqual([]);
	} catch (error) {
		const failure = error as unknown as { message?: string; stderr?: string | Buffer };
		const stderr =
			typeof failure.stderr === 'string' ? failure.stderr : (failure.stderr?.toString() ?? '');
		if (failure.message?.includes('ENOENT') || stderr.includes('No solution found')) {
			test.skip(
				true,
				'UNAVAILABLE: perfetto trace processing is not installed in the offline tool cache'
			);
			return;
		}
		throw error;
	} finally {
		rmSync(traceDir, { recursive: true, force: true });
	}
});
