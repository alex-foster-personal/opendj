/**
 * Effect render-check config (FXCAL-16097, #9774; FXCAL-16897, #9777).
 *
 * No `webServer`, no port, no data dir: fx-render.spec.ts and fx-cpu.spec.ts
 * bundle the render harness with esbuild and render through a real OfflineAudioContext.
 * CPU cases use a routed secure page and Blob worklet module; no external server is needed.
 *
 * Requirements:
 *
 * - ✔︎ ✅ One worker, zero retries: a render is deterministic, so a retry
 *   could only hide a real difference, or a CPU budget breach.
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
	testMatch: /fx-(render|cpu)\.spec\.ts$/,
	fullyParallel: false,
	workers: 1,
	retries: 0,
	timeout: 120_000,
	reporter: [['list']],
	use: { trace: 'off', screenshot: 'off', video: 'off', headless: true },
	projects: [{ name: 'fx-render-chromium', use: { ...devices['Desktop Chrome'] } }]
});
