import { expect, test } from '@playwright/test';

import { waitForPerformanceIpc } from './support/performance-ready';

test('PVPIN-06: compatible follows broken and overflow filters reveal on hover', async ({
	page
}) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/performance');
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	const strip = page.getByRole('group', { name: 'Library filters' });
	const labels = strip.locator('label');
	await expect(labels.nth(0)).toContainText('Broken');
	await expect(labels.nth(1)).toContainText(/compatible/i);

	const before = await strip.evaluate((element) => {
		const rect = element.getBoundingClientRect();
		const bounds = [...element.querySelectorAll('label')].map((label) => {
			const box = label.getBoundingClientRect();
			return { left: box.left, right: box.right };
		});
		return {
			height: rect.height,
			width: rect.width,
			mask: getComputedStyle(element).maskImage,
			brokenCompatibleVisible: bounds
				.slice(0, 2)
				.every((box) => box.left >= rect.left && box.right <= rect.right)
		};
	});
	expect(before.brokenCompatibleVisible).toBe(true);
	expect(before.mask).toContain('linear-gradient');

	await strip.hover();
	await expect
		.poll(() =>
			strip.evaluate((element) => {
				const rect = element.getBoundingClientRect();
				const labels = [...element.querySelectorAll('label')];
				const last = labels.at(-1)!.getBoundingClientRect();
				return last.right <= rect.right && rect.width > 220;
			})
		)
		.toBe(true);
	const afterHeight = await strip.evaluate((element) => element.getBoundingClientRect().height);
	expect(afterHeight).toBe(before.height);
});
