import { test, expect, type Locator, type Page } from '@playwright/test';

import { spendBootLanding } from './support/boot-landing';

// requirement: LIBWS-01
// requirement: LIBWS-02

type TrackIdentity = { stableId: string; title: string };

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === 'object' && value !== null;
}

async function openMobileLibrary(page: Page): Promise<Locator> {
	await spendBootLanding(page);
	await page.goto('/library');
	await expect.poll(() => new URL(page.url()).pathname, { timeout: 30_000 }).toBe('/library');
	await expect(page.getByTestId('library-workspace')).toBeVisible({ timeout: 30_000 });
	await expect(page.getByTestId('browser-panel')).toBeVisible({ timeout: 30_000 });
	const search = page.getByTestId('browser-panel').locator('.rb-search input').first();
	await expect(search).toBeVisible({ timeout: 30_000 });
	await search.fill('');
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });
	return search;
}

async function readTrackIdentity(page: Page, row: Locator): Promise<TrackIdentity> {
	const stableId = await row.getAttribute('data-stable-id');
	if (stableId === null || stableId === '') {
		throw new Error('fixture track row is missing data-stable-id');
	}
	const response = await page.request.get(`/api/v1/tracks/${encodeURIComponent(stableId)}`);
	expect(response.ok(), `track lookup failed: ${response.status()}`).toBeTruthy();
	const payload: unknown = await response.json();
	if (!isRecord(payload)) throw new Error('track lookup returned a non-object payload');
	const responseStableId = payload.stable_id;
	const title = payload.title;
	if (responseStableId !== stableId || typeof title !== 'string' || title === '') {
		throw new Error('track lookup did not return the rendered fixture track identity');
	}
	return { stableId, title };
}

async function chooseFixtureTracks(
	page: Page
): Promise<{ target: TrackIdentity; control: TrackIdentity }> {
	const rows = page.locator('[data-testid="track-row"]');
	await expect.poll(() => rows.count(), { timeout: 30_000 }).toBeGreaterThanOrEqual(2);
	const target = await readTrackIdentity(page, rows.nth(0));
	const control = await readTrackIdentity(page, rows.nth(1));
	if (target.title === control.title) {
		throw new Error('fixture tracks must have distinct titles for the search journey');
	}
	return { target, control };
}

async function searchAndOpenTrack(
	page: Page,
	search: Locator,
	target: TrackIdentity,
	control: TrackIdentity
): Promise<void> {
	await search.fill(target.title);
	await expect(search).toHaveValue(target.title);
	const rows = page.locator('[data-testid="track-row"]');
	await expect
		.poll(
			async () =>
				rows.evaluateAll((items) => items.map((item) => item.getAttribute('data-stable-id'))),
			{
				timeout: 30_000
			}
		)
		.toEqual([target.stableId]);
	await expect(rows.first().locator('td.c-title')).toBeVisible();
	await expect(rows).not.toContainText(control.title);

	await rows.first().locator('td.c-title').click();
	await expect(page.getByTestId('inspector-title')).toHaveText(target.title);
	const detailLink = page.getByRole('link', { name: 'Open full track page', exact: true });
	await expect(detailLink).toBeVisible();
	await detailLink.click();
	await expect
		.poll(() => new URL(page.url()).pathname, { timeout: 30_000 })
		.toBe(`/track/${encodeURIComponent(target.stableId)}`);
	await expect(page.locator('h2')).toHaveText(target.title);
}

test.describe('mobile WebKit library navigation', () => {
	test.beforeEach(async ({ page }) => {
		expect(test.info().project.name).toBe('mobile-webkit');
		expect(test.info().project.use.isMobile).toBe(true);
		expect(page.context().browser()?.browserType().name()).toBe('webkit');
		expect(page.viewportSize()).toEqual({ width: 390, height: 664 });
	});

	test('[if] a mobile WebKit user opens the library [then ⛔️] the real workspace and fixture row are visible', async ({
		page
	}) => {
		const search = await openMobileLibrary(page);
		const { target } = await chooseFixtureTracks(page);
		await expect(search).toHaveValue('');
		await expect(page.locator('[data-testid="track-row"]').first()).toHaveAttribute(
			'data-stable-id',
			target.stableId
		);
	});

	test('[if] a mobile WebKit user searches for a real fixture track [then ⛔️] its selected detail page opens', async ({
		page
	}) => {
		const search = await openMobileLibrary(page);
		const { target, control } = await chooseFixtureTracks(page);
		await searchAndOpenTrack(page, search, target, control);
	});

	test('[if] a mobile WebKit user returns from the selected result [then ⛔️] the library is usable again', async ({
		page
	}) => {
		const search = await openMobileLibrary(page);
		const { target, control } = await chooseFixtureTracks(page);
		await searchAndOpenTrack(page, search, target, control);

		await page.getByRole('link', { name: /back to library/i }).click();
		await expect.poll(() => new URL(page.url()).pathname, { timeout: 30_000 }).toBe('/');
		await expect(page.getByTestId('library-workspace')).toBeVisible({ timeout: 30_000 });
		const returnedSearch = page.getByTestId('browser-panel').locator('.rb-search input').first();
		await expect(returnedSearch).toBeVisible({ timeout: 30_000 });
		await returnedSearch.fill('');
		const returnedRow = page.locator(
			`[data-testid="track-row"][data-stable-id="${target.stableId}"]`
		);
		await expect(returnedRow).toBeVisible({ timeout: 30_000 });
		await returnedRow.locator('td.c-title').click();
		await expect(page.getByTestId('inspector-title')).toHaveText(target.title);
	});
});
