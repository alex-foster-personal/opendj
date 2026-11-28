/**
 * SETUP-21: a brand-new user's first run, end to end, on a packaged build.
 *
 * The user installs the app, opens it, and has music in a folder and no
 * rekordbox. Nothing is pre-seeded: the data dir is empty, HOME is a sandbox,
 * and the engine identifies as an installed build (support/onboarding-engine).
 *
 * Single-line acceptance checks:
 * - if the wizard does not open by itself within TIME_TO_WIZARD_BUDGET_MS -> broken.
 * - if the engine's own status does not ask for the wizard (should_show_wizard) -> broken.
 * - if a folder import of generated audio does not reach `succeeded` -> broken.
 * - if All Tracks does not list every imported track without a reload -> broken.
 * - if the Done screen does not report the imported count -> broken (#3422).
 * - if "Start playing" on the Done screen does not close the wizard -> broken
 *   (#3422: the same close path that used to bounce "Skip for now").
 * - if re-run "Start playing" reloads/navigates or interrupts an imported playing
 *   deck's identity/advancing presented position, or shows Resume deck -> broken (#11423).
 * - if a first-run screen shows a new user an endpoint path, an error code or
 *   an env-var name -> broken (#2590).
 */
import { expect, test, type Frame, type Locator, type Page } from '@playwright/test';

import type { PerformanceState } from '../../src/lib/rb/performance-ipc.svelte';

import {
	type OnboardingEngine,
	startOnboardingEngine,
	writeMusicFolder
} from './support/onboarding-engine';
import {
	TIME_TO_WIZARD_BUDGET_MS,
	allTracksRowCount,
	checkFolder,
	chooseFolderBranch,
	continueToDone,
	landAndTimeWizard,
	landWithOnlyThePackagedTrigger,
	minimiseWizard,
	readSetupStatus,
	setupDialog,
	startFolderImport,
	waitForTerminalJob
} from './support/onboarding-wizard';

const TRACKS = 4;

let engine: OnboardingEngine;

async function readDeck(page: Page): Promise<PerformanceState['decks'][1]> {
	return page.evaluate(() => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		return ipc.query().decks[1];
	});
}

test.beforeEach(async ({}, testInfo) => {
	engine = await startOnboardingEngine(testInfo.title.replace(/\W+/g, '-').slice(0, 40));
});

test.afterEach(async ({}, testInfo) => {
	if (testInfo.status !== testInfo.expectedStatus) {
		await testInfo.attach('engine.log', { body: engine.logTail(), contentType: 'text/plain' });
	}
	await engine.dispose();
});

test.describe('onboarding gauntlet: happy path', () => {
	for (const viewport of [
		{ width: 1470, height: 920 },
		{ width: 1024, height: 768 }
	]) {
		test(`source switching cannot dismiss setup at the old Continue target (#16297) ${viewport.width}x${viewport.height}`, async ({
			page
		}, testInfo) => {
			await page.setViewportSize(viewport);
			const forbiddenPosts: string[] = [];
			page.on('request', (request) => {
				if (
					request.method() === 'POST' &&
					/\/api\/v1\/setup\/(dismiss|import)(\/|$)/.test(new URL(request.url()).pathname)
				) {
					forbiddenPosts.push(request.url());
				}
			});
			await landAndTimeWizard(page, engine.origin);
			const dialog = setupDialog(page);
			await dialog.getByRole('button', { name: 'Get started' }).click();
			const rectangles: Record<string, { x: number; y: number; width: number; height: number }> =
				{};
			const box = async (name: string, locator: Locator) => {
				const rectangle = await locator.boundingBox();
				if (rectangle === null) throw new Error(`${name} has no rendered rectangle`);
				rectangles[name] = rectangle;
				return rectangle;
			};
			const skip = dialog.getByRole('button', { name: 'Continue without importing', exact: true });
			const assertSeparated = async (name: string, oldPrimary: (typeof rectangles)[string]) => {
				await expect(skip).toHaveCount(1);
				const skipBox = await box(`${name}-skip`, skip);
				const choices = await box(
					`${name}-choices`,
					dialog.getByRole('group', { name: 'Where is your music coming from?' })
				);
				expect(skipBox.y + skipBox.height).toBeLessThanOrEqual(choices.y);
				expect(
					skipBox.x + skipBox.width <= oldPrimary.x ||
						oldPrimary.x + oldPrimary.width <= skipBox.x ||
						skipBox.y + skipBox.height <= oldPrimary.y ||
						oldPrimary.y + oldPrimary.height <= skipBox.y
				).toBe(true);
			};
			try {
				const original = await box(
					'neutral-primary',
					dialog.getByRole('button', { name: 'Continue', exact: true })
				);
				await assertSeparated('neutral', original);
				const candidates = page.waitForResponse((response) =>
					response.url().includes('/api/v1/setup/detect/music-folders')
				);
				await dialog.getByLabel('A folder of audio files (no rekordbox needed)').check();
				await expect(dialog.getByRole('heading', { name: 'Point at a folder' })).toBeVisible();
				await assertSeparated('folder', original);
				await page.mouse.click(original.x + original.width / 2, original.y + original.height / 2);
				await expect(dialog).toBeVisible();
				await expect(
					dialog.getByLabel('A folder of audio files (no rekordbox needed)')
				).toBeChecked();
				expect((await candidates).ok()).toBe(true);
				await expect(
					dialog.getByText('Looking for your music folders...', { exact: true })
				).toHaveCount(0);
				await assertSeparated('folder-candidates-loaded', original);
				expect(await readSetupStatus(engine.origin)).toMatchObject({ dismissed: false, tracks: 0 });
				expect(forbiddenPosts).toEqual([]);

				const folderPrimary = await box(
					'folder-primary',
					dialog.getByRole('button', { name: 'Import this folder', exact: true })
				);
				await dialog.getByLabel('A rekordbox collection on this machine').check();
				await expect(
					dialog.getByRole('heading', { name: 'What is on this machine' })
				).toBeVisible();
				await assertSeparated('rekordbox', folderPrimary);
				const rekordboxPrimary = await box(
					'rekordbox-primary',
					dialog.getByRole('button', { name: 'Continue', exact: true })
				);
				await dialog.getByLabel('A folder of audio files (no rekordbox needed)').check();
				await assertSeparated('folder-again', rekordboxPrimary);
				expect(forbiddenPosts).toEqual([]);
				await page.screenshot({ path: testInfo.outputPath('safe-source-switch.png') });

				const music = `${engine.musicRoot}/Safe Folder`;
				writeMusicFolder(music, 2);
				expect(await checkFolder(page, music)).toMatchObject({ readable: true, audio_files: 2 });
				await expect(
					dialog.getByRole('button', { name: 'Import this folder', exact: true })
				).toBeEnabled();
				const jobId = await startFolderImport(page);
				const job = await waitForTerminalJob(engine.origin, jobId);
				expect(job.status, JSON.stringify(job)).toBe('succeeded');
				expect(await readSetupStatus(engine.origin)).toMatchObject({
					tracks: 2,
					last_import: { tracks_written: 2 }
				});
			} finally {
				await testInfo.attach('setup-control-rectangles.json', {
					body: JSON.stringify(rectangles, null, 2),
					contentType: 'application/json'
				});
			}
		});
	}

	test('explicit Continue without importing still dismisses the folder branch (#16297)', async ({
		page
	}) => {
		await landAndTimeWizard(page, engine.origin);
		await chooseFolderBranch(page);
		const dismissed = page.waitForResponse(
			(response) =>
				new URL(response.url()).pathname === '/api/v1/setup/dismiss' &&
				response.request().method() === 'POST'
		);
		await setupDialog(page)
			.getByRole('button', { name: 'Continue without importing', exact: true })
			.click();
		expect((await dismissed).ok()).toBe(true);
		await expect(setupDialog(page)).toHaveCount(0);
		expect(await readSetupStatus(engine.origin)).toMatchObject({ dismissed: true, tracks: 0 });
		// Two real preflight polls must not reopen the dismissed wizard.
		await page.waitForTimeout(7_000);
		await expect(setupDialog(page)).toHaveCount(0);
	});

	test('a new user lands, the wizard opens itself, and a folder import fills All Tracks', async ({
		page
	}, testInfo) => {
		const music = `${engine.musicRoot}/My Music`;
		writeMusicFolder(music, TRACKS);

		const before = await readSetupStatus(engine.origin);
		expect(before).toMatchObject({
			library_empty: true,
			dev_mode: false,
			should_show_wizard: true
		});

		const statusCalls: string[] = [];
		page.on('request', (request) => {
			if (request.url().includes('/api/v1/setup/status')) statusCalls.push(request.url());
		});
		// Only the packaged trigger may open the wizard here: preflight is held
		// until it is up, so the empty-library fallback cannot stand in for it.
		const landing = await landWithOnlyThePackagedTrigger(page, engine.origin);
		const timeToWizardMs = landing.timeToWizardMs;
		testInfo.annotations.push({ type: 'time-to-wizard-ms', description: String(timeToWizardMs) });
		expect(
			landing.preflightRequestsHeld,
			'control: the preflight hold never intercepted a request'
		).toBeGreaterThan(0);
		expect(
			landing.preflightResponsesBeforeWizard,
			'a preflight answer reached the page before the wizard'
		).toBe(0);
		expect(
			statusCalls.length,
			'the packaged first-run gate never asked GET /api/v1/setup/status'
		).toBeGreaterThan(0);
		expect(timeToWizardMs, `wizard took ${timeToWizardMs} ms`).toBeLessThan(
			TIME_TO_WIZARD_BUDGET_MS
		);

		await chooseFolderBranch(page);
		const scan = await checkFolder(page, music);
		expect(scan).toMatchObject({ readable: true, denied: false, audio_files: TRACKS });
		await expect(setupDialog(page).getByText(`${TRACKS} audio files found.`)).toBeVisible();

		const importStarted = Date.now();
		const jobId = await startFolderImport(page);
		const job = await waitForTerminalJob(engine.origin, jobId);
		testInfo.annotations.push({
			type: 'import-ms',
			description: String(Date.now() - importStarted)
		});
		expect(job.status, JSON.stringify(job)).toBe('succeeded');

		await continueToDone(page);
		// Minimise, not "Start playing": that button is its own case below,
		// and this one is about the library the import filled.
		await minimiseWizard(page);

		// No reload anywhere above: the rows must arrive in the running page.
		await allTracksRowCount(page, TRACKS);
		const after = await readSetupStatus(engine.origin);
		expect(after).toMatchObject({
			library_empty: false,
			tracks: TRACKS,
			should_show_wizard: false
		});
	});

	test('the Done screen reports how many tracks the import wrote (#3422)', async ({ page }) => {
		const music = `${engine.musicRoot}/My Music`;
		writeMusicFolder(music, TRACKS);
		await landAndTimeWizard(page, engine.origin);
		await chooseFolderBranch(page);
		await checkFolder(page, music);
		const jobId = await startFolderImport(page);
		expect((await waitForTerminalJob(engine.origin, jobId)).status).toBe('succeeded');

		const done = await continueToDone(page);
		const status = await readSetupStatus(engine.origin);
		expect(status.last_import?.tracks_written).toBe(TRACKS);
		await expect(done.getByRole('button', { name: 'Start playing' })).toBeVisible();
		await expect(done.getByText('No import was recorded for this data directory')).toHaveCount(0);
		await expect(done.getByText(`${TRACKS} tracks`, { exact: true })).toBeVisible();
	});

	test('"Start playing" on the Done screen closes the wizard without a reload-resume banner', async ({
		page
	}) => {
		const music = `${engine.musicRoot}/My Music`;
		writeMusicFolder(music, TRACKS);
		await landAndTimeWizard(page, engine.origin);
		await chooseFolderBranch(page);
		await checkFolder(page, music);
		const jobId = await startFolderImport(page);
		expect((await waitForTerminalJob(engine.origin, jobId)).status).toBe('succeeded');

		const done = await continueToDone(page);
		const startPlaying = done.getByRole('button', { name: 'Start playing' });
		await expect(startPlaying).toBeEnabled();
		await startPlaying.click();
		await expect(setupDialog(page)).toHaveCount(0, { timeout: 10_000 });
		// Closed means closed: still closed across two preflight polls (3 s each).
		await page.waitForTimeout(7_000);
		await expect(setupDialog(page)).toHaveCount(0);
		await expect(page.getByTestId('reload-resume-banner')).toHaveCount(0);
		await allTracksRowCount(page, TRACKS);
	});

	test('re-run setup Start playing preserves a playing deck without reload or Resume deck (#11423)', async ({
		page
	}) => {
		test.setTimeout(480_000);
		const music = `${engine.musicRoot}/My Music`;
		writeMusicFolder(music, TRACKS, 'Playing Deck Track', 30);
		const importToDone = async () => {
			await chooseFolderBranch(page);
			await checkFolder(page, music);
			const jobId = await startFolderImport(page);
			const job = await waitForTerminalJob(engine.origin, jobId);
			expect(job.status, JSON.stringify(job)).toBe('succeeded');
			return continueToDone(page);
		};

		await landAndTimeWizard(page, engine.origin);
		const firstDone = await importToDone();
		await firstDone.getByRole('button', { name: 'Start playing' }).click();
		await expect(setupDialog(page)).toHaveCount(0, { timeout: 10_000 });
		await allTracksRowCount(page, TRACKS);
		const stableId = await page.getByTestId('track-row').first().getAttribute('data-stable-id');
		if (!stableId) throw new Error('the imported track row has no stable id');

		await page.keyboard.press(process.platform === 'darwin' ? 'Meta+Comma' : 'Control+Comma');
		const settings = page.getByRole('dialog', { name: 'Settings', exact: true });
		await expect(settings).toBeVisible();
		await settings.getByRole('button', { name: 'Run setup', exact: true }).click();
		await expect(setupDialog(page)).toBeVisible();
		expect(new URL(page.url()).pathname).toBe('/performance');
		const done = await importToDone();
		const startPlaying = done.getByRole('button', { name: 'Start playing' });
		await expect(startPlaying).toBeEnabled();

		// Start after the second real import so its duration cannot consume the audio.
		await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
		await page.evaluate(async (id) => {
			const ipc = window.musicDjToolsPerformance;
			if (ipc === undefined) throw new Error('performance IPC is not installed');
			await ipc.dispatch({ type: 'load', deck: 1, stable_id: id });
			await ipc.dispatch({ type: 'play', deck: 1, playing: true });
		}, stableId);
		await expect
			.poll(() => readDeck(page))
			.toMatchObject({
				stable_id: stableId,
				playing: true,
				audible: true,
				transport_pending: false
			});
		const initialPosition = (await readDeck(page)).position_ms;
		await expect
			.poll(async () => (await readDeck(page)).position_ms)
			.toBeGreaterThan(initialPosition);
		// Loading a deck writes its deep link asynchronously via replaceState.
		// Spend that expected URL update before observing the Done click.
		await expect.poll(() => new URL(page.url()).searchParams.get('d1')).toBe(stableId);
		const beforePosition = (await readDeck(page)).position_ms;
		const timeOrigin = await page.evaluate(() => performance.timeOrigin);
		await expect(page.getByTestId('reload-resume-banner')).toHaveCount(0);

		// Watch only the final click, after landing, re-entry and deck startup settle.
		const navigations: string[] = [];
		const onNavigation = (frame: Frame): void => {
			if (frame === page.mainFrame()) navigations.push(frame.url());
		};
		const bannerWatch = await page.evaluateHandle(() => {
			const selector = '[data-testid="reload-resume-banner"]';
			let seen = document.querySelector(selector) !== null;
			const observer = new MutationObserver((records) => {
				for (const record of records) {
					for (const node of record.addedNodes) {
						if (
							node instanceof Element &&
							(node.matches(selector) || node.querySelector(selector))
						) {
							seen = true;
						}
					}
				}
			});
			observer.observe(document.body, { childList: true, subtree: true });
			return {
				get seen() {
					return seen;
				},
				disconnect: () => observer.disconnect()
			};
		});
		page.on('framenavigated', onNavigation);
		const expectContinuity = async (previousPosition: number): Promise<number> => {
			await expect(setupDialog(page)).toHaveCount(0);
			expect(await page.evaluate(() => performance.timeOrigin)).toBe(timeOrigin);
			expect(navigations, 'Start playing must not navigate the main frame').toEqual([]);
			expect(new URL(page.url()).pathname).toBe('/performance');
			const deck = await readDeck(page);
			expect(deck).toMatchObject({
				stable_id: stableId,
				playing: true,
				audible: true,
				transport_pending: false
			});
			expect(deck.position_ms).toBeGreaterThan(previousPosition);
			await expect(page.getByTestId('reload-resume-banner')).toHaveCount(0);
			expect(await bannerWatch.evaluate((watch) => watch.seen)).toBe(false);
			return deck.position_ms;
		};
		try {
			await startPlaying.click();
			await expect(setupDialog(page)).toHaveCount(0, { timeout: 10_000 });
			const afterPosition = await expectContinuity(beforePosition);
			// Two preflight polls must not reopen setup or raise a stale rescue banner.
			await page.waitForTimeout(7_000);
			await expectContinuity(afterPosition);
			await allTracksRowCount(page, TRACKS);
		} finally {
			page.off('framenavigated', onNavigation);
			// A reload destroys the handle; preserve the continuity assertion's failure.
			if (!page.isClosed() && (await page.evaluate(() => performance.timeOrigin)) === timeOrigin) {
				await bannerWatch.evaluate((watch) => watch.disconnect());
			}
			await bannerWatch.dispose();
		}
	});

	test('first-run screens show a new user no endpoints, error codes or env-var names (#2590)', async ({
		page
	}) => {
		await landAndTimeWizard(page, engine.origin);
		const dialog = setupDialog(page);
		const seen: string[] = [await dialog.innerText()];
		await dialog.getByRole('button', { name: 'Get started' }).click();
		await dialog.getByLabel('A rekordbox collection on this machine').check();
		await expect(dialog.getByRole('heading', { name: 'What is on this machine' })).toBeVisible();
		seen.push(await dialog.innerText());
		await dialog.getByLabel('A folder of audio files (no rekordbox needed)').check();
		await expect(dialog.getByRole('heading', { name: 'Point at a folder' })).toBeVisible();
		seen.push(await dialog.innerText());
		expect(
			seen.every((text) => text.trim().length > 0),
			'a first-run screen rendered no text'
		).toBe(true);

		const internals = [
			/\/api\/v1\//,
			/\brekordbox_not_found\b/,
			/\b[A-Z][A-Z0-9]*_[A-Z0-9_]{3,}\b/
		];
		const leaks = seen.flatMap((text) =>
			internals.filter((pattern) => pattern.test(text)).map(String)
		);
		expect(leaks, 'internals visible on a first-run screen').toEqual([]);
	});
});
