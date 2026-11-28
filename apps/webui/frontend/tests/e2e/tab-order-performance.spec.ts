/**
 * A11Y-16129: /performance is five labelled landmark regions in a fixed Tab
 * order, behind a skip-to-library link.
 *
 * - [if] Top bar, Waveforms, Decks, Mixer or Library does not resolve as exactly one
 *   named region in MORE and in LESS [then] ⛔️
 * - [if] the first Tab from body is not the skip link, or the link shows while not
 *   focused [then] ⛔️
 * - [if] Enter on the skip link does not focus the selected library row, or the
 *   search box with no selection [then] ⛔️
 * - [if] Tab from the skip link does not first reach Top bar, then Waveforms, Decks,
 *   Mixer and Library [then] ⛔️
 *
 * deck_layout persists to the shared ui-prefs.json, so afterEach puts it back the way
 * keyboard-selector-tree.spec.ts does.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

import { waitForPerformanceIpc } from './support/performance-ready';

const REGIONS = ['Top bar', 'Waveforms', 'Decks', 'Mixer', 'Library'] as const;

async function diskPrefs(request: APIRequestContext): Promise<Record<string, unknown>> {
	const res = await request.get('/api/v1/ui-prefs');
	expect(res.ok(), await res.text()).toBeTruthy();
	return (await res.json()) as Record<string, unknown>;
}

let before: Record<string, unknown> | null = null;

test.beforeEach(async ({ request }) => {
	const disk = await diskPrefs(request);
	before = 'deck_layout' in disk ? { deck_layout: disk.deck_layout } : null;
});

test.afterEach(async ({ request }) => {
	const restore = before;
	before = null;
	if (restore !== null) {
		const res = await request.put('/api/v1/ui-prefs', { data: restore });
		expect(res.ok(), await res.text()).toBeTruthy();
	}
});

async function open(page: Page): Promise<void> {
	await page.setViewportSize({ width: 1440, height: 1000 });
	await page.goto('/performance');
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);
}

async function setLayout(page: Page, mode: 'MORE' | 'LESS'): Promise<void> {
	await page
		.locator('.deck-layout-toggle')
		.getByRole('button', { name: mode, exact: true })
		.click();
	if (mode === 'LESS') await expect(page.locator('.perf-root')).toHaveClass(/deck-layout-less/);
	else await expect(page.locator('.perf-root')).not.toHaveClass(/deck-layout-less/);
}

async function tabFromBody(page: Page): Promise<void> {
	await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
	await page.keyboard.press('Tab');
}

for (const mode of ['MORE', 'LESS'] as const) {
	test(`[if] ${mode} renders [then] each of the five regions resolves exactly once, [else stop].`, async ({
		page
	}) => {
		await open(page);
		await setLayout(page, mode);
		for (const name of REGIONS) {
			await expect(page.getByRole('region', { name, exact: true }), name).toHaveCount(1);
		}
	});
}

test('[if] Tab leaves body [then] the skip link is the first stop and shows only while focused, [else stop].', async ({
	page
}) => {
	await open(page);
	const skip = page.getByRole('link', { name: 'Skip to library' });
	const width = () => skip.evaluate((el) => el.getBoundingClientRect().width);
	expect(await width(), 'skip link is hidden before focus').toBeLessThanOrEqual(1);
	await tabFromBody(page);
	await expect(skip).toBeFocused();
	expect(await width(), 'skip link is visible while focused').toBeGreaterThan(20);
	await page.keyboard.press('Tab');
	await expect(skip).not.toBeFocused();
	expect(await width(), 'skip link hides again after focus leaves').toBeLessThanOrEqual(1);
});

test('[if] Enter is pressed on the skip link [then] focus moves to the selected row, or the search box with none, [else stop].', async ({
	page
}) => {
	await open(page);
	const skip = page.getByRole('link', { name: 'Skip to library' });
	await tabFromBody(page);
	await expect(skip).toBeFocused();
	await page.keyboard.press('Enter');
	await expect(page.locator('.rb-search input').first()).toBeFocused();

	// Leave the search box first, so its open state is not what the click lands on.
	await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
	const row = page.locator('[data-testid="track-row"]').nth(1);
	await row.locator('td.c-title').click();
	await expect(row).toHaveAttribute('aria-selected', 'true');
	// After a click, Tab starts from the clicked row, not body; the first-Tab test covers that.
	await skip.focus();
	await page.keyboard.press('Enter');
	await expect(row).toBeFocused();
});

test('[if] Tab walks on from the skip link [then] the regions are first reached Top bar, Waveforms, Decks, Mixer, Library, [else stop].', async ({
	page
}) => {
	test.setTimeout(240_000); // up to 600 Tab presses across the whole /performance tab order
	await open(page);
	await tabFromBody(page);
	await expect(page.getByRole('link', { name: 'Skip to library' })).toBeFocused();

	const reached: string[] = [];
	for (let i = 0; i < 600 && reached.length < REGIONS.length; i++) {
		await page.keyboard.press('Tab');
		const region = await page.evaluate(
			(names) => {
				const selector = names.map((n) => `[aria-label="${n}"]`).join(',');
				return document.activeElement?.closest(selector)?.getAttribute('aria-label') ?? null;
			},
			[...REGIONS]
		);
		if (region !== null && !reached.includes(region)) reached.push(region);
	}
	expect(reached).toEqual([...REGIONS]);
});
