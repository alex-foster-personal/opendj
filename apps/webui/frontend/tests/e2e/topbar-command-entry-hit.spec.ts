/**
 * requirement: WEBUI-16300
 *
 * The top bar text command entry owns its own box: at 1470x920 the entry
 * used to shrink to 0px wide while its 130px input overflowed under the
 * waveform quick-settings glyph and its neighbours, so clicks on the input
 * opened those instead (issue 16294).
 *
 * Regression lines:
 * - if the command entry box is narrower than its input then broken
 * - if a point inside the input hit-tests to another element then broken
 */
import { expect, test } from '@playwright/test';

test.use({ viewport: { width: 1470, height: 920 } });

test('top bar text command entry is not covered by its neighbours', async ({ page }) => {
	await page.goto('/');
	const input = page.getByLabel('text command entry');
	await expect(input).toBeVisible({ timeout: 30_000 });
	const result = await input.evaluate((el) => {
		const inputBox = el.getBoundingClientRect();
		const entryBox = el.closest('.cmd-entry')!.getBoundingClientRect();
		const hits = [0.2, 0.5, 0.8].map(
			(f) =>
				document.elementFromPoint(
					inputBox.x + inputBox.width * f,
					inputBox.y + inputBox.height / 2
				) === el
		);
		return { inputWidth: inputBox.width, entryWidth: entryBox.width, hits };
	});
	expect(result.entryWidth, 'entry box holds its input').toBeGreaterThanOrEqual(result.inputWidth);
	expect(result.hits, 'every point of the input reaches the input').toEqual([true, true, true]);
});
