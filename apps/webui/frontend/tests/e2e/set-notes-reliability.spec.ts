// requirement: SETNOTE-16701
// [if] a set-notes load, persistence, scope transition, or competing save fails [then] the real pad keeps a retryable or explicit recovery state, [else stop]

import { expect, test, type Page } from '@playwright/test';

const pad = (page: Page) => page.getByTestId('set-notes-pad');
const editor = (page: Page) => page.getByTestId('set-notes-editor').locator('.ProseMirror');

async function openPad(page: Page): Promise<void> {
	await expect(async () => {
		if (!(await pad(page).isVisible())) await page.keyboard.press('MetaRight');
		await expect(pad(page)).toBeVisible({ timeout: 2_000 });
	}).toPass({ timeout: 45_000 });
}

test('failed GET remains retryable in the real pad', async ({ page }) => {
	test.setTimeout(90_000);
	await page.goto('/performance?muted=1', { waitUntil: 'domcontentloaded' });
	await page.evaluate(() => localStorage.removeItem('opendj.set-notes.ui'));
	await page.reload({ waitUntil: 'domcontentloaded' });
	await page.route('**/api/v1/set-notes/scratch', (route) => route.abort('failed'));
	await openPad(page);
	await expect(page.getByTestId('set-notes-load-error')).toContainText('Could not load note');
	await page.unroute('**/api/v1/set-notes/scratch');
	await page.getByTestId('set-notes-load-error').getByRole('button', { name: 'Retry' }).click();
	await expect(editor(page)).toBeVisible();
});

test('storage errors are rendered and an unsaved scope transition restores the old scope', async ({
	page
}) => {
	test.setTimeout(90_000);
	await page.addInitScript(() => {
		const realSetItem = Storage.prototype.setItem;
		Storage.prototype.setItem = function (key: string, value: string): void {
			if (key === 'opendj.set-notes.ui') throw new Error('pad storage denied');
			realSetItem.call(this, key, value);
		};
	});
	await page.goto('/performance?muted=1', { waitUntil: 'domcontentloaded' });
	await page.evaluate(() => localStorage.removeItem('opendj.set-notes.ui'));
	await openPad(page);
	await expect(page.getByTestId('set-notes-persistence-error')).toContainText('storage denied');

	const scope = page.getByTestId('set-notes-scope');
	const otherScope = await scope.locator('option').nth(1).getAttribute('value');
	if (otherScope === null) test.skip(true, 'the real fixture has no playlist scope');
	await editor(page).click();
	await page.keyboard.type('unsaved transition draft');
	await page.route('**/api/v1/set-notes/**', (route) => route.abort('failed'));
	await scope.selectOption(otherScope!);
	await expect(scope).toHaveValue('scratch');
	await expect(editor(page)).toContainText('unsaved transition draft');
});
