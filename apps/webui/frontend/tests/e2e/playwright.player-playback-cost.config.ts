import { defineConfig, devices } from '@playwright/test';

// PLAYERMOD-16500: the playback cost capture runs against an engine that is
// already serving a production build (PERFORMANCE_E2E_API_BASE), never the
// owner's app.
const api = process.env.PERFORMANCE_E2E_API_BASE;
if (api === undefined || api === '') {
	throw new Error('PERFORMANCE_E2E_API_BASE is required: the engine this capture measures');
}

export default defineConfig({
	captureGitInfo: { commit: false, diff: false },
	testDir: '.',
	testMatch: 'player-playback-cost.spec.ts',
	fullyParallel: false,
	workers: 1,
	retries: 0,
	use: { baseURL: api, trace: 'off', screenshot: 'off' },
	projects: [
		{
			name: 'player-playback-cost-chromium',
			use: {
				...devices['Desktop Chrome'],
				channel: 'chrome',
				launchOptions: {
					ignoreDefaultArgs: ['--enable-automation'],
					args: ['--autoplay-policy=no-user-gesture-required', '--mute-audio']
				}
			}
		}
	]
});
