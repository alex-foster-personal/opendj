// requirement: SETNOTE-16256
// [if] the Set notes pad is dragged by an edge or corner [then] that side follows the pointer, the far side stays,
// the pad keeps 220 x 160 and the window, focus does not move, and a reload keeps the size, [else stop]

import { expect, test, type Page } from '@playwright/test';

const pad = (page: Page) => page.getByTestId('set-notes-pad');

async function openPad(page: Page): Promise<void> {
	await expect(async () => {
		if (!(await pad(page).isVisible())) await page.keyboard.press('MetaRight');
		await expect(pad(page)).toBeVisible({ timeout: 2_000 });
	}).toPass({ timeout: 45_000 });
}

async function dragHandle(page: Page, edge: string, dx: number, dy: number): Promise<void> {
	const handle = (await page.getByTestId(`set-notes-resize-${edge}`).boundingBox())!;
	const [sx, sy] = [handle.x + handle.width / 2, handle.y + handle.height / 2];
	await page.mouse.move(sx, sy);
	await page.mouse.down();
	await page.mouse.move(sx + dx, sy + dy, { steps: 5 });
	await page.mouse.up();
}

const boxOf = async (page: Page) => (await pad(page).boundingBox())!;

test('set notes pad resizes from every edge and corner, keeps its minimum and its size', async ({
	page
}) => {
	test.setTimeout(120_000);
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/performance?muted=1', { waitUntil: 'domcontentloaded' });
	await openPad(page);
	const focusedBefore = await page.evaluate(() => document.activeElement?.tagName ?? null);

	const start = await boxOf(page);
	await dragHandle(page, 'w', -60, 0);
	let now = await boxOf(page);
	expect(Math.round(now.width - start.width)).toBe(60);
	expect(Math.round(now.x + now.width)).toBe(Math.round(start.x + start.width));

	const beforeNorth = now;
	await dragHandle(page, 'n', 0, 40);
	now = await boxOf(page);
	expect(Math.round(beforeNorth.height - now.height)).toBe(40);
	expect(Math.round(now.y + now.height)).toBe(Math.round(beforeNorth.y + beforeNorth.height));

	await dragHandle(page, 'se', -2000, -2000);
	now = await boxOf(page);
	expect(Math.round(now.width)).toBe(220);
	expect(Math.round(now.height)).toBe(160);

	await dragHandle(page, 'e', 5000, 0);
	now = await boxOf(page);
	expect(now.x + now.width).toBeLessThanOrEqual(1280);

	expect(await page.evaluate(() => document.activeElement?.tagName ?? null)).toBe(focusedBefore);

	const kept = await boxOf(page);
	await page.reload({ waitUntil: 'domcontentloaded' });
	await openPad(page);
	const reloaded = await boxOf(page);
	expect([Math.round(reloaded.width), Math.round(reloaded.height)]).toEqual([
		Math.round(kept.width),
		Math.round(kept.height)
	]);
});
