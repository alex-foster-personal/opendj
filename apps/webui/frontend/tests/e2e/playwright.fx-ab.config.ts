/**
 * FX blind A/B page config (FXCAL, issue #9776).
 *
 * No `webServer`, no port, no data dir: fx-ab-page.spec.ts builds the static
 * page with tools/fx-ab/build.mjs and opens it as a file:// URL.
 *
 * Requirements:
 *
 * - ✔︎ ✅ One worker, zero retries: the page is deterministic for a seed, so a
 *   retry could only hide a real difference.
 *
 * Acceptance tests:
 *
 * - [if] the config starts a dev server [then ⛔️] the run needs a free port.
 * - [if] a failing check is retried [then ⛔️] a flake reads as a pass.
 */
import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
	captureGitInfo: { commit: false, diff: false },
	testDir: '.',
	testMatch: 'fx-ab-page.spec.ts',
	fullyParallel: false,
	workers: 1,
	retries: 0,
	timeout: 120_000,
	reporter: [['list']],
	use: {
		trace: 'off',
		screenshot: 'off',
		video: 'off',
		headless: true,
		launchOptions: { args: ['--autoplay-policy=no-user-gesture-required'] }
	},
	projects: [{ name: 'fx-ab-chromium', use: { ...devices['Desktop Chrome'] } }]
});
