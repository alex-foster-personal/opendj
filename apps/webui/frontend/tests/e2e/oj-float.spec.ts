/**
 * requirement: OJ-15648
 *
 * OJ's three sizes (OJ-MON16): his icon, the floating chat popover and the side panel.
 *
 * Regression lines:
 * - if opening OJ shows the panel instead of the popover, or the popover covers a transport or the crossfader, then broken
 * - if dragging the popover by its header does not move it, or moves the decks, then broken
 * - if Esc in the popover does not minimise OJ to his icon then broken
 * - if the icon cannot be dragged, or a click on it does not reopen the popover where it was, then broken
 * - if expand does not swap the popover for the panel with the same conversation then broken
 * - if an agent's oj_place can put OJ outside the window then broken
 */
import { expect, test, type Page } from '@playwright/test';

const ICON = '[data-testid="oj-floating-icon"]';
const CHAT = '[data-testid="oj-chat"]';
const OBSTACLES = [
	'[data-testid^="play-deck-"]',
	'[data-testid^="cue-deck-"]',
	'[aria-label="crossfader"]',
	'.rb-master-level-meter'
];

type Rect = { x: number; y: number; w: number; h: number };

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

const oj = (page: Page) =>
	page.evaluate(() => window.musicDjToolsPerformance!.query().oj) as Promise<{
		view: string;
		icon: Rect | null;
		popover: Rect | null;
	}>;

const command = (page: Page, cmd: Record<string, unknown>) =>
	page.evaluate((c) => window.musicDjToolsPerformance!.dispatch(c as never), cmd);

async function obstacleRects(page: Page): Promise<Rect[]> {
	return page.evaluate((selectors) => {
		return [...document.querySelectorAll(selectors.join(', '))]
			.map((el) => el.getBoundingClientRect())
			.filter((b) => b.width > 0 && b.height > 0)
			.map((b) => ({ x: b.left, y: b.top, w: b.width, h: b.height }));
	}, OBSTACLES);
}

const overlaps = (a: Rect, b: Rect) =>
	a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

async function deckBoxes(page: Page) {
	return Promise.all(
		['[data-testid="play-deck-1"]', '[data-testid="play-deck-2"]'].map((sel) =>
			page.locator(sel).first().boundingBox()
		)
	);
}

test('OJ-15648: open, drag, minimise, drag the icon, reopen, expand', async ({ page }) => {
	test.setTimeout(120_000);
	await stubAssistant(page);
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.addInitScript(() => localStorage.removeItem('opendj.oj.places'));
	await page.goto('/performance?muted=1');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await expect(page.locator('[data-testid="oj-topbar-button"]')).toBeVisible({ timeout: 30_000 });
	const decks = await deckBoxes(page);

	// The top bar button opens the popover, clear of every transport and the crossfader.
	await page.locator('[data-testid="oj-topbar-button"]').click();
	await expect(page.locator(CHAT)).toHaveAttribute('data-oj-view', 'popover', { timeout: 30_000 });
	await expect.poll(async () => (await oj(page)).popover).not.toBeNull();
	const popover = (await oj(page)).popover!;
	for (const obstacle of await obstacleRects(page))
		expect(overlaps(popover, obstacle), `popover clear of ${JSON.stringify(obstacle)}`).toBe(false);
	expect(await deckBoxes(page), 'opening OJ must not move the decks').toEqual(decks);

	// Drag by the header.
	const header = page.locator(`${CHAT} .agent-sidebar > header`);
	const hb = (await header.boundingBox())!;
	// Grab beside OJ's name: the header's buttons never start a drag.
	const grab = { x: hb.x + 110, y: hb.y + hb.height / 2 };
	await page.mouse.move(grab.x, grab.y);
	await page.mouse.down();
	await page.mouse.move(grab.x + 160, grab.y + 60, { steps: 8 });
	await page.mouse.up();
	await expect.poll(async () => (await oj(page)).popover!.x).toBeGreaterThan(popover.x + 100);
	expect(await deckBoxes(page), 'dragging OJ must not move the decks').toEqual(decks);
	const moved = (await oj(page)).popover!;

	// Esc minimises to the icon.
	await page.locator(`${CHAT} textarea`).first().focus();
	await page.keyboard.press('Escape');
	await expect(page.locator(ICON)).toBeVisible();
	expect((await oj(page)).view).toBe('icon');

	// Drag the icon.
	const ib = (await page.locator(ICON).boundingBox())!;
	await page.mouse.move(ib.x + ib.width / 2, ib.y + ib.height / 2);
	await page.mouse.down();
	await page.mouse.move(ib.x - 200, ib.y + 300, { steps: 8 });
	await page.mouse.up();
	await expect.poll(async () => (await oj(page)).icon!.x).toBeLessThan(ib.x - 150);
	expect((await oj(page)).view, 'a drag is not a click').toBe('icon');

	// Click reopens the popover where it was left.
	await page.locator(ICON).click();
	await expect(page.locator(CHAT)).toHaveAttribute('data-oj-view', 'popover');
	expect((await oj(page)).popover).toEqual(moved);

	// Expand to the panel, then back.
	await page.locator('[data-testid="oj-expand"]').click();
	await expect(page.locator(CHAT)).toHaveAttribute('data-oj-view', 'panel');
	await page.locator('[data-testid="oj-popout"]').click();
	await expect(page.locator(CHAT)).toHaveAttribute('data-oj-view', 'popover');

	// An agent cannot put OJ outside the window.
	await command(page, { type: 'oj_view', view: 'icon' });
	await command(page, { type: 'oj_place', target: 'icon', x: 99_999, y: -500 });
	const icon = (await oj(page)).icon!;
	expect(icon.x + icon.w).toBeLessThanOrEqual(1280);
	expect(icon.y).toBeGreaterThanOrEqual(0);
	await command(page, { type: 'oj_view', view: 'closed' });
});
