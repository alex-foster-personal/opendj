/**
 * Real-browser coverage for library track-list keyboard navigation
 * (TrackTable + track-table-keyboard.ts). The root Playwright config starts a
 * real fixture engine and Vite, so these keys drive the production selection
 * model and the production double-click load path.
 *
 * Acceptance:
 * - [if] ArrowDown/ArrowUp do not move the selection and DOM focus [then stop]
 * - [if] Shift+ArrowUp does not extend a range like Shift+click [then stop]
 * - [if] Home/End do not jump to the first/last row [then stop]
 * - [if] arrows typed in the search box move the list [then stop]
 * - [if] Enter does not open the same load+play confirm as a double-click [then stop]
 * - [if] Shift+Enter does not pick the shift double-click deck target (CH3 on empty boards) [then stop]
 * - [if] Cmd/Ctrl+Enter does not reuse the last plain picker deck (replace semantics) [then stop]
 * - [if] the table is not a grid with aria-selected rows and one Tab stop [then stop]
 * - [if] PageDown or PageUp from a row below the first virtualized viewport lands on a row
 *   that was not mounted before the key press [then] selection, DOM focus and scroll
 *   position stay aligned on it (#12550) [then stop]
 */
import { expect, test, type Page } from '@playwright/test';

import { waitForPerformanceIpc } from './support/performance-ready';

test('library track list is keyboard navigable and announces its selection', async ({ page }) => {
	await page.goto('/performance');
	const rows = page.locator('[data-testid="track-row"]');
	await expect(rows.first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	const table = page.locator('[data-testid="track-table"]');
	await expect(table).toHaveAttribute('role', 'grid');
	await expect(table).toHaveAttribute('aria-multiselectable', 'true');
	const count = await rows.count();
	expect(count, 'fixture library needs at least two rows').toBeGreaterThanOrEqual(2);
	await expect(table).toHaveAttribute('aria-rowcount', String(count + 1));

	const first = rows.nth(0);
	const second = rows.nth(1);
	const last = rows.nth(count - 1);

	await first.click();
	await expect(first).toHaveAttribute('aria-selected', 'true');
	await expect(first).toHaveAttribute('aria-rowindex', '2');
	// Roving tabindex: exactly one row is the Tab stop.
	await expect(page.locator('[data-testid="track-row"][tabindex="0"]')).toHaveCount(1);
	await first.focus();

	await page.keyboard.press('ArrowDown');
	await expect(second).toHaveAttribute('aria-selected', 'true');
	await expect(first).toHaveAttribute('aria-selected', 'false');
	await expect(second).toBeFocused();
	await expect(second).toHaveAttribute('tabindex', '0');

	await page.keyboard.press('Shift+ArrowUp');
	await expect(first).toHaveAttribute('aria-selected', 'true');
	await expect(second).toHaveAttribute('aria-selected', 'true');
	await expect(first).toBeFocused();

	await page.keyboard.press('End');
	await expect(last).toHaveAttribute('aria-selected', 'true');
	await expect(first).toHaveAttribute('aria-selected', count === 1 ? 'true' : 'false');
	await expect(last).toBeFocused();

	await page.keyboard.press('Home');
	await expect(first).toHaveAttribute('aria-selected', 'true');
	await expect(last).toHaveAttribute('aria-selected', 'false');
	await expect(first).toBeFocused();

	// Typing in the search box never moves the list.
	const search = page.locator('.rb-search input').first();
	await search.focus();
	await page.keyboard.press('ArrowDown');
	await page.keyboard.press('End');
	await expect(first).toHaveAttribute('aria-selected', 'true');
	await expect(search).toBeFocused();

	// Enter takes the double-click load path: same confirm, Yes focused.
	await first.focus();
	await page.keyboard.press('Enter');
	const confirm = page.locator('.load-confirm[role="dialog"]');
	await expect(confirm).toBeVisible();
	await expect(confirm).toContainText(/Load\+play CH\d/);
	await expect(confirm.locator('.load-confirm-yes')).toBeFocused();
	await confirm.locator('.load-confirm-no').click();
	await expect(confirm).toHaveCount(0);
});

test('[if] Shift+Enter or Cmd/Ctrl+Enter on a focused row opens the load confirm for the same deck as the matching double-click gesture [then] the dialog names that deck and focuses Yes, [else stop].', async ({
	page
}) => {
	const deckFromConfirm = async (dialog: ReturnType<Page['locator']>): Promise<number> => {
		const text = await dialog.innerText();
		const match = /Load\+play CH(\d)/.exec(text);
		if (match === null) throw new Error(`load confirm missing deck label: ${text}`);
		return Number(match[1]);
	};

	await page.goto('/performance');
	const rows = page.locator('[data-testid="track-row"]');
	await expect(rows.first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	const first = rows.nth(0);
	const confirm = page.locator('.load-confirm[role="dialog"]');

	// Case B first: plain Enter caches lastDoubleClickDeck at CH1; replace reuses it.
	await first.locator('td.c-title').click();
	await first.focus();
	await page.keyboard.press('Enter');
	await expect(confirm).toBeVisible();
	const plainDeck = await deckFromConfirm(confirm);
	expect(plainDeck, 'empty fixture plain pick targets CH1').toBe(1);
	await expect(confirm.locator('.load-confirm-yes')).toBeFocused();
	await confirm.locator('.load-confirm-no').click();
	await expect(confirm).toHaveCount(0);

	await first.focus();
	await page.keyboard.press('ControlOrMeta+Enter');
	await expect(confirm).toBeVisible();
	const replaceDeck = await deckFromConfirm(confirm);
	expect(replaceDeck, 'replace reuses last plain picker deck').toBe(plainDeck);
	await expect(confirm.locator('.load-confirm-yes')).toBeFocused();
	await confirm.locator('.load-confirm-no').click();
	await expect(confirm).toHaveCount(0);

	await page.goto('/performance');
	await expect(rows.first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	// Case A: shift tier picks CH3 on empty boards.
	await first.locator('td.c-title').click();
	await first.focus();
	await page.keyboard.press('Shift+Enter');
	await expect(confirm).toBeVisible();
	const shiftDeck = await deckFromConfirm(confirm);
	expect(shiftDeck, 'empty fixture shift pick targets CH3').toBe(3);
	await expect(confirm.locator('.load-confirm-yes')).toBeFocused();
	await confirm.locator('.load-confirm-no').click();
	await expect(confirm).toHaveCount(0);
});

test("library chords load to a named deck and locate the recent deck's track", async ({ page }) => {
	await page.goto('/performance');
	const rows = page.locator('[data-testid="track-row"]');
	await expect(rows.first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	const firstId = await rows.nth(0).getAttribute('data-stable-id');
	const secondId = await rows.nth(1).getAttribute('data-stable-id');
	if (firstId === null || secondId === null) throw new Error('fixture rows lack data-stable-id');

	await rows.nth(0).click();
	await page.keyboard.press('Shift+ArrowRight');
	await expect
		.poll(() => page.evaluate(() => window.musicDjToolsPerformance!.query().decks[2].stable_id), {
			timeout: 30_000
		})
		.toBe(firstId);

	await page.evaluate(
		([id]) => window.musicDjToolsPerformance!.dispatch({ type: 'load', deck: 1, stable_id: id }),
		[secondId]
	);
	await expect
		.poll(() => page.evaluate(() => window.musicDjToolsPerformance!.query().decks[1].stable_id), {
			timeout: 30_000
		})
		.toBe(secondId);

	await rows.nth(0).click();
	await page.keyboard.press('ControlOrMeta+l');
	const targetRow = rows.nth(1);
	await expect(targetRow).toHaveAttribute('aria-selected', 'true');
	await expect(targetRow).toBeFocused();

	const search = page.locator('.rb-search input').first();
	await search.focus();
	await page.keyboard.press('ControlOrMeta+l');
	await expect(search).toBeFocused();
	await expect(targetRow).toHaveAttribute('aria-selected', 'true');
});

test('[if] a button inside a focused row receives ArrowDown [then] row navigation stops, [else stop].', async ({
	page
}) => {
	await page.goto('/performance');
	const rows = page.locator('[data-testid="track-row"]');
	await expect(rows.first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	const first = rows.nth(0);
	const second = rows.nth(1);
	const title = first.locator('td.c-title');
	await title.click();
	await expect(first).toHaveAttribute('aria-selected', 'true');
	// A rating star is an in-row control that is not a deck-target chord target.
	const starBtn = first.locator('.c-rating button.rb-star').first();
	await starBtn.focus();
	await expect(starBtn).toBeFocused();

	await page.keyboard.press('ArrowDown');
	await expect(first).toHaveAttribute('aria-selected', 'true');
	await expect(second).toHaveAttribute('aria-selected', 'false');
	await expect(second).not.toBeFocused();
});

test('[if] Cmd or Control plus an arrow is pressed on a row [then] row navigation stops, [else stop].', async ({
	page
}) => {
	await page.goto('/performance');
	const rows = page.locator('[data-testid="track-row"]');
	await expect(rows.first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	const first = rows.nth(0);
	const second = rows.nth(1);
	await first.locator('td.c-title').click();
	await first.focus();
	await expect(first).toHaveAttribute('aria-selected', 'true');

	await page.keyboard.press('ControlOrMeta+ArrowDown');
	await expect(first).toHaveAttribute('aria-selected', 'true');
	await expect(second).toHaveAttribute('aria-selected', 'false');
	await expect(first).toBeFocused();
});

test('[if] Alt plus an arrow is pressed on a row [then] row navigation stops, [else stop].', async ({
	page
}) => {
	await page.goto('/performance');
	const rows = page.locator('[data-testid="track-row"]');
	await expect(rows.first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	const first = rows.nth(0);
	const second = rows.nth(1);
	await first.locator('td.c-title').click();
	await first.focus();
	await expect(first).toHaveAttribute('aria-selected', 'true');

	await page.keyboard.press('Alt+ArrowDown');
	await expect(first).toHaveAttribute('aria-selected', 'true');
	await expect(second).toHaveAttribute('aria-selected', 'false');
	await expect(first).toBeFocused();
});

const PAGED_ROWS = 300;

/** The fixture library has two tracks; repeat them so the table virtualizes. */
async function inflateLibraryListing(page: Page): Promise<void> {
	const isListing = (url: URL): boolean =>
		url.pathname === '/api/v1/tracks' || url.pathname === '/api/v1/tracks/index';
	await page.route(isListing, async (route) => {
		const response = await route.fetch();
		const json = (await response.json()) as Record<string, unknown>;
		const seed = json.items;
		if (!Array.isArray(seed) || seed.length === 0) return route.fulfill({ response });
		const items = new URL(route.request().url()).searchParams.has('cursor')
			? []
			: Array.from({ length: PAGED_ROWS }, (_, i) => {
					const row = seed[i % seed.length] as Record<string, unknown>;
					return {
						...row,
						stable_id: `${String(row.stable_id)}-page${i}`,
						title: `Paging ${String(i).padStart(3, '0')}`
					};
				});
		const body: Record<string, unknown> = { ...json, items };
		if ('next_cursor' in json) body.next_cursor = null;
		if ('total' in json) body.total = PAGED_ROWS;
		if (typeof json.revision === 'string') body.revision = `${json.revision}-paging`;
		await route.fulfill({ response, json: body });
	});
	// Per-track reads for a repeated row go to the fixture track it repeats.
	await page.route(/-page\d+/, (route) =>
		route.continue({
			url: route
				.request()
				.url()
				.replace(/-page\d+/g, '')
		})
	);
}

type PagingState = {
	index: number | null;
	selected: boolean;
	selectedCount: number;
	inView: boolean;
};

/** Where the focused row sits: its index, its selection, and whether it is fully in view. */
const pagingState = (page: Page): Promise<PagingState> =>
	page.evaluate(() => {
		const wrap = document
			.querySelector<HTMLElement>('[data-testid="track-table"]')!
			.closest<HTMLElement>('.table-wrap')!;
		const active = document.activeElement;
		const row =
			active instanceof HTMLElement && active.matches('[data-testid="track-row"]') ? active : null;
		const box = wrap.getBoundingClientRect();
		const r = row?.getBoundingClientRect();
		return {
			index: row === null ? null : Number(row.dataset.rowIndex),
			selected: row?.getAttribute('aria-selected') === 'true',
			selectedCount: wrap.querySelectorAll('[data-testid="track-row"][aria-selected="true"]')
				.length,
			inView: r !== undefined && r.top >= box.top + 20 - 1 && r.bottom <= box.bottom + 1
		};
	});

const mounted = (page: Page, index: number): Promise<number> =>
	page.locator(`[data-testid="track-row"][data-row-index="${index}"]`).count();

test('[if] PageDown or PageUp lands on a virtualized row below the first viewport [then] selection, focus and scroll stay aligned, [else stop].', async ({
	page
}) => {
	test.setTimeout(90_000);
	// Tall enough that one page is more rows than the table's overscan mounts.
	await page.setViewportSize({ width: 1440, height: 2400 });
	await inflateLibraryListing(page);
	await page.goto('/performance');
	const rows = page.locator('[data-testid="track-row"]');
	await expect(rows.first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);
	const table = page.locator('[data-testid="track-table"]');
	await expect(table).toHaveAttribute('aria-rowcount', String(PAGED_ROWS + 1));
	expect(await mounted(page, PAGED_ROWS - 1), 'the last row starts virtualized').toBe(0);

	await rows.first().locator('td.c-title').click();
	await rows.first().focus();
	await page.keyboard.press('PageDown');
	await expect.poll(async () => (await pagingState(page)).index).toBeGreaterThan(0);
	const pageSize = (await pagingState(page)).index!;

	const press = async (key: 'PageDown' | 'PageUp', from: number): Promise<number> => {
		const to = key === 'PageDown' ? from + pageSize : from - pageSize;
		expect(await mounted(page, to), `row ${to} is virtualized before ${key}`).toBe(0);
		await page.keyboard.press(key);
		await expect
			.poll(() => pagingState(page))
			.toEqual({ index: to, selected: true, selectedCount: 1, inView: true });
		return to;
	};

	// Below the first viewport: each PageDown lands on a row that was not mounted.
	let at = await press('PageDown', pageSize);
	at = await press('PageDown', at);
	at = await press('PageDown', at);
	// Back up: End then PageUp twice, the second onto a row not mounted before it.
	await page.keyboard.press('End');
	await expect.poll(async () => (await pagingState(page)).index).toBe(PAGED_ROWS - 1);
	await page.keyboard.press('PageUp');
	await expect.poll(async () => (await pagingState(page)).index).toBe(PAGED_ROWS - 1 - pageSize);
	at = await press('PageUp', PAGED_ROWS - 1 - pageSize);
	expect(at).toBeGreaterThan(pageSize);
});
