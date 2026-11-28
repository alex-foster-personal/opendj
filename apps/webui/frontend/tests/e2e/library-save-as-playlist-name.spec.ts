// requirement: PLNAME-16491
// [if] Save as playlist is clicked on a blank list tab [then] an in-theme name dialog opens,
//   never a browser prompt (Electron has none) [⛔️ if a native dialog opens or nothing happens]
// [if] the dialog gets Esc [then] it closes and nothing is created [else stop]
// [if] a name is typed and Enter pressed [then] the playlist is created and the toast names it,
//   and an empty name keeps the dialog open with a hint [else stop]
import { expect, test } from '@playwright/test';

import { spendBootLanding } from './support/boot-landing';

test.describe('PLNAME Save as playlist asks for the name in the app', () => {
	test.beforeEach(async ({ page }) => {
		await spendBootLanding(page);
	});

	test('a blank list saves through the in-theme name dialog', async ({ page }) => {
		const nativeDialogs: string[] = [];
		page.on('dialog', async (dialog) => {
			nativeDialogs.push(`${dialog.type()}: ${dialog.message()}`);
			await dialog.dismiss();
		});
		await page.goto('/');
		await expect(page.getByTestId('library-workspace')).toBeVisible({ timeout: 30_000 });
		await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({
			timeout: 30_000
		});

		await page.getByRole('button', { name: 'Blank List (+)' }).click();
		const saveAs = page.getByRole('button', { name: 'save pane as playlist' }).last();
		await saveAs.click();
		const dialog = page.getByTestId('name-prompt-dialog');
		await expect(dialog).toBeVisible({ timeout: 10_000 });
		await expect(page.getByTestId('name-prompt-input')).toBeFocused();
		await page.keyboard.press('Escape');
		await expect(dialog).toHaveCount(0);

		await saveAs.click();
		await expect(dialog).toBeVisible();
		await page.getByTestId('name-prompt-save').click();
		await expect(dialog.getByRole('status')).toHaveText('Type a name for the playlist.');
		const name = `PLNAME e2e ${Date.now()}`;
		await page.getByTestId('name-prompt-input').fill(name);
		await page.keyboard.press('Enter');
		await expect(dialog).toHaveCount(0);
		await expect(page.getByText(`Saved as playlist "${name}"`)).toBeVisible({ timeout: 15_000 });
		expect(nativeDialogs, 'a native browser dialog opened').toEqual([]);
	});
});
