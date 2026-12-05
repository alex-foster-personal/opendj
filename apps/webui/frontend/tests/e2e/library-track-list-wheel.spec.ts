/**
 * LIBM-12633 (pins 535c07d9fe88, ce142ae7e22f): one wheel detent over a row's
 * `.title-text` moves the library track list by at most `deltaY * factor`,
 * where the factor is the `wheel_sensitivity.library_mouse` /
 * `library_trackpad` preference. At factor 1 the list scrolls natively.
 */
import { expect, test, type Page } from '@playwright/test';

const TRACK_ROW = '[data-testid="track-row"]';
const TREE = '[data-testid="playlist-tree"]';
const ROW = '[data-testid="playlist-row"]';
const WRAP = '.table-wrap';
const STORAGE_KEY = 'mdt.rb.library-list-wheel-sensitivity.v1';
const DETENT = 120;
const FACTOR = 0.25;

type WheelPrefs = Record<string, number>;

/** wheel_sensitivity as it was before the test; afterEach puts it back. */
let savedWheel: WheelPrefs | null = null;
/** Playlists the running test created; afterEach deletes them. */
let created: string[] = [];

async function readWheelPrefs(page: Page): Promise<WheelPrefs> {
	const r = await page.request.get('/api/v1/ui-prefs');
	expect(r.ok()).toBeTruthy();
	return (await r.json()).wheel_sensitivity as WheelPrefs;
}

/** PUT rebuilds wheel_sensitivity from defaults, so send the whole object. */
async function writeWheelPrefs(page: Page, wheel: WheelPrefs): Promise<void> {
	const r = await page.request.put('/api/v1/ui-prefs', { data: { wheel_sensitivity: wheel } });
	expect(r.ok()).toBeTruthy();
}

async function setLibraryFactor(page: Page, factor: number): Promise<void> {
	const current = await readWheelPrefs(page);
	savedWheel ??= current;
	await writeWheelPrefs(page, { ...current, library_mouse: factor, library_trackpad: factor });
	await page.addInitScript(([key, value]) => localStorage.setItem(key, value), [
		STORAGE_KEY,
		JSON.stringify({ mouse: factor, trackpad: factor })
	] as const);
}

async function deletePlaylists(page: Page, ids: readonly string[]): Promise<void> {
	for (const id of ids) {
		const detail = await page.request.get(`/api/v1/playlists/${id}`);
		if (!detail.ok()) continue;
		const etag = detail.headers().etag;
		if (!etag) continue;
		await page.request.delete(`/api/v1/playlists/${id}`, { headers: { 'If-Match': etag } });
	}
}

/** Open a playlist long enough to scroll: one track repeated 80 times. */
async function openLongPlaylist(page: Page): Promise<void> {
	await page.goto('/performance');
	await page.waitForSelector(TRACK_ROW, { timeout: 60_000 });
	await page.waitForSelector(TREE, { timeout: 60_000 });
	const filler = await page.locator(TRACK_ROW).first().getAttribute('data-stable-id');
	expect(filler).toBeTruthy();

	const name = `Wheel long ${Date.now()}`;
	const create = await page.request.post('/api/v1/playlists', { data: { name } });
	expect(create.ok()).toBeTruthy();
	const id = (await create.json()).playlist_id as string;
	created.push(id);
	const add = await page.request.post(`/api/v1/playlists/${id}/items:add`, {
		data: { stable_ids: Array.from({ length: 80 }, () => filler) }
	});
	expect(add.ok()).toBeTruthy();

	await expect(page.locator(ROW).filter({ hasText: name })).toBeVisible({ timeout: 15_000 });
	await page.locator(ROW).filter({ hasText: name }).click();
	await expect(page.locator(`${TRACK_ROW}[data-stable-id="${filler}"]`).first()).toBeVisible({
		timeout: 30_000
	});
	await expect
		.poll(() => page.locator(WRAP).evaluate((wrap) => wrap.scrollHeight - wrap.clientHeight))
		.toBeGreaterThan(DETENT * 2);
}

/** scrollTop moved by one wheel detent over the first row's title text. */
async function scrollByOneDetent(page: Page): Promise<number> {
	const wrap = page.locator(WRAP);
	await wrap.evaluate((node) => {
		node.scrollTop = 0;
	});
	await page.locator(`${WRAP} .title-text`).first().hover();
	await page.mouse.wheel(0, DETENT);
	// Native scrolling may animate; wait until two reads agree.
	let last = -1;
	await expect
		.poll(async () => {
			const now = await wrap.evaluate((node) => node.scrollTop);
			const settled = now > 0 && now === last;
			last = now;
			return settled;
		})
		.toBe(true);
	return last;
}

// The first /performance load of a cold vite server takes over 30s.
test.beforeEach(() => {
	test.setTimeout(90_000);
});

test.afterEach(async ({ page }) => {
	const ids = created;
	created = [];
	await deletePlaylists(page, ids);
	if (savedWheel !== null) {
		await writeWheelPrefs(page, savedWheel);
		savedWheel = null;
	}
});

test('one wheel detent over .title-text moves the list by at most the preference factor', async ({
	page
}) => {
	await setLibraryFactor(page, FACTOR);
	await openLongPlaylist(page);

	const moved = await scrollByOneDetent(page);
	expect(moved).toBeGreaterThan(0);
	expect(moved).toBeLessThanOrEqual(DETENT * FACTOR + 1);
});

test('factor 1 restores the native wheel distance', async ({ page }) => {
	await setLibraryFactor(page, 1);
	await openLongPlaylist(page);

	const moved = await scrollByOneDetent(page);
	expect(moved).toBeGreaterThan(DETENT * FACTOR + 1);
});
