/**
 * requirement: LIBWS-16155
 *
 * Library mode: OJ's panel and the track details are open together, side by side.
 *
 * Regression lines:
 * - if opening OJ hides or covers the track details then broken
 * - if OJ, the details or the track list overlap at 1280x800, 1470x920 or 2560x1400 then broken
 * - if the track list is narrower than 560 px with both open then broken
 */
import { expect, test, type Page } from '@playwright/test';

import { spendBootLanding } from './support/boot-landing';

const DOCK = '.assistant-dock';
const DETAILS = '.library-root .inspector';
const LIST = '.library-root .rb-browser .list-panel';
const LIST_MIN_PX = 560;
const SIZES = [
	{ width: 1280, height: 800 },
	{ width: 1470, height: 920 },
	{ width: 2560, height: 1400 }
];

async function stubAssistant(page: Page): Promise<void> {
	await page.route('**/api/v1/flags', async (route) => {
		const response = await route.fetch();
		const body = await response.json();
		const flags = (body.flags ?? []).filter(
			(flag: { flag_id: string }) => flag.flag_id !== 'assistant.sidebar'
		);
		flags.push({ flag_id: 'assistant.sidebar', enabled: true, default: false, overridden: true });
		await route.fulfill({ response, json: { ...body, flags } });
	});
	await page.route('**/api/v1/assistant/status', (route) =>
		route.fulfill({ json: { configured: true, model: 'test/model', mode: 'byok', code: null } })
	);
}

async function gotoLibrary(page: Page): Promise<void> {
	// A hand-written prefs blob is refused as malformed, so take the landing a user gets.
	await spendBootLanding(page);
	await page.goto('/');
	await expect(page.locator('[data-testid="library-workspace"]')).toBeVisible({ timeout: 30_000 });
}

function overlaps(
	a: { x: number; y: number; width: number; height: number },
	b: { x: number; y: number; width: number; height: number }
): boolean {
	return a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
}

test('LIBWS-16155: OJ and the track details stay open together without overlap', async ({
	page
}) => {
	test.setTimeout(180_000);
	await stubAssistant(page);
	await page.setViewportSize(SIZES[1]);
	await gotoLibrary(page);
	await expect(page.locator(DETAILS)).toBeVisible();
	// OJ mounts after the boot window; before that nothing listens for its chord.
	await expect(page.locator('.assistant-tab, .oj-floating-icon').first()).toBeVisible({
		timeout: 30_000
	});
	await page.keyboard.press(process.platform === 'darwin' ? 'Meta+i' : 'Control+i');
	await expect(page.locator(DOCK)).toBeVisible({ timeout: 30_000 });
	// The chord opens OJ as a floating popover (OJ-MON16); this rule is about the side panel.
	await page.getByRole('button', { name: 'Expand OJ to the side panel' }).click();
	await expect(page.locator(DOCK)).toHaveAttribute('data-oj-view', 'panel');
	await expect(page.locator('[data-testid="library-workspace"]')).toHaveAttribute(
		'data-oj',
		'docked'
	);

	for (const size of SIZES) {
		await page.setViewportSize(size);
		await page.waitForTimeout(300);
		const dock = await page.locator(DOCK).boundingBox();
		const details = await page.locator(DETAILS).boundingBox();
		const list = await page.locator(LIST).boundingBox();
		expect(dock && details && list, `all three visible at ${size.width}`).toBeTruthy();
		if (!dock || !details || !list) return;
		expect(overlaps(dock, details), `OJ covers details at ${size.width}`).toBe(false);
		expect(overlaps(dock, list), `OJ covers the list at ${size.width}`).toBe(false);
		expect(overlaps(details, list), `details cover the list at ${size.width}`).toBe(false);
		expect(list.width, `list width at ${size.width}`).toBeGreaterThanOrEqual(LIST_MIN_PX);
	}
});
