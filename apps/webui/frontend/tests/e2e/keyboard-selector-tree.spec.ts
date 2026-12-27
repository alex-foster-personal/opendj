/**
 * requirement: A11Y-9723 (#9397, K5 of epic #9372)
 * requirement: SEARCH-NAV-14786 (#13428) selector focus after library search refresh
 * requirement: A11Y-9723 (#12546) selector root order at responsive widths
 *
 * /performance registers its sections, deck parts and mixer controls as keyboard
 * selector nodes. K3 (the WASD binding) is not on main yet, so this drives the live
 * tree through window.__odjSelector, the same handle agents use.
 *
 * Acceptance:
 * - [if] four-deck mode renders [then] the root sections are topbar, waveforms, decks, library in reading order [then stop]
 * - [if] decks is drilled into once, then twice [then] the selection is deck.1, then deck.1.header [then stop]
 * - [if] channel 4 LOW is reached by right/down moves from the mixer [then] its id is mixer.ch4.low [then stop]
 * - [if] two-deck mode hides decks 3 and 4 [then] their nodes leave the tree and no move lands on them [then stop]
 * - [if] focused library track survives filter refresh [then] same data-sel-node id, [else stop]
 * - [if] focused track vanishes on filter [then] focus uses safe fallback, [else stop]
 * - [if] search input holds focus during filter [then] activeElement unchanged, [else stop]
 * - [if] selector movement selects a different node while Tab focus stays put [then] focus-visible and selector rings stay distinguishable [else stop]
 * - [if] selector state is cleared [then] the ring leaves the DOM and the next Tab shows normal focus-visible styling (#12555) [else stop]
 * - [if] the focused channel 1 fader re-mounts in the LESS swap [then] its new slider holds focus (#13428) [then stop]
 * - [if] a deck is drilled into from the decks section [then] drill lands on deck.N then a deck part [then stop]
 * - [if] each declared deck part is present in MORE mode [then] every inventory id is in the tree [then stop]
 * - [if] a deck part is disabled or removed by layout [then] its ids leave the snapshot [then stop]
 * - [if] MORE or LESS renders [then] every live selector node has a unique id, one visible
 *   data-sel-node element and a non-zero area; LESS lists no deck 3/4 node (#12545) [then stop]
 * - [if] the performance screen loads at a wide viewport (1920px) [then] root rects read topbar,
 *   waveforms, decks, library top-to-bottom/left-to-right (#12546) [then stop]
 * - [if] the performance screen loads at a narrow supported viewport (1280px, 1024px) [then] the same
 *   root reading order holds from rendered geometry (#12546) [then stop]
 * - [if] root geometry changes after a MORE/LESS toggle or a resize [then] the root reading
 *   order still holds (#12546) [then stop]
 *
 * deck_layout persists to the shared ui-prefs.json, so afterEach puts it back the way
 * topbar-list-view-geometry.spec.ts does.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

import {
	BANNER_SEL_ACTIONS,
	bannerSelId,
	type BannerSelName
} from '../../src/lib/components/rb/banner-selector-ids';
import type { SelectorCommandId } from '../../src/lib/keyboard/command-registry';
import { waitForPerformanceIpc } from './support/performance-ready';
import {
	assertFocusAndSelectorRingsDistinguishable,
	readFocusSelectorCoexistence,
	syncSelectorRingToDomSelection
} from './support/selector-focus-ring';
import { watchUiPrefsPuts, type UiPrefsPutWatch } from './support/ui-prefs-puts';

type Dir = 'up' | 'down' | 'left' | 'right';

async function diskPrefs(request: APIRequestContext): Promise<Record<string, unknown>> {
	const res = await request.get('/api/v1/ui-prefs');
	expect(res.ok(), await res.text()).toBeTruthy();
	return (await res.json()) as Record<string, unknown>;
}

let before: Record<string, unknown> | null = null;
let activeWatch: UiPrefsPutWatch | null = null;

test.beforeEach(async ({ page, request }) => {
	const disk = await diskPrefs(request);
	// A fresh data dir has no deck_layout on disk: nothing to restore then.
	before = 'deck_layout' in disk ? { deck_layout: disk.deck_layout } : null;
	activeWatch = watchUiPrefsPuts(page);
});

test.afterEach(async ({ request }) => {
	const watch = activeWatch;
	activeWatch = null;
	const restore = before;
	before = null;
	try {
		await watch?.settle();
	} finally {
		if (restore !== null) {
			const res = await request.put('/api/v1/ui-prefs', { data: restore });
			expect(res.ok(), await res.text()).toBeTruthy();
			expect((await diskPrefs(request)).deck_layout).toEqual(restore.deck_layout);
		}
	}
});

async function loadDeckOneForSelectorFocus(page: Page): Promise<void> {
	const stableId = await page
		.locator('[data-testid="track-row"]')
		.first()
		.getAttribute('data-stable-id');
	expect(stableId, 'fixture row has no data-stable-id').toBeTruthy();
	await page.evaluate(async (id) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		await ipc.dispatch({ type: 'load', deck: 1, stable_id: id });
	}, stableId as string);
	await expect(page.locator('[data-testid="play-deck-1"]')).toBeEnabled({ timeout: 15_000 });
}

type Viewport = { width: number; height: number };
const DEFAULT_VIEWPORT: Viewport = { width: 1440, height: 1000 };

async function boot(
	page: Page,
	layout: 'MORE' | 'LESS',
	viewport: Viewport = DEFAULT_VIEWPORT
): Promise<void> {
	await page.setViewportSize(viewport);
	await page.goto('/performance');
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);
	await setLayout(page, layout);
}

async function setLayout(page: Page, mode: 'MORE' | 'LESS'): Promise<void> {
	await page
		.locator('.deck-layout-toggle')
		.getByRole('button', { name: mode, exact: true })
		.click();
	if (mode === 'LESS') await expect(page.locator('.perf-root')).toHaveClass(/deck-layout-less/);
	else await expect(page.locator('.perf-root')).not.toHaveClass(/deck-layout-less/);
	// Let the 200ms deck LESS/MORE transition settle before rects are measured.
	await page.waitForTimeout(400);
}

const nodeIds = (page: Page): Promise<string[]> =>
	page.evaluate(() => window.__odjSelector!.nodes().map((n) => n.id));
const rootIds = (page: Page): Promise<string[]> =>
	page.evaluate(() =>
		window
			.__odjSelector!.nodes()
			.filter((n) => n.parentId === null)
			.map((n) => n.id)
	);
const start = (page: Page, id: string): Promise<string> =>
	page.evaluate((i) => window.__odjSelector!.start(i), id);
const drillIn = (page: Page): Promise<string> =>
	page.evaluate(() => window.__odjSelector!.drillIn());
const move = (page: Page, dir: Dir): Promise<string> =>
	page.evaluate((d) => window.__odjSelector!.move(d), dir);
const deckPartIds = (page: Page, deck: number): Promise<readonly string[]> =>
	page.evaluate((n) => window.__odjSelector!.deckPartNodeIds(n as 1 | 2 | 3 | 4), deck);
const deckParts = (page: Page): Promise<readonly string[]> =>
	page.evaluate(() => [...window.__odjSelector!.deckParts()]);

test('selector commands are discoverable and share the agent handle selection', async ({
	page
}) => {
	test.setTimeout(90_000);
	await boot(page, 'MORE');
	await start(page, 'decks');
	const commands = await page.evaluate(() => window.__odjSelector!.commands());
	expect(commands.map((command) => command.id).sort()).toEqual([
		'selector.drill-in',
		'selector.drill-out',
		'selector.move.down',
		'selector.move.left',
		'selector.move.right',
		'selector.move.up'
	]);
	for (const command of commands) {
		expect(command.label.trim().length).toBeGreaterThan(0);
		expect(command.scope).toBe('global');
		expect(command).not.toHaveProperty('run');
	}
	expect(await page.evaluate(() => window.__odjSelector!.selected())).toBe('decks');
	const invoke = async (id: SelectorCommandId, expected: string): Promise<void> => {
		const result = await page.evaluate((commandId) => {
			const selector = window.__odjSelector!;
			return { returned: selector.run(commandId), selected: selector.selected() };
		}, id);
		expect(result).toEqual({ returned: expected, selected: expected });
	};
	await invoke('selector.drill-out', 'decks');
	await invoke('selector.drill-in', 'deck.1');
	expect(await drillIn(page)).toBe('deck.1.header');
	await invoke('selector.drill-in', 'deck.1.header');
	await invoke('selector.drill-out', 'deck.1');
	await invoke('selector.move.right', 'mixer');
	expect(await move(page, 'left')).toBe('deck.1');
	await expect(
		page.evaluate(() => Reflect.apply(window.__odjSelector!.run, null, ['selector.unknown']))
	).rejects.toThrow(/Unknown selector command/);
});

async function moveUntil(
	page: Page,
	dir: Dir,
	target: string,
	maxSteps: number
): Promise<string[]> {
	const path: string[] = [];
	for (let i = 0; i < maxSteps; i++) {
		const id = await move(page, dir);
		path.push(id);
		if (id === target) return path;
	}
	throw new Error(`moving ${dir} never reached ${target}: ${path.join(' -> ')}`);
}

test('A11Y-9723: four-deck roots, drill into deck.1.header, reach mixer.ch4.low', async ({
	page
}) => {
	test.setTimeout(90_000);
	await boot(page, 'MORE');

	expect(await rootIds(page)).toEqual(['topbar', 'waveforms', 'decks', 'library']);
	const ids = await nodeIds(page);
	for (const n of [1, 2, 3, 4]) expect(ids).toContain(`deck.${n}.header`);

	expect(await start(page, 'decks')).toBe('decks');
	expect(await drillIn(page)).toBe('deck.1');
	expect(await drillIn(page)).toBe('deck.1.header');

	await start(page, 'deck.1');
	await moveUntil(page, 'right', 'mixer', 3);
	const landed = await drillIn(page);
	expect(landed.startsWith('mixer.'), `mixer drill-in lands on a mixer child, got ${landed}`).toBe(
		true
	);
	if (landed !== 'mixer.ch4') await moveUntil(page, 'right', 'mixer.ch4', 4);
	await drillIn(page);
	await moveUntil(page, 'down', 'mixer.ch4.low', 6);
	await expect(page.locator('[data-sel-node="mixer.ch4.low"]')).toHaveCount(1);
});

test('[if] selector movement changes selection while Tab focus stays on play [then] focus and selector rings stay visible and distinct, [else stop]', async ({
	page
}) => {
	test.setTimeout(90_000);
	await boot(page, 'MORE');
	await loadDeckOneForSelectorFocus(page);

	await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
	for (let i = 0; i < 600; i++) {
		await page.keyboard.press('Tab');
		const onPlay = await page.evaluate(
			() =>
				document.activeElement?.matches('[data-testid="play-deck-1"]') === true &&
				(document.activeElement as HTMLElement).matches(':focus-visible')
		);
		if (onPlay) break;
	}
	await expect(page.locator('[data-testid="play-deck-1"]')).toBeFocused();

	await page.evaluate(() => window.__odjSelector!.start('deck.1'));
	await page.evaluate(() => window.__odjSelector!.move('right'));
	const selectedAfterMove = await syncSelectorRingToDomSelection(page);
	expect(selectedAfterMove, 'selector move should leave deck.1').not.toBe('deck.1');

	const focusedSelNode = await page.evaluate(() => {
		const el = document.activeElement as HTMLElement;
		return el.closest('[data-sel-node]')?.getAttribute('data-sel-node') ?? null;
	});
	expect(focusedSelNode, 'play button sits under a selector node').toBeTruthy();
	expect(selectedAfterMove).not.toBe(focusedSelNode);

	const snapshot = await readFocusSelectorCoexistence(page);
	assertFocusAndSelectorRingsDistinguishable(snapshot, 'selector move with play focused');
});

test('[if] selector state is cleared [then] the ring leaves the DOM and the next Tab still shows normal focus-visible styling, [else stop] (#12555, A11Y-9552, A11Y-11403)', async ({
	page
}) => {
	test.setTimeout(90_000);
	await boot(page, 'MORE');

	const liveSelection = await page.evaluate(() => {
		const keyboard = window.__odjKeyboard;
		if (keyboard === undefined) throw new Error('__odjKeyboard is not installed');
		const result = keyboard.run('selector.move.right');
		if (!result.ok) throw new Error(`live selector command refused: ${result.refusal}`);
		const selectedId = keyboard.selector().selectedId;
		if (selectedId === null) throw new Error('live selector command did not select a node');
		return { result, selectedId };
	});
	expect(liveSelection.result.selected).toBe(liveSelection.selectedId);
	await expect(page.getByTestId('selector-ring')).toHaveCount(1);
	await expect(page.getByTestId('selector-ring')).toBeVisible();

	await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
	await page.keyboard.press('Tab');
	const activeBeforeClear = await readFocusSelectorCoexistence(page);
	assertFocusAndSelectorRingsDistinguishable(activeBeforeClear, 'live selector before clear');

	await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
	await expect.poll(() => page.evaluate(() => document.activeElement === document.body)).toBe(true);
	await page.keyboard.press('Escape');

	await expect
		.poll(() =>
			page.evaluate(() => {
				const keyboard = window.__odjKeyboard;
				if (keyboard === undefined) throw new Error('__odjKeyboard is not installed');
				return keyboard.selector().selectedId;
			})
		)
		.toBeNull();
	await expect(page.getByTestId('selector-ring')).toHaveCount(0);

	await page.keyboard.press('Tab');
	const afterClear = await readFocusSelectorCoexistence(page);
	expect(afterClear.focus, 'Tab after selector clear did not focus a control').not.toBeNull();
	expect(afterClear.focus?.focusVisible).toBe(true);
	expect(afterClear.focus?.outlineStyle).not.toBe('none');
	const outlineWidth = Number.parseFloat(afterClear.focus?.outlineWidth ?? 'NaN');
	expect(outlineWidth).toBeGreaterThanOrEqual(2);
	expect(afterClear.focus?.outlineColor).not.toMatch(/^(transparent|rgba\(.*\s*0\))$/);
	expect(afterClear.selectorRing).toBeNull();
	expect(await page.getByTestId('selector-ring').count()).toBe(0);
	expect(
		await page.evaluate(() => {
			const keyboard = window.__odjKeyboard;
			if (keyboard === undefined) throw new Error('__odjKeyboard is not installed');
			return keyboard.selector().selectedId;
		})
	).toBeNull();
});

test('A11Y-9723: two-deck mode drops decks 3 and 4 from the selector', async ({ page }) => {
	test.setTimeout(90_000);
	await boot(page, 'LESS');

	const ids = await nodeIds(page);
	const hidden = ids.filter((id) => /^(deck\.[34]|mixer\.ch[34])(\.|$)/.test(id));
	expect(hidden, 'no deck 3/4 or channel 3/4 nodes in LESS').toEqual([]);
	await expect(page.locator('.rb-deck[data-deck="3"]')).toHaveAttribute('data-sel-disabled', '');
	await expect(page.locator('.rb-deck[data-deck="4"]')).toHaveAttribute('data-sel-disabled', '');

	await start(page, 'deck.1');
	const dirs: Dir[] = [
		'down',
		'right',
		'down',
		'right',
		'left',
		'down',
		'up',
		'right',
		'down',
		'left',
		'left',
		'down'
	];
	for (const dir of dirs) {
		const id = await move(page, dir);
		expect(id, `move ${dir} stays off hidden decks`).not.toMatch(/^deck\.[34]$/);
	}

	await setLayout(page, 'MORE');
	expect(await nodeIds(page)).toContain('deck.3');
});

const focusedNodeId = (page: Page): Promise<string | null> =>
	page.evaluate(() => {
		const active = document.activeElement;
		if (active === null || active.getAttribute('role') !== 'slider') return null;
		return active.closest('[data-sel-node]')?.getAttribute('data-sel-node') ?? null;
	});

test('#13428: a fader re-mounted by the LESS swap keeps focus by selector id', async ({ page }) => {
	test.setTimeout(90_000);
	await boot(page, 'MORE');
	const fader = page.locator('[data-sel-node="mixer.ch1.fader"] [role="slider"]');
	await fader.focus();
	expect(await focusedNodeId(page)).toBe('mixer.ch1.fader');
	const firstFader = await fader.elementHandle();
	// A script click leaves focus on the fader, so only the re-render can drop it.
	await page.evaluate(() => {
		const buttons = document.querySelectorAll<HTMLButtonElement>('.deck-layout-toggle button');
		const less = [...buttons].find((button) => button.textContent?.trim() === 'LESS');
		if (less === undefined) throw new Error('no LESS button in .deck-layout-toggle');
		less.click();
	});
	await expect(page.locator('.perf-root')).toHaveClass(/deck-layout-less/);
	await expect.poll(() => focusedNodeId(page)).toBe('mixer.ch1.fader');
	const stillMounted = await firstFader!.evaluate((el) => el.isConnected);
	expect(stillMounted, 'the LESS swap re-mounted the fader').toBe(false);
});

test('[if] a deck is drilled into from the decks section [then] drill lands on deck.N then a deck part, [else stop]', async ({
	page
}) => {
	test.setTimeout(90_000);
	await boot(page, 'MORE');
	expect(await start(page, 'decks')).toBe('decks');
	const deckGroup = await drillIn(page);
	expect(deckGroup, 'first drill-in reaches a deck group').toMatch(/^deck\.[1-4]$/);
	const deckPart = await drillIn(page);
	const parts = await deckPartIds(page, Number(deckGroup.slice(5)));
	expect(parts, `second drill-in reaches a deck part, got ${deckPart}`).toContain(deckPart);
});

test('[if] each declared deck part is present in MORE mode [then] every inventory id is in the tree, [else stop]', async ({
	page
}) => {
	test.setTimeout(90_000);
	await boot(page, 'MORE');
	const ids = new Set(await nodeIds(page));
	expect(await deckParts(page)).toHaveLength(7);
	for (const deck of [1, 2, 3, 4] as const) {
		for (const partId of await deckPartIds(page, deck)) {
			expect(ids, `${partId} missing from selector snapshot`).toContain(partId);
			await expect(page.locator(`[data-sel-node="${partId}"]`)).toHaveCount(1);
		}
	}
});

test('[if] a deck part is disabled or removed by layout [then] its ids leave the snapshot, [else stop]', async ({
	page
}) => {
	test.setTimeout(90_000);
	await boot(page, 'LESS');
	const ids = await nodeIds(page);
	const hiddenParts = [...(await deckPartIds(page, 3)), ...(await deckPartIds(page, 4))];
	expect(
		ids.filter((id) => hiddenParts.includes(id)),
		'deck 3/4 parts absent in LESS snapshot'
	).toEqual([]);
	await expect(page.locator('.rb-deck[data-deck="3"]')).toHaveAttribute('data-sel-disabled', '');
	await expect(page.locator('.rb-deck[data-deck="4"]')).toHaveAttribute('data-sel-disabled', '');
	expect(ids).toContain('deck.1.header');
});

const activeSelectorId = (page: Page): Promise<string | null> =>
	page.evaluate(() => {
		const active = document.activeElement;
		if (!(active instanceof HTMLElement)) return null;
		if (active.matches('input, textarea, select')) return null;
		const ce = active.getAttribute('contenteditable');
		if (ce === '' || ce === 'true') return null;
		const host = active.closest('[data-sel-node]');
		return host?.getAttribute('data-sel-node') ?? null;
	});

async function focusLibraryTrackRow(page: Page): Promise<{ stableId: string; selectorId: string }> {
	const row = page.locator('[data-testid="track-row"]').first();
	await expect(row).toBeVisible();
	const stableId = await row.getAttribute('data-stable-id');
	expect(stableId).toBeTruthy();
	await row.focus();
	const selectorId = `library.track.${stableId}`;
	await expect.poll(async () => activeSelectorId(page), { timeout: 5_000 }).toBe(selectorId);
	return { stableId: stableId!, selectorId };
}

/** Set a track's genre through the real API, which takes the current ETag as If-Match. */
async function _setGenre(
	request: APIRequestContext,
	trackUrl: string,
	genre: string | null
): Promise<void> {
	const current = await request.get(trackUrl);
	const res = await request.patch(trackUrl, {
		data: { genre },
		headers: { 'If-Match': current.headers()['etag'] }
	});
	expect(res.ok(), await res.text()).toBeTruthy();
}

test('SEARCH-NAV-14786: library track selector focus survives local filter refresh', async ({
	page,
	request
}) => {
	test.setTimeout(90_000);
	await boot(page, 'MORE');
	const firstId = await page
		.locator('[data-testid="track-row"]')
		.first()
		.getAttribute('data-stable-id');
	const trackUrl = `/api/v1/tracks/${firstId}`;
	const before = await request.get(trackUrl);
	expect(before.ok(), await before.text()).toBeTruthy();
	const { genre } = (await before.json()) as { genre: string | null };
	try {
		// The root fixture's tracks carry no genre, so give this one a tag to click.
		await _setGenre(request, trackUrl, 'House');
		await boot(page, 'MORE');
		const { stableId, selectorId } = await focusLibraryTrackRow(page);
		expect(stableId).toBe(firstId);
		const genreTag = page
			.locator(`[data-testid="track-row"][data-stable-id="${stableId}"] .genre-tag`)
			.first();
		await expect(genreTag).toBeVisible();
		await genreTag.click();
		await page.waitForTimeout(350);
		await expect(
			page.locator(`[data-testid="track-row"][data-stable-id="${stableId}"]`)
		).toBeVisible();
		expect(await activeSelectorId(page)).toBe(selectorId);
	} finally {
		await _setGenre(request, trackUrl, genre);
	}
});

test('SEARCH-NAV-14786: missing track falls back to library section selector', async ({ page }) => {
	test.setTimeout(90_000);
	await boot(page, 'MORE');
	const { selectorId } = await focusLibraryTrackRow(page);
	await page.evaluate((query) => {
		const run = (window as unknown as { __odjRequestBrowserSearch?: (q: string) => void })
			.__odjRequestBrowserSearch;
		if (run === undefined) throw new Error('__odjRequestBrowserSearch missing');
		run(query);
	}, 'title:contains:zzxxyy_nomatch_13428');
	await page.waitForTimeout(300);
	expect(await activeSelectorId(page)).not.toBe(selectorId);
	// planSelectorFocusAfterRefresh: the nearest sibling in the library section (a pane
	// leaf such as the search field counts, #13703), else the section itself.
	expect(await activeSelectorId(page)).toMatch(/^library(\.|$)/);
});

test('SEARCH-NAV-14786: filter refresh does not steal focus from search input', async ({
	page
}) => {
	test.setTimeout(90_000);
	await boot(page, 'MORE');
	const search = page.locator('.rb-search input');
	await search.click();
	await search.fill('a');
	await page.waitForTimeout(250);
	const focused = await page.evaluate(() => {
		const active = document.activeElement;
		return active instanceof HTMLInputElement && active.closest('.rb-search') !== null;
	});
	expect(focused).toBe(true);
});

type GeometryAudit = { id: string; problem: string }[];

/** Every live node: unique id, exactly one visible data-sel-node element, non-zero area. */
const auditLiveGeometry = (page: Page): Promise<GeometryAudit> =>
	page.evaluate(() => {
		const problems: { id: string; problem: string }[] = [];
		const seen = new Set<string>();
		for (const node of window.__odjSelector!.nodes()) {
			if (seen.has(node.id)) problems.push({ id: node.id, problem: 'duplicate id' });
			seen.add(node.id);
			if (!(node.rect.width > 0 && node.rect.height > 0)) {
				problems.push({ id: node.id, problem: `no area ${node.rect.width}x${node.rect.height}` });
			}
			const els = document.querySelectorAll<HTMLElement>(
				`[data-sel-node="${CSS.escape(node.id)}"]`
			);
			if (els.length !== 1) {
				problems.push({ id: node.id, problem: `${els.length} data-sel-node elements` });
				continue;
			}
			const el = els[0];
			const hidden =
				getComputedStyle(el).display === 'contents'
					? ![...el.children].some((child) => child.checkVisibility())
					: !el.checkVisibility({ visibilityProperty: true });
			if (hidden) problems.push({ id: node.id, problem: 'element not visible' });
		}
		return problems;
	});

for (const layout of ['MORE', 'LESS'] as const) {
	test(`#12545: every live selector node in ${layout} has a unique id and visible measurable geometry`, async ({
		page
	}) => {
		test.setTimeout(90_000);
		await boot(page, layout);
		const ids = await nodeIds(page);
		if (layout === 'MORE') {
			for (const n of [1, 2, 3, 4]) expect(ids).toContain(`deck.${n}`);
		} else {
			expect(ids.filter((id) => /^(deck\.[34]|mixer\.ch[34])(\.|$)/.test(id))).toEqual([]);
		}
		expect(await auditLiveGeometry(page)).toEqual([]);
	});
}

type Rect = { x: number; y: number; width: number; height: number };
type RootGeometry = { id: string; rect: Rect };

const EXPECTED_ROOTS = ['topbar', 'waveforms', 'decks', 'library'] as const;
/** Sub-pixel rounding allowance when comparing rendered edges. */
const EDGE_TOLERANCE_PX = 1;

/**
 * Wide and narrow widths the performance screen supports (see performance-deck-*.spec.ts and
 * performance-topbar-responsive.spec.ts). Height stays at 1000+: at 800px tall the library
 * renders no track rows, which boot() needs.
 */
const ROOT_ORDER_VIEWPORTS = [
	{ name: 'wide', width: 1920, height: 1080 },
	{ name: 'narrow', width: 1280, height: 1000 },
	{ name: 'narrow-min', width: 1024, height: 1000 }
] as const;

/** Transient banners register as roots wherever they float (banner-selector-ids.ts); not sections. */
const BANNER_ROOT_IDS: ReadonlySet<string> = new Set(
	(Object.keys(BANNER_SEL_ACTIONS) as BannerSelName[]).map(bannerSelId)
);

/** Section roots (every root except a shown banner) with their live rendered rects. */
const rootGeometry = async (page: Page): Promise<RootGeometry[]> =>
	(
		await page.evaluate(() =>
			window
				.__odjSelector!.nodes()
				.filter((n) => n.parentId === null)
				.map((n) => ({
					id: n.id,
					rect: { x: n.rect.x, y: n.rect.y, width: n.rect.width, height: n.rect.height }
				}))
		)
	).filter((root) => !BANNER_ROOT_IDS.has(root.id));

/** True when b starts below a, or sits in a's row starting at or right of a's right edge. */
function readsAfter(a: Rect, b: Rect): boolean {
	const stacked = b.y >= a.y + a.height - EDGE_TOLERANCE_PX;
	const sameRow = b.y < a.y + a.height && a.y < b.y + b.height;
	const rightOf = b.x >= a.x + a.width - EDGE_TOLERANCE_PX;
	return stacked || (sameRow && rightOf);
}

function assertRootReadingOrder(roots: RootGeometry[], label: string): void {
	const dump = JSON.stringify(roots);
	expect([...roots.map((r) => r.id)].sort(), `${label}: root ids ${dump}`).toEqual(
		[...EXPECTED_ROOTS].sort()
	);
	const byId = new Map(roots.map((r) => [r.id, r.rect]));
	for (const id of EXPECTED_ROOTS) {
		const rect = byId.get(id)!;
		expect(rect.width > 0 && rect.height > 0, `${label}: ${id} has no area ${dump}`).toBe(true);
	}
	for (let i = 1; i < EXPECTED_ROOTS.length; i++) {
		const prev = EXPECTED_ROOTS[i - 1];
		const next = EXPECTED_ROOTS[i];
		expect(
			readsAfter(byId.get(prev)!, byId.get(next)!),
			`${label}: ${next} does not read after ${prev} ${dump}`
		).toBe(true);
	}
	expect(
		roots.map((r) => r.id),
		`${label}: registry root order ${dump}`
	).toEqual([...EXPECTED_ROOTS]);
}

const sameRect = (a: Rect, b: Rect): boolean =>
	Math.abs(a.x - b.x) < EDGE_TOLERANCE_PX &&
	Math.abs(a.y - b.y) < EDGE_TOLERANCE_PX &&
	Math.abs(a.width - b.width) < EDGE_TOLERANCE_PX &&
	Math.abs(a.height - b.height) < EDGE_TOLERANCE_PX;

function changedRootIds(before: RootGeometry[], after: RootGeometry[]): string[] {
	const afterById = new Map(after.map((r) => [r.id, r.rect]));
	return before
		.filter((r) => {
			const other = afterById.get(r.id);
			return other === undefined || !sameRect(r.rect, other);
		})
		.map((r) => r.id);
}

for (const viewport of ROOT_ORDER_VIEWPORTS) {
	test(`#12546: root sections keep reading order by rendered geometry at ${viewport.name} ${viewport.width}px`, async ({
		page
	}) => {
		test.setTimeout(90_000);
		const size = { width: viewport.width, height: viewport.height };
		await boot(page, 'MORE', size);
		const more = await rootGeometry(page);
		assertRootReadingOrder(more, `${viewport.name} MORE`);
		await setLayout(page, 'LESS');
		const less = await rootGeometry(page);
		assertRootReadingOrder(less, `${viewport.name} LESS`);
		expect(
			changedRootIds(more, less).length,
			`${viewport.name}: MORE/LESS toggle moved no root ${JSON.stringify({ more, less })}`
		).toBeGreaterThan(0);
		await setLayout(page, 'MORE');
		assertRootReadingOrder(await rootGeometry(page), `${viewport.name} MORE again`);
	});
}

test('#12546: root reading order holds across a live wide-to-narrow resize', async ({ page }) => {
	test.setTimeout(90_000);
	const [wide, narrow] = ROOT_ORDER_VIEWPORTS;
	await boot(page, 'MORE', { width: wide.width, height: wide.height });
	const before = await rootGeometry(page);
	assertRootReadingOrder(before, 'wide before resize');
	await page.setViewportSize({ width: narrow.width, height: narrow.height });
	await expect
		.poll(async () => changedRootIds(before, await rootGeometry(page)).length, {
			message: 'roots never re-laid out after the resize'
		})
		.toBeGreaterThan(0);
	// Let any width-driven transition settle before the final measurement.
	await page.waitForTimeout(400);
	assertRootReadingOrder(await rootGeometry(page), 'narrow after resize');
});
