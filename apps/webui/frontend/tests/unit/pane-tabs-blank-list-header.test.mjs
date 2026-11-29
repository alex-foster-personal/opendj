import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { after, before, test } from 'node:test';
import { chromium, webkit, expect } from '@playwright/test';
import { bundleBrowserPanelClient } from './mount-svelte-client.mjs';
import { mountBrowserPanel } from './browser-panel-client-harness.mjs';

const FRONTEND_ROOT = join(dirname(fileURLToPath(import.meta.url)), '../..');
const PANE_TABS = readFileSync(
	join(FRONTEND_ROOT, 'src/lib/components/rb/browser/PaneTabs.svelte'),
	'utf8'
);
const BROWSER_PANEL = readFileSync(
	join(FRONTEND_ROOT, 'src/lib/components/rb/BrowserPanel.svelte'),
	'utf8'
);

test('active ephemeral blank list tab omits the vertical stepper column', () => {
	assert.match(
		PANE_TABS,
		/\{#if tab\.ephemeral\}[\s\S]*save as[\s\S]*\{:else\}[\s\S]*class="stepper"/
	);
	assert.match(PANE_TABS, /\.tab\.active[\s\S]*max-height:\s*24px/);
});

// REQ: LIBUX-19, LIBUX-49
test('browser header keeps its edit actions behind the one pencil menu', () => {
	assert.match(
		BROWSER_PANEL,
		/<LibraryHeaderTools\s+hasSelection=\{pane\.selected_ids\.length > 0\}/
	);
	assert.doesNotMatch(BROWSER_PANEL, /edit-actions-(stack|fold)/);
	assert.match(BROWSER_PANEL, /class="header-controls-cluster"/);
});

// REQ: LIBUX-19
test('browser boots with one pane slot and Blank List (+) affordance', () => {
	assert.match(BROWSER_PANEL, /const panes: PaneStore\[\] = \$state\(\[createPaneStore\(\)\]\)/);
	assert.match(PANE_TABS, /Blank List \(\+\)/);
});

let browser;
let bundle;
before(async () => {
	const name = process.env.BROWSER_PANEL_TEST_BROWSER ?? 'chromium';
	assert.ok(['chromium', 'webkit'].includes(name), `Unknown browser: ${name}`);
	bundle = await bundleBrowserPanelClient();
	browser = await { chromium, webkit }[name].launch({ headless: true });
});
after(async () => {
	await browser?.close();
});

function paneTabs(page) {
	return page
		.getByRole('tablist', { name: 'browser panes' })
		.locator('[role="tab"]:not(.related-tab)');
}

// REQ: LIBWS-01, LIBUX-19
test('[if] Blank List is clicked [then] new active tabs render up to four without remount, [else stop].', { todo: 'issue #17139: an unmocked POST /api/v1/works/suggestion-flags fails the daemon hook on main' }, async (t) => {
	const page = await mountBrowserPanel(browser, bundle, t);
	await expect(paneTabs(page)).toHaveCount(1);
	await page.evaluate(() => {
		window.originalDocument = document;
		window.originalPanel = document.querySelector('.pane-header');
	});
	for (let count = 2; count <= 4; count += 1) {
		await page.getByRole('button', { name: 'Blank List (+)', exact: true }).click();
		await expect(paneTabs(page)).toHaveCount(count);
		await expect(paneTabs(page).nth(count - 1)).toHaveAttribute('aria-selected', 'true');
		await expect(paneTabs(page).nth(count - 1)).toContainText('blank list');
		await expect(
			page.getByText('blank list - choose a playlist in the tree', { exact: true })
		).toBeVisible();
		assert.equal(
			await page.evaluate(
				() =>
					window.originalDocument === document &&
					window.originalPanel === document.querySelector('.pane-header')
			),
			true
		);
	}
	await expect(page.getByRole('button', { name: 'Blank List (+)', exact: true })).toHaveCount(0);
	await expect(paneTabs(page)).toHaveCount(4);
});

// REQ: LIBWS-01, LIBUX-8677
test('[if] a tree playlist opens in a new tab [then] its rows render and the old pane survives, [else stop].', async (t) => {
	const page = await mountBrowserPanel(browser, bundle, t);
	await page.getByTestId('playlist-row').getByText('Amber set', { exact: true }).click();
	await expect(paneTabs(page).nth(0)).toContainText('Amber set');
	await expect(
		page.getByTestId('track-row').filter({ hasText: 'Amber set exclusive track' })
	).toBeVisible();
	await expect(
		page.getByTestId('track-row').filter({ hasText: 'Blue set exclusive track' })
	).toHaveCount(0);
	const blue = page.getByTestId('playlist-row').getByText('Blue set', { exact: true });
	await blue.click({ modifiers: ['Control'] });
	await expect(paneTabs(page)).toHaveCount(2);
	await expect(paneTabs(page).nth(1)).toHaveAttribute('aria-selected', 'true');
	await expect(paneTabs(page).nth(1)).toContainText('Blue set');
	await expect(
		page.getByTestId('track-row').filter({ hasText: 'Blue set exclusive track' })
	).toBeVisible();
	await paneTabs(page).nth(0).click();
	await expect(
		page.getByTestId('track-row').filter({ hasText: 'Amber set exclusive track' })
	).toBeVisible();
	await blue.click({ modifiers: ['Control'] });
	await expect(paneTabs(page)).toHaveCount(2);
	await expect(paneTabs(page).nth(1)).toHaveAttribute('aria-selected', 'true');
	await expect(
		page.getByTestId('track-row').filter({ hasText: 'Blue set exclusive track' })
	).toBeVisible();
});

for (const viewport of [
	{ width: 1280, height: 800 },
	{ width: 2000, height: 1000 }
]) {
	const skip =
		viewport.width === 1280 && process.env.BROWSER_PANEL_TEST_BROWSER === 'webkit'
			? 'UNAVAILABLE: standalone WebKit TrackTable emits ResizeObserver loop errors at 1280x800; the real-backend Chromium toolbar test covers this viewport.'
			: false;
	// REQ: LIBUX-49
	test(
		`[if] the pencil menu toggles at ${viewport.width}px [then] the header stays one line, [else stop].`,
		{ skip },
		async (t) => {
			const page = await mountBrowserPanel(browser, bundle, t);
			await page.setViewportSize(viewport);
			await page.getByTestId('playlist-row').getByText('Amber set', { exact: true }).click();
			await expect(paneTabs(page).nth(0)).toContainText('Amber set');
			await expect(page.getByTestId('add-track-parked')).toBeAttached();
			await expect(page.getByTestId('playlist-summary-line')).toContainText('1 tracks');
			await expect(page.getByTestId('set-target-readout')).toContainText('set target');
			const rows = await page.locator('.header-right').evaluate((header) => {
				const boxes = [...header.querySelectorAll('button, label, select')]
					.map((node) => node.getBoundingClientRect())
					.filter((rect) => rect.width > 0 && rect.height > 0);
				return {
					lowestTop: Math.max(...boxes.map((rect) => rect.top)),
					highestBottom: Math.min(...boxes.map((rect) => rect.bottom))
				};
			});
			assert.ok(rows.lowestTop < rows.highestBottom, 'library header controls share one line');
			const geometry = () =>
				page
					.locator('.pane-header, .header-controls-cluster > button, .header-right input')
					.evaluateAll((nodes) =>
						nodes.map((node) => {
							const { x, y, width, height } = node.getBoundingClientRect();
							return { x, y, width, height };
						})
					);
			const before = await geometry();
			const pencil = page.getByRole('button', { name: 'Edit tags', exact: true });
			await expect(page.getByRole('menu', { name: 'Edit tags' })).toBeHidden();
			await pencil.click();
			await expect(page.getByRole('menu', { name: 'Edit tags' })).toBeVisible();
			const opened = await geometry();
			await page.keyboard.press('Escape');
			await expect(pencil).toHaveAttribute('aria-expanded', 'false');
			await expect(page.getByRole('menu', { name: 'Edit tags' })).toBeHidden();
			for (const measured of [opened, await geometry()]) {
				assert.equal(measured.length, before.length);
				for (let index = 0; index < before.length; index += 1) {
					for (const key of ['x', 'y', 'width', 'height']) {
						assert.ok(
							Math.abs(measured[index][key] - before[index][key]) <= 0.5,
							`header control ${index} ${key} moved`
						);
					}
				}
			}
		}
	);
}
