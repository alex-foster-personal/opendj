/**
 * End-to-end UI evidence for the karaoke words route and track-page panel
 * (#2079): a wordless track 404s with an honest detail string, the seeded
 * words fixture renders LyricsPanel, and listing enrichment distinguishes
 * vocal rows from wordless ones for the vocals filter predicate.
 *
 * Library: support/lyrics_words_fixture.py reuses deckload_fixture for real
 * audio + folder ingest, then seeds one track with produce_words_artifact and
 * leaves the other without a lyric_verdict row. Its own disposable data dir,
 * never shared with other gate suites.
 *
 * Run with:
 *
 *     pnpm exec playwright test --config tests/e2e/playwright.lyrics-words.config.ts
 *
 * Requirements:
 *   - Fixed loopback ports, never one already claimed by another lane/suite.
 *   - No retries, so a flaky panel render is not hidden.
 */
import { defineConfig, devices } from '@playwright/test';
import { fileURLToPath } from 'node:url';

import { LYRICS_WORDS_API_PORT, LYRICS_WORDS_FRONTEND_PORT } from './vite.lyrics-words.config';
import { guardedWebServerCommand } from './support/guarded-web-server';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const REPOSITORY_ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));
const FRONTEND_ORIGIN = `http://127.0.0.1:${LYRICS_WORDS_FRONTEND_PORT}`;
const API_ORIGIN = `http://127.0.0.1:${LYRICS_WORDS_API_PORT}`;

const FIXTURE_DATA_DIR = fileURLToPath(new URL('fixtures/lyrics-words-data', import.meta.url));
const FIXTURE_MANIFEST = fileURLToPath(new URL('fixtures/lyrics-words-manifest.json', import.meta.url));
const FIXTURE_BUILDER = fileURLToPath(new URL('support/lyrics_words_fixture.py', import.meta.url));

const BACKEND_COMMAND = [
	`uv run --no-sync python ${FIXTURE_BUILDER}`,
	`--data-dir ${FIXTURE_DATA_DIR}`,
	`--manifest ${FIXTURE_MANIFEST}`,
	'&&',
	'uv run --no-sync python -m apps.webui.server',
	`--host 127.0.0.1`,
	`--port ${LYRICS_WORDS_API_PORT}`,
	'--prod'
].join(' ');

export default defineConfig({
	// Off: on a pull_request CI run the default git fetch stalls webServer start (#4419).
	captureGitInfo: { commit: false, diff: false },
	testDir: '.',
	testMatch: 'lyrics-words.spec.ts',
	fullyParallel: false,
	workers: 1,
	retries: 0,
	timeout: 60_000,
	globalTimeout: 300_000,
	expect: { timeout: 15_000 },
	reporter: [['list']],
	webServer: [
		{
			command: guardedWebServerCommand('lyrics-words-engine', BACKEND_COMMAND),
			cwd: REPOSITORY_ROOT,
			url: `${API_ORIGIN}/api/v1/health`,
			reuseExistingServer: false,
			timeout: 120_000,
			env: {
				...process.env,
				MDT_DATA_DIR: FIXTURE_DATA_DIR,
				MDT_LIBRARY_MODE: 'local',
				MUSIC_DJ_CLOUDSYNC_MODE: 'local'
			}
		},
		{
			command: guardedWebServerCommand('lyrics-words-vite', 'pnpm exec vite --config tests/e2e/vite.lyrics-words.config.ts'),
			cwd: FRONTEND_ROOT,
			url: `${FRONTEND_ORIGIN}/`,
			reuseExistingServer: false,
			timeout: 60_000
		}
	],
	use: {
		baseURL: FRONTEND_ORIGIN,
		viewport: { width: 1600, height: 1000 },
		trace: 'retain-on-failure',
		screenshot: 'only-on-failure'
	},
	projects: [
		{
			name: 'lyrics-words-chromium',
			use: { ...devices['Desktop Chrome'], viewport: { width: 1600, height: 1000 } }
		}
	]
});

export { LYRICS_WORDS_API_PORT, LYRICS_WORDS_FRONTEND_PORT };
