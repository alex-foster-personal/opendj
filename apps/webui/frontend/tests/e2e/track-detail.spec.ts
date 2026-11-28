import { test, expect, type Locator, type Page } from '@playwright/test';

import { spendBootLanding } from './support/boot-landing';

async function filledStarCount(page: Page, scope: Locator) {
	await page.mouse.move(0, 0);
	return scope.locator('.rb-stars [role="radio"][aria-checked="true"]').count();
}

/** Track detail rating row on `/track/<stable_id>`, not the Crate Desk list or inspector. */
function detailPageRating(page: Page): Locator {
	return page.getByRole('main').locator('p').filter({ hasText: 'Rating:' });
}

/** TRACKDRAWER-16488: the same record in the library's drawer. */
function drawerRating(page: Page): Locator {
	return page.getByTestId('track-detail-drawer').locator('p').filter({ hasText: 'Rating:' });
}

async function openDrawerForFirstRow(page: Page): Promise<void> {
	await page.locator('[data-testid="track-row"]').first().locator('td.c-title').click();
	await page.getByRole('link', { name: 'Open full track details' }).click();
	await expect(page.getByTestId('track-detail-drawer').locator('h2')).toBeVisible({
		timeout: 30_000
	});
	await expect(page).toHaveURL((url) => url.pathname === '/');
}

test.describe('CAT-05a track detail page', () => {
	// `page.goto('/')` below is a cold open and would race PERFMODE-11's one-shot
	// redirect into Gig; support/boot-landing.ts has the full account.
	test.beforeEach(async ({ page }) => {
		await spendBootLanding(page);
	});

	test('renders provenance + rating control', async ({ page }) => {
		await page.goto('/');
		// LIBWS-01 + TRACKDRAWER-16488: the Crate Desk inspector opens the full record in a drawer.
		await openDrawerForFirstRow(page);
		const detailRating = drawerRating(page);
		await expect(
			detailRating.locator('.rb-stars').getByRole('radio', { name: /^Set rating [1-5]$/ })
		).toHaveCount(5);
	});

	test('list and detail show the same filled star count (issue #2572 AC1)', async ({ page }) => {
		await page.goto('/');
		const row = page.locator('[data-testid="track-row"]').first();
		const listStars = row.locator('td.c-rating');
		const listCount = await filledStarCount(page, listStars);
		await openDrawerForFirstRow(page);
		const detailCount = await filledStarCount(page, drawerRating(page));
		expect(detailCount).toBe(listCount);
		expect(listCount).toBeGreaterThanOrEqual(0);
		expect(listCount).toBeLessThanOrEqual(5);
	});

	test('detail rating PATCH matches list after refresh (issue #2572 AC3)', async ({ page }) => {
		await page.goto('/');
		const row = page.locator('[data-testid="track-row"]').first();
		const listStars = row.locator('td.c-rating');
		const initial = await filledStarCount(page, listStars);
		const stableId = await row.getAttribute('data-stable-id');
		if (!stableId) throw new Error('first row is missing data-stable-id');
		const url = `/track/${encodeURIComponent(stableId)}`;
		await openDrawerForFirstRow(page);
		const detailRating = drawerRating(page);
		const target = initial === 0 ? 3 : initial === 5 ? 2 : initial + 1;
		await detailRating
			.locator('.rb-stars')
			.getByRole('radio', { name: `Set rating ${target}` })
			.click();
		await expect(page.getByText('Saved')).toBeVisible({ timeout: 30_000 });
		await expect
			.poll(async () => filledStarCount(page, detailRating), { timeout: 30_000 })
			.toBe(target);
		await page.goto('/');
		await expect(page.getByTestId('library-workspace')).toBeVisible({ timeout: 30_000 });
		const listRow = page.locator(`[data-testid="track-row"][data-stable-id="${stableId}"]`);
		await expect(listRow).toBeVisible({ timeout: 30_000 });
		const listStarsAfter = listRow.locator('td.c-rating');
		await expect
			.poll(async () => filledStarCount(page, listStarsAfter), { timeout: 30_000 })
			.toBe(target);
		await page.goto(url);
		await expect(page).toHaveURL(/\/track\//);
		await expect(page.locator('h2')).toBeVisible();
		await expect
			.poll(async () => filledStarCount(page, detailPageRating(page)), { timeout: 30_000 })
			.toBe(target);
	});
});
