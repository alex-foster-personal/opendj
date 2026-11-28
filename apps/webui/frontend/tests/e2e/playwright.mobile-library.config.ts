/**
 * Mobile WebKit library navigation against the root suite's real fixture
 * backend. Run this sequentially with the desktop root smoke in one worktree:
 *
 *   pnpm exec playwright test --config tests/e2e/playwright.mobile-library.config.ts
 */
import { defineConfig, devices } from '@playwright/test';
import { fileURLToPath } from 'node:url';

import rootConfig from '../../playwright.config';

export default defineConfig({
	...rootConfig,
	// Off: inheriting this through rootConfig is not enough for the CI guard.
	captureGitInfo: { commit: false, diff: false },
	testDir: fileURLToPath(new URL('.', import.meta.url)),
	testMatch: 'mobile-library.spec.ts',
	// Clear the root suite's exclusion for this dedicated spec.
	testIgnore: [],
	grepInvert: [],
	workers: 1,
	fullyParallel: false,
	retries: 0,
	timeout: 90_000,
	expect: { timeout: 30_000 },
	outputDir: fileURLToPath(new URL('../../test-results/mobile-library', import.meta.url)),
	use: {
		...rootConfig.use,
		trace: 'retain-on-failure',
		screenshot: 'only-on-failure',
		video: 'off'
	},
	projects: [
		{
			name: 'mobile-webkit',
			use: { ...devices['iPhone 13'] }
		}
	]
});
