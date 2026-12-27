import { expect, test } from '@playwright/test';

/**
 * Root specs share one engine and one ui-prefs.json, and the app applies a saved
 * master mute on load. A mute left by an earlier spec would silence every later
 * one, so a spec that measures sound starts from the shipped default. Call at
 * module scope.
 */
export function unmuteSavedMasterBeforeEach(): void {
	test.beforeEach(async ({ page }) => {
		const res = await page.request.put('/api/v1/ui-prefs', { data: { master_muted: false } });
		expect(res.ok(), `PUT /api/v1/ui-prefs master_muted=false: ${res.status()}`).toBe(true);
	});
}
