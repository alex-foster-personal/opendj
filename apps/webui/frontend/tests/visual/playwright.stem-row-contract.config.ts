import { defineConfig } from '@playwright/test';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const CONTRACT_DIR = fileURLToPath(
	new URL('../../../../../specs/ui-contracts/deck-stem-row/', import.meta.url)
);

const updateFlag = process.argv.find((argument) =>
	/^(?:-u(?:$|=|[A-Za-z])|--update-snapshots(?:$|=))/.test(argument)
);
if (updateFlag !== undefined) {
	throw new Error(
		`StemRow contract images are immutable; snapshot updates are forbidden (${updateFlag})`
	);
}

export default defineConfig({
	captureGitInfo: { commit: false, diff: false },
	testDir: fileURLToPath(new URL('./', import.meta.url)),
	testMatch: 'stem-row-contract.spec.ts',
	fullyParallel: false,
	workers: 1,
	retries: 0,
	timeout: 30_000,
	globalTimeout: 300_000,
	updateSnapshots: 'none',
	snapshotPathTemplate: join(CONTRACT_DIR, '{arg}{ext}'),
	outputDir: join(FRONTEND_ROOT, 'test-results', 'stem-row-contract'),
	use: {
		viewport: { width: 640, height: 480 },
		deviceScaleFactor: 2,
		screenshot: 'only-on-failure',
		trace: 'retain-on-failure',
		...(process.env.PW_CHROMIUM_PATH === undefined
			? {}
			: { launchOptions: { executablePath: process.env.PW_CHROMIUM_PATH } })
	},
	projects: [{ name: 'chromium', use: { browserName: 'chromium' } }]
});
