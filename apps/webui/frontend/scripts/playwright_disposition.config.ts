import { basename, dirname, resolve } from 'node:path';
import { defineConfig } from '@playwright/test';

const target = process.env.REQHYG03_PLAYWRIGHT_FILE;
if (!target) {
	throw new Error('REQHYG03_PLAYWRIGHT_FILE must name the one spec file to validate');
}

const abs = resolve(target);

export default defineConfig({
	testDir: dirname(abs),
	testMatch: basename(abs),
	workers: 1,
	retries: 0,
	captureGitInfo: { commit: false, diff: false }
});
