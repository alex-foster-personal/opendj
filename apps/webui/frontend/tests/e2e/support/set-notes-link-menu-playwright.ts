import { expect, type Locator } from '@playwright/test';

import { linkSuggestionPollValue } from './set-notes-link-menu';

/** Wait up to `timeout` ms for the first Link to: suggestion; a miss names the menu fallback. */
export async function expectSetNotesLinkSuggestion(menu: Locator, timeout = 10_000): Promise<void> {
	const suggestion = menu.getByTestId('set-notes-link-suggestion');
	const fallback = menu.getByTestId('set-notes-link-suggestion-fallback');
	await expect
		.poll(
			async () => {
				const count = await suggestion.count();
				const suggestionText = count > 0 ? await suggestion.first().innerText() : null;
				const fallbackText =
					(await fallback.count()) > 0 ? await fallback.innerText() : await menu.innerText();
				return linkSuggestionPollValue(count, suggestionText, fallbackText);
			},
			{ timeout, message: 'set-notes-link-suggestion never showed Link to:' }
		)
		.toBe('ok');
}
