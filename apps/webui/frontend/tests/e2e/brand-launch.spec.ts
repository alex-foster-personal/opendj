// requirement: OPS-10
// requirement: OPS-33
// requirement: PERF-UI-03
import { expect, test, type Page } from '@playwright/test';

import { waitForPerformanceIpc } from './support/performance-ready';

/**
 * The launch screen (OPS-10 / OPS-33 amended Mon 16 Nov 2026). It plays in
 * the packaged app on every launch; a plain browser tab opts in with
 * `?launch=1`. These specs assert ordering and DOM state, never wall-clock
 * durations: frame rate and lift latency are measured on the recording rig.
 */

const LAUNCH = '[data-testid="launch-screen"]';

/** Record, on the page's own clock, when the overlay first enters the DOM. */
async function recordOverlayMount(page: Page): Promise<void> {
	await page.addInitScript(() => {
		const w = window as unknown as { __launchMountedAt?: number };
		const observer = new MutationObserver(() => {
			if (
				w.__launchMountedAt === undefined &&
				document.querySelector('[data-testid="launch-screen"]')
			) {
				w.__launchMountedAt = performance.now();
				observer.disconnect();
			}
		});
		observer.observe(document, { childList: true, subtree: true });
	});
}

test('if the first library request waits for the launch animation, then broken (PERF-UI-03)', async ({
	page
}) => {
	// The default log stops at 250 entries, and the dev server's modules alone fill it,
	// so the library request was never listed. Make room for the whole boot.
	await page.addInitScript(() => performance.setResourceTimingBufferSize(10_000));
	await recordOverlayMount(page);
	await page.goto('/performance?launch=1', { waitUntil: 'domcontentloaded' });
	await expect(page.locator(LAUNCH)).toHaveCount(1, { timeout: 30_000 });
	// The browser lists a request only once it has finished, so wait for the entry.
	// Its startTime is still when the request began, which is what is compared.
	await page.waitForFunction(() =>
		performance.getEntriesByType('resource').some((entry) => /\/api\/v1\/tracks\?/.test(entry.name))
	);
	const order = await page.evaluate(() => {
		const mountedAt =
			(window as unknown as { __launchMountedAt?: number }).__launchMountedAt ?? null;
		const tracks = performance
			.getEntriesByType('resource')
			.filter((entry) => /\/api\/v1\/tracks\?/.test(entry.name))
			.map((entry) => entry.startTime);
		return { mountedAt, firstTracks: tracks.length > 0 ? Math.min(...tracks) : null };
	});
	expect(order.mountedAt, 'overlay mount observed').not.toBeNull();
	expect(order.firstTracks, 'a first tracks page was requested').not.toBeNull();
	expect(order.firstTracks!, 'tracks request starts before the overlay exists').toBeLessThanOrEqual(
		order.mountedAt!
	);
});

test('if the launch screen leaves a node behind or never lifts once rows are in, then broken', async ({
	page
}) => {
	await page.goto('/performance?launch=1', { waitUntil: 'domcontentloaded' });
	const overlay = page.locator(LAUNCH);
	await expect(overlay).toHaveCount(1, { timeout: 30_000 });
	await expect(overlay.getByTestId('launch-word-mark')).toHaveText('oDj');
	await expect(overlay.getByTestId('launch-word-name')).toHaveText('open Dj');
	await expect(overlay).toHaveCount(0, { timeout: 30_000 });
	await expect(page.locator('.brand-launch')).toHaveCount(0);
	const hit = await page.evaluate(() => {
		const el = document.elementFromPoint(window.innerWidth / 2, window.innerHeight / 2);
		return el?.closest('.brand-launch') !== null && el?.closest('.brand-launch') !== undefined;
	});
	expect(hit, 'nothing invisible catches clicks at the centre').toBe(false);
});

test('if a key does not skip once the engine answered, then broken', async ({ page }) => {
	await page.goto('/performance?launch=1&launch_variant=slow', { waitUntil: 'domcontentloaded' });
	const overlay = page.locator(LAUNCH);
	await expect(overlay.getByTestId('launch-skip-hint')).toHaveText('press any key to skip', {
		timeout: 30_000
	});
	await page.keyboard.press('Space');
	await expect(overlay).toHaveCount(0);
});

test('if reduced motion still spins or slides, or loses the progress, then broken', async ({
	page
}) => {
	await page.emulateMedia({ reducedMotion: 'reduce' });
	await page.goto('/performance?launch=1', { waitUntil: 'domcontentloaded' });
	const overlay = page.locator(LAUNCH);
	await expect(overlay).toHaveCount(1, { timeout: 30_000 });
	await expect(overlay).toHaveClass(/brand-launch--reduced/);
	const running = await page.evaluate(() =>
		[...document.querySelectorAll('.launch-spin, .brand-half-dark, .brand-half-light')].reduce(
			(n, el) => n + el.getAnimations().length,
			0
		)
	);
	expect(running).toBe(0);
	await expect(overlay.getByRole('progressbar', { name: 'Loading' })).toHaveCount(1);
});

test('if a plain browser tab shows the launch screen without ?launch=1, then broken', async ({
	page
}) => {
	await page.goto('/performance', { waitUntil: 'domcontentloaded' });
	await waitForPerformanceIpc(page);
	await expect(page.locator(LAUNCH)).toHaveCount(0);
});
