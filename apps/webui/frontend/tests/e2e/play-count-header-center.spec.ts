/**
 * Issue #12594 / LIBUX-45: the Plays column header triangle stays centered on
 * `th.h-plays` at supported library widths.
 *
 * Acceptance:
 * - [if] the play-count column header renders [then] the plays icon center matches the th center within 1 px [else stop]
 * - [if] the library width changes [then] the same centering holds [else stop]
 * - [if] adjacent column headers render [then] BPM and Last headers stay visible while asserting Plays [else stop]
 */
import { expect, test, type Page } from '@playwright/test';

import { waitForPerformanceIpc } from './support/performance-ready';

const TABLE = '[data-testid="track-table"]';
const PLAYS_HEADER = `${TABLE} thead th.h-plays`;

async function waitForHeaderPaint(page: Page): Promise<void> {
	await page.locator('.col-resize').first().scrollIntoViewIfNeeded();
	await page.evaluate(
		() =>
			new Promise<void>((resolve) => {
				requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
			})
	);
}

async function playsIconCenterDelta(page: Page): Promise<number> {
	return page.locator(PLAYS_HEADER).evaluate((th) => {
		const icon = th.querySelector('.plays-icon');
		if (!icon) return Number.NaN;
		const thRect = th.getBoundingClientRect();
		const iconRect = icon.getBoundingClientRect();
		const thCenter = thRect.left + thRect.width / 2;
		const iconCenter = iconRect.left + iconRect.width / 2;
		return Math.abs(thCenter - iconCenter);
	});
}

async function assertPlaysIconCentered(page: Page): Promise<void> {
	const delta = await playsIconCenterDelta(page);
	expect(delta, 'plays icon should be centered on th.h-plays').toBeLessThanOrEqual(1);
}

test('play-count header icon stays centered on th.h-plays at default and narrower widths', async ({
	page
}) => {
	test.setTimeout(90_000);

	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/performance');
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);
	await waitForHeaderPaint(page);

	await expect(page.locator(`${TABLE} thead th.h-bpm`)).toBeVisible();
	await expect(page.locator(`${TABLE} thead th.h-last`)).toBeVisible();
	await assertPlaysIconCentered(page);

	await page.setViewportSize({ width: 1080, height: 800 });
	await waitForHeaderPaint(page);
	await assertPlaysIconCentered(page);
});
