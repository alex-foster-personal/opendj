import { expect, test, type Locator, type Page } from '@playwright/test';
import { openSettingsOverlay } from './support/performance-visible-layout';

/**
 * UX-FLOAT-15676 (owner, Mon 16 Nov 2026): "explainer should not move UI around,
 * explainers for items in modals should appear outside of those modals."
 * Rule one: showing an explainer changes no neighbour's box. Rule two: hover
 * help for a control inside a modal is drawn outside the modal's box.
 * -Claude
 */

type Box = { x: number; y: number; width: number; height: number };

async function _box(locator: Locator): Promise<Box> {
	const box = await locator.boundingBox();
	if (box === null) throw new Error('element has no layout box');
	return box;
}

function _overlap(a: Box, b: Box): boolean {
	return a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y;
}

async function _openPerformance(page: Page): Promise<void> {
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/performance?muted=1');
	await page.waitForSelector('.rb-mixer');
}

test('[if] the 2-deck explainer opens [then] its neighbours keep their exact boxes, [else stop]', async ({
	page
}) => {
	// The view icons are live buttons only in single-click mode; the default one-button
	// strip makes them inert, and hides them below 1448px (FICON-14921).
	await page.addInitScript(() => {
		localStorage.setItem('mdt.rb.feature-icon-single-click', '1');
	});
	await _openPerformance(page);
	const trigger = page.getByRole('button', { name: '2 deck view' });
	const neighbours = [
		page.getByRole('button', { name: '4 waveform view' }),
		page.locator('.rb-mixer')
	];
	const before = await Promise.all(neighbours.map(_box));
	await trigger.hover();
	await expect(page.locator('[data-explainer-pop]')).toBeVisible();
	const after = await Promise.all(neighbours.map(_box));
	expect(after, 'an explainer must not move or resize anything').toEqual(before);
});

test('[if] a control inside the settings overlay shows hover help [then] the help sits outside the panel, [else stop]', async ({
	page
}) => {
	await _openPerformance(page);
	await openSettingsOverlay(page);
	const panel = page.locator('.so-panel');
	const titled = panel.locator('[title]').first();
	await titled.hover();
	const tip = page.locator('#single-hover-tip');
	await expect(tip).toBeVisible();
	const panelBox = await _box(panel);
	const tipBox = await _box(tip);
	expect(
		_overlap(tipBox, panelBox),
		`tip ${JSON.stringify(tipBox)} over panel ${JSON.stringify(panelBox)}`
	).toBe(false);
});
