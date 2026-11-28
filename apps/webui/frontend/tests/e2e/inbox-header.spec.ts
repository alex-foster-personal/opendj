/** LIBM-D1, WEBUI-16204: explain derived Inbox membership and count all cards. */
import { expect, test } from '@playwright/test';

import { waitForPerformanceIpc } from './support/performance-ready';

test('playlist grid counts every displayed card, including Inbox', async ({ page }) => {
	await page.goto('/playlists');
	const count = page.getByTestId('playlist-grid-count');
	await expect(count).toBeVisible();
	const cards = page.getByTestId('playlist-card');
	await expect(cards.filter({ hasText: 'Inbox' })).toHaveCount(1);
	const total = await cards.count();
	await expect(count).toHaveText(`${total} ${total === 1 ? 'playlist' : 'playlists'}.`);
});

test('Inbox explanation remains readable in a narrow browser with multiple panes', async ({
	page
}) => {
	await page.setViewportSize({ width: 1470, height: 920 });
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	const inbox = page.getByTestId('playlist-row').filter({ hasText: 'Inbox' });
	await inbox.click();
	const explanation = page.getByTestId('inbox-explanation');
	await expect(explanation).toHaveText('Inbox - tracks not yet in a playlist');
	await expect(explanation).toBeVisible();
	await expect(
		page.getByRole('tablist', { name: 'browser panes' }).getByRole('tab', { selected: true })
	).toContainText(/\(\d+ Tracks\)/);
	await page.getByRole('button', { name: 'Blank List (+)', exact: true }).click();
	await inbox.click();
	await page.setViewportSize({ width: 1000, height: 920 });
	await expect(explanation).toBeVisible();
	expect(await explanation.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(
		true
	);
	await page.getByTestId('playlist-all-tracks').click();
	await expect(explanation).toHaveCount(0);
});
