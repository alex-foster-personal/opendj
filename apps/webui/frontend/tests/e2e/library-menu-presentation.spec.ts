/**
 * Issue #16298: product copy through the real release build and fixture engine.
 * [if] a library menu opens [then] its tooltips describe actions, [else stop].
 * [if] empty space is clicked [then] developer load/layout items stay hidden, [else stop].
 * [if] a pin is saved [then] its selector persists without appearing in copy, [else stop].
 */
import { expect, test } from '@playwright/test';
import { waitForPerformanceIpc } from './support/performance-ready';

test('release library menus keep friendly titles and ordinary track actions', async ({ page }) => {
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	await page.getByText('All Tracks', { exact: true }).first().click();
	const track = page.getByTestId('track-row').first();
	await expect(track).toBeVisible();
	await track.click();
	await track.click({ button: 'right' });
	const menu = page.getByTestId('context-menu');
	await expect(menu).toBeVisible();
	for (const title of await menu
		.locator('[role="menuitem"]:not([aria-disabled="true"])')
		.evaluateAll((items) => items.map((item) => item.getAttribute('title') ?? ''))) {
		expect(title).not.toMatch(/\/api\/v1\/|\b(?:IPC|opendj|python|POST|GET|PATCH|DELETE)\b|\{.*\}/);
	}
	for (const name of ['Load to deck 1', 'Track info', 'Add to Tag List']) {
		await expect(menu.getByRole('menuitem', { name, exact: true })).toBeEnabled();
	}
	const add = menu.getByRole('menuitem', { name: 'Add to playlist...', exact: true });
	await expect(add).toHaveAttribute('title', 'Choose a playlist for the selected tracks');
	await add.click();
	await expect(page.getByTestId('add-to-playlist-picker')).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(page.getByTestId('add-to-playlist-picker')).toHaveCount(0);
	await track.click();
	await page.keyboard.press('Shift+F10');
	await expect(menu).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(menu).toHaveCount(0);

	await page.locator('[data-playlist-id="e2e-fixture-empty"]').click();
	const empty = page.getByTestId('track-table-empty-message');
	await expect(empty).toBeVisible();
	await empty.click({ button: 'right' });
	const fallback = page.getByTestId('quick-draw-menu');
	await expect(fallback).toBeVisible();
	await expect(page.getByTestId('quick-draw-settings')).toBeVisible();
	await expect(fallback.locator('[data-testid^="quick-draw-load-selected-"]')).toHaveCount(0);
	await expect(fallback.locator('[data-testid^="quick-draw-view-"]')).toHaveCount(0);
	await expect(fallback).not.toContainText('IPC load');
	await page.keyboard.press('Escape');
	await expect(fallback).toHaveCount(0);
});

test('release feedback hides selectors while saving and reloading real anchors', async ({
	page
}) => {
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	await page.getByText('All Tracks', { exact: true }).first().click();
	const drop = page
		.locator('.fb-dock')
		.getByRole('button', { name: 'Drop a comment pin', exact: true });
	await expect(drop).toBeEnabled();
	const target = page.getByTestId('track-row').first().locator('td.c-title');
	await expect(target).toBeVisible();
	const box = await target.boundingBox();
	if (box === null) throw new Error('fixture track has no placement box');
	await drop.click();
	await expect(drop).toHaveAttribute('aria-pressed', 'true');
	await page.locator('.fb-place-overlay').click({ position: { x: box.x + 30, y: box.y + 10 } });
	const composer = page.locator('.fb-bubble');
	await expect(composer).toBeVisible();
	await expect(composer.locator('.fb-hint', { hasText: /^near / })).toHaveCount(0);
	await page.locator('.fb-bubble-text').fill('Release menu presentation regression');
	const saved = page.waitForResponse(
		(response) =>
			response.url().endsWith('/api/v1/feedback/comments') && response.request().method() === 'POST'
	);
	await composer.getByRole('button', { name: 'Save pin', exact: true }).click();
	const response = await saved;
	expect(response.status()).toBe(201);
	const pin = (await response.json()) as { id: string; anchor: string; text: string };
	try {
		expect(pin.anchor).toBeTruthy();
		await expect(page.locator(pin.anchor).first()).toBeVisible();
		await expect(composer).toHaveCount(0);
		// Use the product's pins-visible control; no injected feedback state.
		await drop.hover();
		await page.getByRole('checkbox', { name: 'Show feedback comment pins', exact: true }).check();
		await page.reload();
		await waitForPerformanceIpc(page);
		const marker = page.locator(`[data-pin-id="${pin.id}"]`);
		await expect(marker).toBeVisible();
		await expect(marker).toHaveAttribute('title', new RegExp(`^${pin.text}`));
		expect(await marker.getAttribute('title')).not.toContain(pin.anchor);
		expect(await marker.getAttribute('title')).not.toContain('near ');
		const persisted = await page.request.get('/api/v1/feedback/comments');
		expect(persisted.ok()).toBeTruthy();
		const body = (await persisted.json()) as { comments: { id: string; anchor: string }[] };
		expect(body.comments.find((item) => item.id === pin.id)?.anchor).toBe(pin.anchor);
	} finally {
		const fixed = await page.request.patch(`/api/v1/feedback/comments/${pin.id}`, {
			data: { status: 'fixed' }
		});
		expect(fixed.ok()).toBeTruthy();
		const archived = await page.request.post(`/api/v1/feedback/comments/${pin.id}/archive`);
		expect(archived.ok()).toBeTruthy();
	}
});
