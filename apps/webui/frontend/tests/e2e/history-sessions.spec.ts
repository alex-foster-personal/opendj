/** NAV-16618: real session stores, history routes and the mounted browser command adapter. */
import { expect, test, type Locator, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../../../../../', import.meta.url));
const DATA_DIR = fileURLToPath(new URL('./fixtures/root-playwright-data', import.meta.url));
const PLAYED_FILE = `${DATA_DIR}/state/session/played.json`;
const CURRENT_PANE = 'history-session:current';

type Seed = { stable_ids: [string, string]; session_id: string };

function seed(mode: 'populated' | 'empty'): Seed {
	return JSON.parse(
		execFileSync(
			'uv',
			[
				'run',
				'--no-sync',
				'python',
				'-m',
				'apps.webui.frontend.tests.e2e.support.history_sessions_fixture',
				'--data-dir',
				DATA_DIR,
				'--mode',
				mode
			],
			{ cwd: ROOT, encoding: 'utf8' }
		)
	) as Seed;
}

async function openHistory(page: Page): Promise<void> {
	await page.addInitScript(() => sessionStorage.setItem('odj.enrich-card.hidden', '1'));
	await page.setViewportSize({ width: 1440, height: 1000 });
	await page.goto('/performance?muted=1');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await page.getByTestId('rail-history').click();
	await expect(page.getByTestId('history-panel')).toBeVisible();
}

async function selectPane(page: Page, playlistId: string): Promise<void> {
	await page.evaluate(async (playlist_id) => {
		await window.musicDjToolsPerformance!.dispatch({
			type: 'browser_select_playlist',
			playlist_id
		});
	}, playlistId);
}

/** A column header by its printed label: its accessible name is the whole explainer (#1092). */
function header(page: Page, label: string): Locator {
	return page.getByRole('columnheader').filter({ has: page.getByText(label, { exact: true }) });
}

async function visibleIds(page: Page): Promise<string[]> {
	return page
		.getByTestId('track-row')
		.evaluateAll((rows) => rows.map((row) => row.getAttribute('data-stable-id') ?? ''));
}

test.beforeEach(() => test.setTimeout(120_000));

test('current and prior sessions reuse collection rows through rail clicks and commands', async ({
	page
}) => {
	const fixture = seed('populated');
	await openHistory(page);
	const current = page.getByTestId('history-current-session');
	await expect(current).toContainText('1');
	await current.click();
	await expect.poll(() => visibleIds(page)).toEqual([fixture.stable_ids[0]]);
	await expect(header(page, 'Track Title')).toBeVisible();
	await expect(header(page, 'Artist')).toBeVisible();
	await expect(header(page, 'Played at')).toBeVisible();
	await expect(page.getByTestId('history-play')).toHaveCount(0);

	const prior = page.getByTestId('history-set-session');
	await expect(prior).toContainText('3');
	await prior.click();
	const repeatedIds = [fixture.stable_ids[0], fixture.stable_ids[1], fixture.stable_ids[0]];
	await expect.poll(() => visibleIds(page)).toEqual(repeatedIds);
	await page.getByTitle('Back - previous playlist + selection', { exact: true }).click();
	await expect.poll(() => visibleIds(page)).toEqual([fixture.stable_ids[0]]);

	await selectPane(page, `history-session:set:${encodeURIComponent(fixture.session_id)}`);
	await expect.poll(() => visibleIds(page)).toEqual(repeatedIds);
	await selectPane(page, CURRENT_PANE);
	await expect.poll(() => visibleIds(page)).toEqual([fixture.stable_ids[0]]);
	// The real tracker POST acknowledges the document before the UI refreshes it.
	await page.evaluate(async (stableId) => {
		const moduleUrl = new URL('/src/lib/rb/session-played.svelte.ts', location.href).href;
		const tracker = (await import(
			moduleUrl
		)) as typeof import('../../src/lib/rb/session-played.svelte');
		tracker.recordSessionPlayed([stableId]);
	}, fixture.stable_ids[1]);
	await expect.poll(() => visibleIds(page)).toEqual(fixture.stable_ids);
	await expect(current).toContainText('2');
	await page
		.getByTestId('history-panel')
		.getByRole('button', { name: 'Collection', exact: true })
		.click();
	await expect(page.getByTestId('history-panel')).toHaveCount(0);
	await expect(page.getByTestId('track-row')).toHaveCount(2);
});

test('empty session history stays distinct from a failing read and recovers on Retry', async ({
	page
}) => {
	seed('empty');
	await openHistory(page);
	await expect(page.getByTestId('history-panel')).toContainText('No session history');
	await selectPane(page, CURRENT_PANE);
	await expect(page.getByTestId('track-row')).toHaveCount(0);
	await expect(page.getByTestId('history-session-retry')).toHaveCount(0);
	await selectPane(page, 'all');
	await page.getByTestId('rail-history').click();

	const saved = readFileSync(PLAYED_FILE);
	try {
		// Corrupt only this run's disposable store. No HTTP interception or fabricated response.
		writeFileSync(PLAYED_FILE, '{corrupt history fixture', 'utf8');
		await page.getByTestId('history-sessions-refresh').click();
		await expect(page.getByTestId('history-sessions-retry')).toBeVisible();
		await expect(page.getByTestId('history-panel')).toContainText('session history read failed');
		const result = await page.evaluate(async () => {
			try {
				await window.musicDjToolsPerformance!.dispatch({
					type: 'browser_select_playlist',
					playlist_id: 'history-session:current'
				});
				return 'unexpected success';
			} catch (error: unknown) {
				return String(error);
			}
		});
		expect(result).not.toBe('unexpected success');
		await expect(page.getByTestId('history-session-retry')).toBeVisible();
	} finally {
		writeFileSync(PLAYED_FILE, saved);
	}
	await page.getByTestId('history-sessions-retry').click();
	await expect(page.getByTestId('history-panel')).toContainText('No session history');
	await page.getByTestId('history-session-retry').click();
	await expect(page.getByTestId('history-session-retry')).toHaveCount(0);
	await expect(page.getByTestId('track-row')).toHaveCount(0);
});
