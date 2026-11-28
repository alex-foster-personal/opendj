/**
 * DECKUX-13420 / PR #16572: the pitch fader on a playing Beat Sync follower is
 * ignored the rekordbox way, no tempo command and no error toast. The unit
 * test covers `pitchFaderSendsTempo`; this flow proves Deck.svelte actually
 * consults it, through the real fader, engine and toast tray.
 *
 * The root fixture has one own-beatgrid track (bpm_provenance_fixture.py), so
 * both decks load that track. Deck 1 is pitched up first, so "follower tempo
 * equals the master" is not true by accident of identical defaults.
 *
 *   [if] Deck.svelte sends a tempo command for a locked follower [then ⛔️] the bus history count and the no-toast check fail
 *   [if] a follower pitch fader move changes the follower tempo [then ⛔️] the equal-tempo assertion fails
 *   [if] the fader stays inert after Beat Sync is off [then ⛔️] the tempo-changes assertion fails
 */
import { expect, test, type Page } from '@playwright/test';

import type { PerformanceCommand } from '../../src/lib/rb/performance-ipc.svelte';
import type { DeckId } from '../../src/lib/rb/deck-slots';

import { waitForPerformanceIpc } from './support/performance-ready';

const MASTER_PITCH = 1.02;
const TEMPO_TOLERANCE = 0.003;

async function dispatch(page: Page, command: PerformanceCommand): Promise<void> {
	await page.evaluate(async (cmd) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		await ipc.dispatch(cmd);
	}, command);
}

async function deckPitch(page: Page, deck: DeckId): Promise<number> {
	return page.evaluate((id) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		return ipc.query().decks[id].pitch;
	}, deck);
}

/** Follower over master effective BPM, minus one: 0 when the tempos match. */
async function followerTempoOffset(page: Page): Promise<number> {
	return page.evaluate(() => {
		const decks = window.musicDjToolsPerformance!.query().decks;
		const master = decks[1].effective_bpm ?? Number.NaN;
		const follower = decks[2].effective_bpm ?? Number.NaN;
		return Math.abs(follower / master - 1);
	});
}

function historySeq(id: string): number {
	const match = /^pc-(\d+)$/.exec(id);
	if (match === null) throw new Error(`unexpected bus history id ${id}`);
	return Number(match[1]);
}

async function busHistory(page: Page): Promise<{ id: string; type: string }[]> {
	return page.evaluate(() =>
		window
			.musicDjToolsPerformance!.query()
			.history.map((entry) => ({ id: entry.id, type: entry.type }))
	);
}

async function busMark(page: Page): Promise<number> {
	return Math.max(0, ...(await busHistory(page)).map((entry) => historySeq(entry.id)));
}

async function tempoCommandsSince(page: Page, mark: number): Promise<number> {
	return (await busHistory(page)).filter(
		(entry) => historySeq(entry.id) > mark && entry.type === 'tempo'
	).length;
}

async function gridBeatCount(page: Page, deck: DeckId): Promise<number> {
	return page.evaluate(
		(id) => window.musicDjToolsPerformance?.query().decks[id].beatgrid_ms.length ?? 0,
		deck
	);
}

async function playing(page: Page, deck: DeckId): Promise<boolean> {
	return page.evaluate(
		(id) => window.musicDjToolsPerformance?.query().decks[id].playing === true,
		deck
	);
}

/** The one fixture row the BPM hover marks as carrying an own beatgrid. */
async function griddedStableId(page: Page): Promise<string> {
	await page.getByText('All Tracks', { exact: true }).first().click();
	const rows = page.locator('[data-testid="track-row"]');
	await expect(rows.first()).toBeVisible({ timeout: 30_000 });
	const ids = await rows.evaluateAll((els) =>
		els
			.filter((el) =>
				(el.querySelector('td.c-bpm')?.getAttribute('title') ?? '').includes('Beat grid:')
			)
			.map((el) => el.getAttribute('data-stable-id'))
	);
	expect(ids, 'root fixture rows with an own beatgrid (bpm_provenance_fixture.py)').toHaveLength(1);
	return ids[0] as string;
}

test('pitch fader on a playing Beat Sync follower is ignored with no toast, and works once sync is off', async ({
	page
}) => {
	test.setTimeout(90_000);
	await page.goto('/performance?muted=1');
	await waitForPerformanceIpc(page);
	const stableId = await griddedStableId(page);

	for (const deck of [1, 2] as const) {
		await dispatch(page, { type: 'load', deck, stable_id: stableId });
	}
	for (const deck of [1, 2] as const) {
		await expect
			.poll(() => gridBeatCount(page, deck), { message: `deck ${deck} grid` })
			.toBeGreaterThan(31);
	}
	await dispatch(page, { type: 'master', deck: 1 });
	await dispatch(page, { type: 'tempo', deck: 1, ratio: MASTER_PITCH });
	await dispatch(page, { type: 'beat_sync', deck: 2, enabled: true });
	// Start both on a gridded beat: at 0 ms the downbeat is extrapolated and bar sync refuses to lock.
	for (const [deck, beat] of [
		[1, 8],
		[2, 20]
	] as const) {
		const positionMs = await page.evaluate(
			([id, n]) => window.musicDjToolsPerformance!.query().decks[id].beatgrid_ms[n],
			[deck, beat] as const
		);
		await dispatch(page, { type: 'seek', deck, position_ms: positionMs });
		await dispatch(page, { type: 'play', deck, playing: true });
		await expect.poll(() => playing(page, deck), { message: `deck ${deck} playing` }).toBe(true);
	}
	// Phase correction keeps the follower within a fraction of a percent; one PageUp is 1%.
	await expect
		.poll(() => followerTempoOffset(page), { message: 'follower synced to master' })
		.toBeLessThan(TEMPO_TOLERANCE);

	const fader = page.getByTestId('pitch-fader-deck-2');
	const mark = await busMark(page);
	await fader.focus();
	await fader.press('PageUp');
	await fader.press('ArrowUp');
	// A barrier instead of a sleep: move the MASTER fader and wait for the
	// follower to track it. Any tempo command deck 2 sent above has been
	// answered by then, so its error toast would already be in the tray.
	const masterFader = page.getByTestId('pitch-fader-deck-1');
	await masterFader.focus();
	await masterFader.press('PageUp');
	await expect
		.poll(() => deckPitch(page, 1), { message: 'master fader moves tempo' })
		.toBeCloseTo(MASTER_PITCH + 0.01, 4);
	await expect
		.poll(() => followerTempoOffset(page), { message: 'follower tracks master only' })
		.toBeLessThan(TEMPO_TOLERANCE);
	await expect(page.getByText(/disable Beat Sync/i)).toHaveCount(0);
	await expect(page.locator('[data-toast-id].error')).toHaveCount(0);
	expect(await tempoCommandsSince(page, mark), 'only the master fader sent tempo').toBe(1);

	await dispatch(page, { type: 'beat_sync', deck: 2, enabled: false });
	await expect
		.poll(() =>
			page.evaluate(() => window.musicDjToolsPerformance!.query().decks[2].beat_sync_enabled)
		)
		.toBe(false);
	const unsyncedPitch = await deckPitch(page, 2);
	await fader.focus();
	await fader.press('PageUp');
	await expect
		.poll(async () => (await deckPitch(page, 2)) - unsyncedPitch, {
			message: 'unsynced fader moves tempo'
		})
		.toBeCloseTo(0.01, 3);
	await expect(page.locator('[data-toast-id].error')).toHaveCount(0);
});
