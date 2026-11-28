// requirement: USBPLAY-13
/**
 * USBPLAY-13 browser acceptance through the rendered mounted-stick table:
 * missing audio is visibly broken and refused, while export play counts and
 * playable controls reach the same table.
 *
 * The USB responses are synthesized test input. The real page parser, pane,
 * table, context menu, load confirmation and refusal state remain in use.
 */
import { expect, test, type Page } from '@playwright/test';

import type { PerformanceState } from '../../src/lib/rb/performance-ipc.svelte';
import { spendBootLanding } from './support/boot-landing';
import {
	USB_BROKEN_LIBRARY,
	USB_BROKEN_MISSING_ID,
	USB_BROKEN_PLAYED_ID,
	USB_BROKEN_UNPLAYED_ID,
	USB_BROKEN_VOLUME_UUID,
	USB_BROKEN_VOLUMES_LIST
} from './support/usb-broken-rows-fixture';

const PREFS_STORAGE_KEY = 'mdt.rb.ui-prefs.v1';
const LIBRARY_PATH = '**/api/v1/usb/volumes/*/library';
const PANEL = '[data-testid="browser-panel"]';
const ROW = `${PANEL} [data-testid="track-row"]`;
const MISSING_TITLE = 'cannot load: audio file missing on disk (broken link)';
const MISSING_REASON = 'the audio file is missing - use Relocate first';

function rowFor(page: Page, stableId: string) {
	return page.locator(`${ROW}[data-stable-id="${stableId}"]`);
}

async function queryPerformance(page: Page): Promise<PerformanceState> {
	return page.evaluate(() => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		return ipc.query();
	});
}

async function installVolumeListing(page: Page): Promise<void> {
	await page.route('**/api/v1/usb/volumes', async (route) => {
		const url = new URL(route.request().url());
		if (url.pathname !== '/api/v1/usb/volumes') {
			await route.continue();
			return;
		}
		await route.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify(USB_BROKEN_VOLUMES_LIST)
		});
	});
}

async function openStickAllTracks(page: Page): Promise<void> {
	await page.addInitScript(() => sessionStorage.setItem('odj.enrich-card.hidden', '1'));
	await page.addInitScript((prefsKey) => {
		const raw = window.localStorage.getItem(prefsKey);
		let prefs: Record<string, unknown> = {};
		if (raw !== null) {
			const parsed: unknown = JSON.parse(raw);
			if (typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed)) {
				prefs = Object.fromEntries(Object.entries(parsed));
			}
		}
		prefs.hide_broken_links = false;
		window.localStorage.setItem(prefsKey, JSON.stringify(prefs));
	}, PREFS_STORAGE_KEY);
	await page.route(LIBRARY_PATH, async (route) => {
		await route.fulfill({
			status: 200,
			contentType: 'application/json',
			body: JSON.stringify(USB_BROKEN_LIBRARY)
		});
	});
	await page.goto('/performance?muted=1');
	await expect(page.getByTestId('browser-panel')).toBeVisible({ timeout: 60_000 });
	await page.getByTestId('library-source-usbs').click();
	const stickRow = page.getByTestId('usb-source-row').filter({ hasText: 'USBPLAY-13 STICK' });
	await expect(stickRow).toBeVisible({ timeout: 15_000 });
	await stickRow.click();
	const allTracks = page
		.getByTestId('usb-stick-node')
		.filter({ hasText: 'All tracks' })
		.and(page.locator(`[data-pane-id="usbpl:${USB_BROKEN_VOLUME_UUID}:all"]`));
	await expect(allTracks).toBeVisible({ timeout: 15_000 });
	const libraryRead = page.waitForResponse(
		(response) =>
			response.request().method() === 'GET' &&
			new URL(response.url()).pathname.includes('/api/v1/usb/volumes/') &&
			new URL(response.url()).pathname.endsWith('/library')
	);
	await allTracks.click();
	await libraryRead;
	await expect(page.locator('.pane-header')).toContainText('USBPLAY-13 STICK', {
		timeout: 15_000
	});
	await expect(page.locator('.pane-header')).toContainText('All tracks');
	await expect(page.locator(ROW)).toHaveCount(3, { timeout: 15_000 });
}

async function ensurePlaysVisible(page: Page): Promise<void> {
	const table = page.getByTestId('track-table');
	const playsHeader = table.locator('thead th.h-plays');
	if (await playsHeader.isVisible()) return;
	await table.locator('thead th:visible').first().click({ button: 'right' });
	const chooser = page.getByTestId('column-chooser-plays');
	await expect(chooser).toBeVisible();
	await chooser.click();
	await expect(playsHeader).toBeVisible();
}

test.describe('USBPLAY-13 broken rows reach the browser table', () => {
	test.describe.configure({ timeout: 60_000 });
	let previousDblclickConfirm: boolean | null | undefined;

	test.beforeEach(async ({ page, request }) => {
		await spendBootLanding(page);
		const prefsResponse = await request.get('/api/v1/ui-prefs');
		expect(prefsResponse.ok(), `GET /api/v1/ui-prefs: HTTP ${prefsResponse.status()}`).toBe(true);
		const prefs: unknown = await prefsResponse.json();
		if (typeof prefs === 'object' && prefs !== null && !Array.isArray(prefs)) {
			const confirm = Reflect.get(prefs, 'confirm');
			const value =
				typeof confirm === 'object' && confirm !== null
					? Reflect.get(confirm, 'dblclick_load_play')
					: undefined;
			previousDblclickConfirm =
				value === true || value === false || value === null ? value : undefined;
		} else {
			previousDblclickConfirm = undefined;
		}
		await installVolumeListing(page);
	});

	test.afterEach(async ({ request }) => {
		const restore = previousDblclickConfirm === undefined ? null : previousDblclickConfirm;
		const response = await request.put('/api/v1/ui-prefs', {
			data: { confirm: { dblclick_load_play: restore } }
		});
		expect(response.ok(), `restore confirm.dblclick_load_play: HTTP ${response.status()}`).toBe(
			true
		);
		previousDblclickConfirm = undefined;
	});

	test('[if] a mounted stick row names audio that is absent [then] the row is visibly broken and present controls stay playable', async ({
		page
	}) => {
		await openStickAllTracks(page);
		const missing = rowFor(page, USB_BROKEN_MISSING_ID);
		const played = rowFor(page, USB_BROKEN_PLAYED_ID);
		const unplayed = rowFor(page, USB_BROKEN_UNPLAYED_ID);
		await expect(missing).toBeVisible();
		await expect(missing).toHaveClass(/broken/);
		await expect(missing).toHaveAttribute('title', MISSING_TITLE);
		await expect(played).not.toHaveClass(/broken/);
		await expect(unplayed).not.toHaveClass(/broken/);

		const colors = await missing.evaluate((row, normalId) => {
			const title = row.querySelector<HTMLElement>('.c-title');
			if (title === null) throw new Error('missing row has no title cell');
			const probe = document.createElement('span');
			probe.style.color = 'var(--rb-text-dim)';
			probe.style.position = 'fixed';
			title.append(probe);
			const dim = getComputedStyle(probe).color;
			probe.remove();
			const normalRow = row.parentElement?.querySelector<HTMLElement>(
				`[data-testid="track-row"][data-stable-id="${normalId}"] .c-title`
			);
			if (normalRow === null || normalRow === undefined)
				throw new Error('present row has no title cell');
			return {
				missing: getComputedStyle(title).color,
				dim,
				normal: getComputedStyle(normalRow).color
			};
		}, USB_BROKEN_PLAYED_ID);
		expect(colors.missing).toBe(colors.dim);
		expect(colors.normal).not.toBe(colors.dim);
	});

	test('[if] a user attempts to load that broken row [then] the real UI refuses without audio requests or deck changes', async ({
		page,
		request
	}) => {
		const clearConfirm = await request.put('/api/v1/ui-prefs', {
			data: { confirm: { dblclick_load_play: null } }
		});
		expect(clearConfirm.ok(), `enable load confirmation: HTTP ${clearConfirm.status()}`).toBe(true);
		await openStickAllTracks(page);
		const missing = rowFor(page, USB_BROKEN_MISSING_ID);
		const played = rowFor(page, USB_BROKEN_PLAYED_ID);

		await missing.click({ button: 'right' });
		for (const deck of [1, 2, 3, 4]) {
			const load = page.getByTestId(`context-menu-load-deck-${deck}`);
			await expect(load).toHaveAttribute('aria-disabled', 'true');
			await expect(load).toHaveAttribute('title', MISSING_REASON);
		}
		await page.keyboard.press('Escape');
		await played.click({ button: 'right' });
		await expect(page.getByTestId('context-menu-load-deck-1')).not.toHaveAttribute('aria-disabled');
		await page.keyboard.press('Escape');

		const before = await queryPerformance(page);
		const audioRequests: string[] = [];
		const onRequest = (requestEvent: { method(): string; url(): string }) => {
			const url = new URL(requestEvent.url());
			if (
				(requestEvent.method() === 'GET' || requestEvent.method() === 'HEAD') &&
				url.pathname === `/api/v1/usb/tracks/${USB_BROKEN_MISSING_ID}/audio`
			) {
				audioRequests.push(`${requestEvent.method()} ${url.pathname}`);
			}
		};
		page.on('request', onRequest);
		try {
			await missing.locator('.c-title').dblclick();
			const dialog = page.getByRole('dialog', { name: 'Load and play CH1?' });
			await expect(dialog).toBeVisible();
			await expect(dialog.getByRole('checkbox', { name: 'do this every time' })).not.toBeChecked();
			await dialog.getByRole('button', { name: 'Yes', exact: true }).click();
			const refusal = page
				.locator('.toast[role="status"]')
				.filter({ hasText: 'cannot load: audio file missing on disk (broken link)' });
			await expect(refusal).toBeVisible({ timeout: 15_000 });
			const details = refusal.getByTitle('Show details');
			if ((await details.count()) > 0) await details.click({ force: true });
			await expect(refusal).toContainText('cannot load: audio file missing on disk (broken link)');
			const after = await queryPerformance(page);
			expect(after.decks[1].stable_id).toBe(before.decks[1].stable_id);
			expect(after.decks[2].stable_id).toBe(before.decks[2].stable_id);
			expect(after.decks[3].stable_id).toBe(before.decks[3].stable_id);
			expect(after.decks[4].stable_id).toBe(before.decks[4].stable_id);
			expect(audioRequests).toEqual([]);
		} finally {
			page.off('request', onRequest);
		}
	});

	test('[if] a valid stick row carries an export play count [then] the table shows its provenance and keeps both controls playable', async ({
		page
	}) => {
		await openStickAllTracks(page);
		await ensurePlaysVisible(page);
		const played = rowFor(page, USB_BROKEN_PLAYED_ID);
		const unplayed = rowFor(page, USB_BROKEN_UNPLAYED_ID);
		await expect(played.locator('td.c-plays')).toBeVisible();
		await expect(unplayed.locator('td.c-plays')).toBeVisible();
		await expect(played.locator('td.c-plays')).toHaveText('7');
		await expect(played.locator('td.c-plays')).toHaveAttribute(
			'title',
			'play count: rekordbox plays plus Open DJ plays heard for 60 s or more'
		);
		await expect(unplayed.locator('td.c-plays')).toHaveText('');
		await expect(played).not.toHaveClass(/broken/);
		await expect(unplayed).not.toHaveClass(/broken/);
	});
});
