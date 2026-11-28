/**
 * requirement: OJ-16264
 * Issue #16530 production-artifact acceptance, using the deckload engine's disposable library.
 * Synthesized historical records are explicitly setup, written through the real engine writer;
 * restore, mirror, navigation, playback and fresh instant-command requests are never intercepted.
 * No paid model is called. This validates the web engine in Chromium/WebKit, not an installed app.
 *
 * [if] restored claims lack Earlier or fresh turns remain inside it [then] fail, [else stop].
 * [if] Library loses OJ or a hidden element is named Open OJ [then] fail, [else stop].
 * [if] restoring OJ moves the playing deck, mixer or dock [then] fail, [else stop].
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const REPOSITORY_ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));
const DATA_DIR = fileURLToPath(new URL('./fixtures/deckload-data', import.meta.url));
const CHAT = '[data-testid="oj-chat"]';
const EARLIER = 'section[aria-label="Earlier"]';
const CLAIM = "You're in Library mode.";
const SYNTHETIC_RECORDS = [
	{ kind: 'user', text: 'Which mode am I in?' },
	{ kind: 'event', event: { type: 'text', delta: CLAIM } },
	{
		kind: 'event',
		event: {
			type: 'tool_call',
			gate: 'read',
			call: { id: 'historical-buttons', name: 'reply_buttons', arguments: {} }
		}
	},
	{
		kind: 'event',
		event: {
			type: 'tool_result',
			call_id: 'historical-buttons',
			ok: true,
			error: null,
			result: {
				buttons: [
					{ label: 'Open Gig', place: { place: 'mode', mode: 'performance' } },
					{ label: 'Open Library', place: { place: 'mode', mode: 'library' } }
				]
			}
		}
	},
	{ kind: 'event', event: { type: 'done', reason: 'stop' } }
];

async function clearConversation(request: APIRequestContext): Promise<void> {
	const response = await request.delete('/api/v1/assistant/conversation');
	expect(response.ok(), await response.text()).toBe(true);
}

function seedHistory(): void {
	// The engine's real persistence writer owns the encoding/timestamp. These are synthetic
	// setup records, not claimed model output; the canonical audio fixture stays unchanged.
	execFileSync(
		'uv',
		[
			'run',
			'--locked',
			'python',
			'-c',
			'from pathlib import Path; import json, sys; from apps.engine_core.assistant.conversation import append; ' +
				'data = Path(sys.argv[1]); assert (data / "fixture-revision.txt").is_file() and (data / "state" / "state.db").is_file(); ' +
				'[append(data, record) for record in json.loads(sys.argv[2])]',
			DATA_DIR,
			JSON.stringify(SYNTHETIC_RECORDS)
		],
		{ cwd: REPOSITORY_ROOT, stdio: 'pipe' }
	);
}

async function openOj(page: Page): Promise<void> {
	await expect(page.locator('[aria-label="Open OJ"]')).toHaveCount(1);
	await expect(page.locator('[aria-label="Open OJ"]')).toBeVisible();
	await page.getByRole('button', { name: 'Open OJ', exact: true }).click();
	await expect(page.locator(CHAT)).toBeVisible();
}

async function mirror(page: Page): Promise<Record<string, unknown>> {
	return page.evaluate(async () => {
		const response = await fetch('/api/v1/state/ui-mirror');
		// The real endpoint answers 409 with client_open:false between leased owners.
		// Return that actual document so eventual-state assertions retry the handoff.
		if (!response.ok && response.status !== 409)
			throw new Error(`mirror GET returned ${response.status}`);
		return response.json();
	});
}

async function assertConversationMirrored(page: Page): Promise<void> {
	await expect
		.poll(async () => {
			const state = await mirror(page);
			return (state.oj as { conversation?: unknown } | undefined)?.conversation;
		})
		.toMatchObject({
			busy: false,
			held: [],
			items: expect.arrayContaining([{ kind: 'text', text: CLAIM }]),
			buttons: expect.arrayContaining([
				expect.objectContaining({ id: 'historical-buttons:0', label: 'Open Gig', kind: 'jump' }),
				expect.objectContaining({ id: 'historical-buttons:1', label: 'Open Library', kind: 'jump' })
			])
		});
	await expect(page.locator(`${CHAT} [data-testid="oj-approve"]`)).toHaveCount(0);
	await expect(page.locator(`${CHAT} [data-button-id]`)).toHaveCount(2);
}

async function instantPause(page: Page): Promise<void> {
	const composer = page.locator(`${CHAT} textarea`).first();
	await composer.fill('pause deck 1');
	await composer.press('Enter');
	await expect(page.locator(`${CHAT} .user`).last()).toHaveText('pause deck 1');
	await expect
		.poll(async () => {
			const response = await page.request.get('/api/v1/assistant/conversation');
			expect(response.ok()).toBe(true);
			return (
				(await response.json()) as { records: { kind: string; text?: string }[] }
			).records.some((record) => record.kind === 'user' && record.text === 'pause deck 1');
		})
		.toBe(true);
}

test.beforeEach(async ({ request }) => clearConversation(request));

test('OJ-16264: real live turn becomes Earlier after reload, and New chat clears history', async ({
	page
}) => {
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/performance?muted=1');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await openOj(page);
	await expect(page.locator(EARLIER)).toHaveCount(0);
	await instantPause(page);
	await page.goto('/');
	await openOj(page);
	await expect(page.locator(EARLIER)).toContainText('pause deck 1');
	await page.getByRole('button', { name: 'New chat', exact: true }).click();
	await expect(page.locator(EARLIER)).toHaveCount(0);
	await expect(page.locator(`${CHAT} .user`)).toHaveCount(0);
});

test('OJ-16264: Library publishes restored claims and buttons across repeated in-app mode jumps', async ({
	page
}) => {
	seedHistory();
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/');
	await openOj(page);
	await expect(page.locator(EARLIER)).toContainText(CLAIM);
	await assertConversationMirrored(page);
	await test.info().attach('Earlier on Library', {
		body: await page.screenshot(),
		contentType: 'image/png'
	});
	await test.info().attach('Library OJ mirror', {
		body: JSON.stringify(await mirror(page), null, 2),
		contentType: 'application/json'
	});
	for (let trip = 0; trip < 2; trip += 1) {
		await page.locator('[data-button-id="historical-buttons:0"]').click();
		await page.waitForURL((url) => url.pathname === '/performance');
		await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
		await expect.poll(async () => (await mirror(page)).mirror_schema).toBe(2);
		await expect.poll(async () => (await mirror(page)).decks).toBeTruthy();
		await page.locator('[data-button-id="historical-buttons:1"]').click();
		await page.waitForURL((url) => url.pathname === '/');
		await assertConversationMirrored(page);
		await expect
			.poll(async () => {
				const state = await mirror(page);
				return { open: state.client_open, decks: state.decks, oj: Boolean(state.oj) };
			})
			.toEqual({ open: true, decks: undefined, oj: true });
		// Reload is also a direct Library visit, so no performance installer can supply OJ.
		await page.reload();
		await openOj(page);
		await assertConversationMirrored(page);
	}
});

test('OJ-16264: production opener is unique in closed and minimized narrow LESS chrome', async ({
	page
}) => {
	await page.goto('/performance?muted=1');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	for (const width of [1280, 760]) {
		await page.setViewportSize({ width, height: 800 });
		if (width === 760) {
			await page
				.locator('.deck-layout-toggle')
				.getByRole('button', { name: 'LESS', exact: true })
				.click();
		}
		await openOj(page);
		await page.locator(`${CHAT} textarea`).first().focus();
		await page.keyboard.press('Escape');
		await expect(page.locator('[data-testid="oj-floating-icon"]')).toBeVisible();
		await openOj(page);
		await page.evaluate(() =>
			window.musicDjToolsPerformance!.dispatch({ type: 'oj_view', view: 'closed' })
		);
	}
	await page.setViewportSize({ width: 1920, height: 1080 });
	await page
		.locator('.deck-layout-toggle')
		.getByRole('button', { name: 'MORE', exact: true })
		.click();
	const toggle = page.getByRole('button', { name: 'Toggle OJ chat', exact: true });
	await expect(toggle).toBeVisible();
	await toggle.click();
	await expect(page.locator(CHAT)).toBeVisible();
	await toggle.click();
	await expect(page.locator(CHAT)).toBeHidden();
});

test('OJ-16264: Earlier and fresh boundaries stay inside the dock while real playback advances', async ({
	page
}) => {
	seedHistory();
	await page.emulateMedia({ reducedMotion: 'reduce' });
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/performance?muted=1');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	const row = page.locator('[data-testid="track-row"][data-stable-id]').first();
	await expect(row).toBeVisible();
	const stableId = await row.getAttribute('data-stable-id');
	expect(stableId).toBeTruthy();
	await page.evaluate(async (stable_id) => {
		await window.musicDjToolsPerformance!.dispatch({
			type: 'load',
			deck: 1,
			stable_id: stable_id!
		});
		await window.musicDjToolsPerformance!.dispatch({ type: 'play', deck: 1, playing: true });
	}, stableId);
	const position = () =>
		page.evaluate(() => window.musicDjToolsPerformance!.query().decks[1].position_ms);
	await expect.poll(position, { timeout: 45_000 }).toBeGreaterThan(100);
	const before = await Promise.all(
		['[data-testid="play-deck-1"]', '[aria-label="Mixer"]'].map((selector) =>
			page.locator(selector).first().boundingBox()
		)
	);
	const playingBeforeRestore = await position();
	await openOj(page);
	await expect(page.locator(EARLIER)).toContainText(CLAIM);
	await expect.poll(position).toBeGreaterThan(playingBeforeRestore);
	expect(
		await Promise.all(
			['[data-testid="play-deck-1"]', '[aria-label="Mixer"]'].map((selector) =>
				page.locator(selector).first().boundingBox()
			)
		)
	).toEqual(before);
	const dock = await page.locator(CHAT).boundingBox();
	const priorPosition = await position();
	await instantPause(page);
	await expect(page.locator('[data-testid="oj-history-now"]')).toHaveText('Now');
	await expect(page.locator(EARLIER)).not.toContainText('pause deck 1');
	expect(await page.locator(CHAT).boundingBox()).toEqual(dock);
	// Instant pause remains held unless preapproved. Progress was real before requesting it.
	expect(priorPosition).toBeGreaterThan(100);
	await page.evaluate(() =>
		window.musicDjToolsPerformance!.dispatch({ type: 'play', deck: 1, playing: false })
	);
});
