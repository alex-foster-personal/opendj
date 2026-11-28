/**
 * Real-browser coverage for library context menus. The root Playwright config
 * starts a real fixture engine and Vite, so these assertions exercise the
 * production menu wiring without intercepted responses or fabricated state.
 *
 * Acceptance:
 * - [if] right-clicking a track, playlist, or folder shows no menu [then stop]
 * - [if] Shift+F10 cannot open the track menu [then stop]
 * - [if] Escape leaves the menu visible [then stop]
 */
import { expect, test } from '@playwright/test';

import { waitForPerformanceIpc } from './support/performance-ready';

const MENU = '[data-testid="context-menu"]';

// Vite compiles the performance graph on its first visit. Warm the real page
// before measuring interactions, as the production suite uses compiled assets.
test.beforeAll(async ({ browser }) => {
	test.setTimeout(120_000);
	const page = await browser.newPage();
	page.setDefaultTimeout(90_000);
	try {
		await page.goto('/performance');
		await waitForPerformanceIpc(page);
	} finally {
		await page.close();
	}
});

test('track, playlist, and folder context menus are pointer and keyboard reachable', async ({ page }) => {
	// pin 246b0f5 FIX ROUND 2 note (now reverted, FIX ROUND 3): round 2
	// pinned this spec's viewport to 1280x800 because round 1's MORE
	// deck-area floor growth (497px -> 524px) collapsed the already-tight
	// 720px library row until its rows and this route's own .bottom-bar/
	// deck-area stems overlapped in the hit-test order, blocking the clicks
	// below. Sol's round-3 review correctly called that a test-side dodge
	// of a real layout regression rather than a fix. Round 3 restored the
	// MORE floor to its original 497px by compacting ChannelStrip.svelte's
	// margins instead (see +page.svelte's perf-root comment), which is
	// exactly the floor this spec already passed against on `main` before
	// pin 246b0f5 ever touched it - so the viewport override is removed
	// and this now runs at the root suite's native (unset -> Chrome's
	// 1280x720 default) viewport again, the strongest available proof the
	// regression is actually fixed rather than hidden.
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	await page.getByText('All Tracks', { exact: true }).first().click();
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });

	const track = page.locator('[data-testid="track-row"]').first();
	await track.click();
	await track.click({ button: 'right' });
	await expect(page.locator(MENU)).toContainText('Load to deck 1');
	await expect(page.locator('.qd')).toHaveCount(0);
	await expect(page.getByRole('menuitem', { name: 'Show in playlists' })).toBeEnabled();
	await expect(page.getByRole('menuitem', { name: 'Show in playlists' })).not.toHaveAttribute(
		'title',
		'not implemented - see PARITY-TODO'
	);
	// Mark offline is unbuilt and HIDDEN for V1 (JIK, Thu 1 Oct 2026).
	await expect(page.getByRole('menuitem', { name: 'Mark offline' })).toHaveCount(0);
	await expect(page.getByRole('menuitem', { name: 'Show in Finder' })).toBeEnabled();
	await expect(page.getByRole('menuitem', { name: 'Show in Finder' })).toHaveAttribute(
		'title',
		'Show in Finder'
	);
	await expect(page.getByRole('menuitem', { name: 'Copy path' })).toBeEnabled();
	await expect(page.getByRole('menuitem', { name: 'Copy path' })).toHaveAttribute(
		'title',
		'Copy path'
	);
	await expect(page.getByRole('menuitem', { name: 'Re-analyze' })).toBeEnabled();
	await expect(page.getByRole('menuitem', { name: 'Re-analyze' })).toHaveAttribute(
		'title',
		'Re-analyze'
	);
	await expect(page.getByRole('menuitem', { name: 'Load to deck 1' })).toHaveAttribute(
		'title',
		'Load to deck 1'
	);
	await page.mouse.click(1, 1);
	await expect(page.locator(MENU)).toHaveCount(0);

	await track.click({ button: 'right' });
	await expect(page.locator(MENU)).toContainText('Load to deck 1');
	await page.keyboard.press('Escape');
	await expect(page.locator(MENU)).toHaveCount(0);

	await track.focus();
	await page.keyboard.press('Shift+F10');
	await expect(page.locator(MENU)).toContainText('Load to deck 1');
	await page.keyboard.press('Escape');

	// Inbox (`_incoming`) omits Duplicate in the tree menu; skip it for this check.
	const playlist = page
		.locator('[data-testid="playlist-row"]:not([data-playlist-id="_incoming"])')
		.first();
	await expect(playlist).toBeVisible();
	await playlist.click({ button: 'right' });
	await expect(page.locator(MENU)).toContainText('New playlist');
	await expect(page.getByRole('menuitem', { name: 'Duplicate', exact: true })).toBeEnabled();
	await page.keyboard.press('Escape');

	const folder = page.locator('[data-testid="playlist-folder"]');
	await folder.click({ button: 'right' });
	// The Playlists header now has the built New folder action (#15616).
	await expect(page.locator(MENU)).toContainText('New playlist');
	const newFolder = page.getByRole('menuitem', { name: 'New folder', exact: true });
	await expect(newFolder).toBeEnabled();
	await expect(newFolder).toHaveAttribute('title', 'New folder');
	const folderDuplicate = page.getByRole('menuitem', { name: 'Duplicate', exact: true });
	if (await folderDuplicate.count()) {
		await expect(folderDuplicate).toBeDisabled();
	}
});

// REQ: LIBM-95
test('Add to playlist opens the picker and Escape closes it', async ({ page }) => {
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	await page.getByText('All Tracks', { exact: true }).first().click();
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });

	const track = page.locator('[data-testid="track-row"]').first();
	await track.click({ button: 'right' });
	const addItem = page.getByRole('menuitem', { name: 'Add to playlist...' });
	await expect(addItem).toHaveAttribute('title', 'Choose a playlist for the selected tracks');
	await expect(addItem).toBeEnabled();
	await addItem.click();
	await expect(page.locator('[data-testid="add-to-playlist-picker"]')).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(page.locator('[data-testid="add-to-playlist-picker"]')).toHaveCount(0);
});

// REQ: DECKUX-18
test('a mounted context menu does not steal arrows after focus leaves it', async ({ page }) => {
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	await page.getByText('All Tracks', { exact: true }).first().click();
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });

	const track = page.locator('[data-testid="track-row"]').first();
	await track.click({ button: 'right' });
	await expect(page.locator(MENU)).toBeVisible();

	const masterVolume = page.locator('[role="slider"][aria-label="master volume"]');
	const before = Number(await masterVolume.getAttribute('aria-valuenow'));
	await masterVolume.focus();
	await masterVolume.press('ArrowDown');
	await expect
		.poll(async () => Number(await masterVolume.getAttribute('aria-valuenow')))
		.toBeLessThan(before);
});

test('multi-select context menu keeps the full selection count', async ({ page }) => {
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	await page.getByText('All Tracks', { exact: true }).first().click();
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });

	const rows = page.locator('[data-testid="track-row"]');
	await rows.nth(0).click();
	await rows.nth(1).click({ modifiers: ['Shift'] });
	await rows.nth(1).click({ button: 'right' });
	await expect(page.locator(MENU)).toContainText('Bulk edit (2)');
	await page.keyboard.press('Escape');
});
