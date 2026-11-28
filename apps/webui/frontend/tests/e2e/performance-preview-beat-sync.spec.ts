/**
 * CUEOUT-15 R6 in a real page: a preview tempo-matches the playing master.
 *
 * The rules themselves are pinned by `tests/unit/preview-beat-sync.test.mjs`.
 * What only a browser can show is the wiring: that the setting is read, that
 * the master deck's live BPM is the one used, and that the rate reaches the
 * source node and is reported back over IPC.
 *
 * The tempos are derived from the master deck's own BPM at runtime rather than
 * hardcoded, so the test says what it means ("5 percent away matches, 3x does
 * not") on whatever fixture library it is pointed at.
 *
 * It is a `performance-*` spec, so it runs under
 * `tests/e2e/playwright.performance.config.ts`. That is the only config whose
 * fixture seeds beat grids (`--seed-rescue-playback`), and a master deck with
 * no grid reports no effective BPM, which is the one input this test cannot
 * do without. Its siblings `preview-cue-library` and `preview-space-stop` need
 * no tempo and stay on the root config.
 *
 * CUEOUT-6060 adds the phase half: with the setting on 'phase' (the default), a
 * click snaps onto the master's bar. The phase maths is measured in
 * `tests/unit/preview-beat-snap.test.mjs` and timed in
 * `tests/live/preview-beat-snap-harness.mjs`; this spec shows the wiring: the
 * clicked track's grid is fetched, the master is read, and the snap reaches
 * the source and is reported over IPC.
 *
 * Regression lines:
 * - if a preview does not take the master tempo then the operator auditions against a clashing pulse - broken
 * - if a tempo three times off is matched then a preview plays at a tempo the track cannot hold - broken
 * - if the setting is off and the preview is still re-pitched then the dropdown does nothing - broken
 * - if a 'phase' preview under a playing master does not snap then the default does nothing - broken
 */
import { expect, test, type Page } from '@playwright/test';

import type { PerformanceCommand, PerformanceState } from '../../src/lib/rb/performance-ipc.svelte';
import {
	closeSettingsOverlay,
	openSettingsOverlay,
	previewBeatSyncSelect
} from './support/performance-visible-layout';

const TRACK_ROW = '[data-testid="track-row"]';

async function _query(page: Page): Promise<PerformanceState> {
	return page.evaluate(() => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		return ipc.query();
	});
}

async function _dispatch(page: Page, command: PerformanceCommand): Promise<void> {
	await page.evaluate(async (cmd) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		await ipc.dispatch(cmd);
	}, command);
}

async function _stableIdOfRow(page: Page, index: number): Promise<string> {
	const id = await page.locator(TRACK_ROW).nth(index).getAttribute('data-stable-id');
	if (id === null) throw new Error(`row ${index} has no data-stable-id`);
	return id;
}

async function _startMasterWithUsableGrid(
	page: Page
): Promise<{ index: number; stable_id: string; bpm: number }> {
	const rowCount = await page.locator(TRACK_ROW).count();
	for (let index = 0; index < rowCount; index += 1) {
		const stable_id = await _stableIdOfRow(page, index);
		await _dispatch(page, { type: 'load', deck: 1, stable_id });
		await expect
			.poll(async () => (await _query(page)).decks[1].duration_ms, { timeout: 45_000 })
			.not.toBeNull();
		await _dispatch(page, { type: 'master', deck: 1 });
		await _dispatch(page, { type: 'play', deck: 1, playing: true });
		await expect
			.poll(async () => {
				const deck = (await _query(page)).decks[1];
				return deck.playing && deck.is_master && deck.effective_bpm !== null;
			})
			.toBe(true);

		const deck = (await _query(page)).decks[1];
		if (deck.beatgrid_ms.length >= 2 && deck.effective_bpm !== null) {
			return { index, stable_id, bpm: deck.effective_bpm };
		}

		await _dispatch(page, { type: 'play', deck: 1, playing: false });
		await _dispatch(page, { type: 'unload', deck: 1 });
	}

	throw new Error(
		`UNAVAILABLE: phase preview coverage requires a master track with at least two beat-grid entries; checked ${rowCount} fixture row(s)`
	);
}

async function _previewOnce(
	page: Page,
	stable_id: string,
	bpm: number
): Promise<PerformanceState['preview']> {
	await _dispatch(page, { type: 'preview_cue', stable_id, ratio: 0.3, bpm });
	await expect
		.poll(async () => (await _query(page)).preview.playing, { timeout: 30_000 })
		.toBe(true);
	const preview = (await _query(page)).preview;
	await _dispatch(page, { type: 'preview_stop' });
	return preview;
}

async function _previewRate(page: Page, stable_id: string, bpm: number): Promise<number> {
	return (await _previewOnce(page, stable_id, bpm)).rate;
}

/** Open the settings overlay, find the row by its accessible label, pick an option. */
async function _setPreviewBeatSync(page: Page, value: 'off' | 'tempo' | 'phase'): Promise<void> {
	await openSettingsOverlay(page);
	const select = previewBeatSyncSelect(page);
	await expect(select, 'preview beat-sync enum must be visible in settings').toBeVisible();
	await select.selectOption(value);
	await closeSettingsOverlay(page);
	await expect(select).toBeHidden();
}

test('a preview takes the master deck tempo when the match fits, and never when it does not', async ({
	page
}) => {
	// ?muted=1 mutes after the silence watchdog's tap, so the master deck can
	// really play without the room hearing it.
	await page.goto('/performance?muted=1');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await expect.poll(async () => page.locator(TRACK_ROW).count()).toBeGreaterThan(1);

	const master = await _startMasterWithUsableGrid(page);
	const onAir = master.stable_id;
	const masterBpm = master.bpm;
	const previewed = await _stableIdOfRow(page, master.index === 0 ? 1 : 0);

	// CUEOUT-6060, the default: a usable master grid is required, so this
	// assertion can never silently disappear when fixture coverage changes.
	const snapped = await _previewOnce(page, onAir, masterBpm);
	expect(
		snapped.snap,
		`if a 'phase' preview under a playing master does not snap then the default does nothing - broken (refusal: ${snapped.snap_refusal})`
	).not.toBeNull();
	expect(snapped.snap_refusal).toBeNull();
	expect(snapped.rate).toBeCloseTo((await _query(page)).decks[1].pitch, 3);

	// The R6 checks below use invented row BPMs, which only the tempo mode
	// reads (a snap takes its tempo from the real grids).
	await _setPreviewBeatSync(page, 'tempo');

	// A track 5 percent slower than the master: inside the range, so it matches.
	const inRange = await _previewRate(page, previewed, masterBpm / 1.05);
	expect(
		inRange,
		'if a preview does not take the master tempo then the operator auditions against a clashing pulse - broken'
	).toBeCloseTo(1.05, 3);

	// Three times off is outside the range and is not a half or double fold.
	const outOfRange = await _previewRate(page, previewed, masterBpm / 3);
	expect(
		outOfRange,
		'if a tempo three times off is matched then a preview plays at a tempo the track cannot hold - broken'
	).toBe(1);

	// The dropdown itself, driven the way the operator drives it.
	await _setPreviewBeatSync(page, 'off');
	const switchedOff = await _previewRate(page, previewed, masterBpm / 1.05);
	expect(
		switchedOff,
		'if the setting is off and the preview is still re-pitched then the dropdown does nothing - broken'
	).toBe(1);

	await _setPreviewBeatSync(page, 'phase');
	await _dispatch(page, { type: 'play', deck: 1, playing: false });
	await _dispatch(page, { type: 'unload', deck: 1 });
});
