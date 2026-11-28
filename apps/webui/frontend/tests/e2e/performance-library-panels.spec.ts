/**
 * LIBUX-02 combined Next / Recommended library panels, proven in a real browser.
 *
 * ONE chevron toggles both strips together; collapse state lives in module scope
 * only (`window.__mdtLibraryPanels`), strips unmount while collapsed, and nothing
 * is written to persisted prefs.
 *
 * Acceptance:
 *   [if] Hide leaves strips mounted in the DOM [then STOP] collapse is cosmetic only
 *   [if] toggling Hide/Show mutates localStorage or sessionStorage [then STOP] session-only
 *        state was persisted
 *   [if] the collapse bar or health controls are not hit-testable [then STOP] clicks are stolen
 *   [if] hiding the strips does not grow the track table [then STOP] reclaimed space is lost
 */
import assert from 'node:assert/strict';
import { expect, test, type Page } from '@playwright/test';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fixtureManifestExists, primaryFixtureStableId } from './support/fixture-manifest';
import { waitForPerformanceIpc } from './support/performance-ready';

const REPOSITORY_ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));
const MANIFEST_PATH = join(
	process.env.MDT_DATA_DIR ?? join(REPOSITORY_ROOT, 'data'),
	'fixture-manifest.json'
);
// Was a hardcoded row from the maintainer's personal library (REAL_FLAWLESS_STABLE_ID).
const HAS_MANIFEST = fixtureManifestExists(MANIFEST_PATH);
const FIXTURE_STABLE_ID = HAS_MANIFEST ? primaryFixtureStableId(MANIFEST_PATH) : '';

type LibraryPanelsBridge = { get: () => boolean; set: (collapsed: boolean) => void };

/** LIBUX-02 collapse is module-scope only; unrelated localStorage writers (performance
 * session snapshot, perf event log) may land asynchronously after the library settles. */
const readPanelPersistenceSnapshot = (page: Page) =>
	page.evaluate(() => {
		const raw = localStorage.getItem('mdt.rb.ui-prefs.v1');
		const prefs = raw ? (JSON.parse(raw) as Record<string, unknown>) : {};
		return {
			next_panel_collapsed: prefs.next_panel_collapsed,
			recommended_panel_collapsed: prefs.recommended_panel_collapsed,
			session: Object.fromEntries(
				Object.keys(sessionStorage).map((key) => [key, sessionStorage.getItem(key)])
			)
		};
	});

test('combined Next / Recommended toggle is session-only and removes strips while collapsed', async ({
	page
}) => {
	await page.goto('/performance');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await page.evaluate(() => {
		const bridge = (window as Window & { __mdtLibraryPanels?: LibraryPanelsBridge })
			.__mdtLibraryPanels;
		if (bridge === undefined) {
			throw new Error('window.__mdtLibraryPanels is not installed');
		}
		bridge.set(false);
	});

	const hide = page.getByRole('button', { name: 'Hide Next / Recommended panels' });
	await expect(hide).toBeVisible();
	await expect(page.locator('.library-panels-strips')).toHaveCount(1);

	const storageBefore = await readPanelPersistenceSnapshot(page);

	await hide.click();
	await expect(page.getByRole('button', { name: 'Show Next / Recommended panels' })).toBeVisible();
	expect(
		await page.evaluate(() =>
			(window as Window & { __mdtLibraryPanels?: LibraryPanelsBridge }).__mdtLibraryPanels?.get()
		)
	).toBe(true);
	await expect(page.locator('.library-panels-strips')).toHaveCount(0);

	const storageAfter = await readPanelPersistenceSnapshot(page);
	expect(storageAfter).toEqual(storageBefore);

	const hitTargets = await page.evaluate(() => {
		const selectors = ['[data-testid="library-panels-collapse-bar"]', '.library-health'] as const;
		return selectors.map((selector) => {
			const element = document.querySelector<HTMLElement>(selector);
			if (element === null) throw new Error(`${selector} missing`);
			const rect = element.getBoundingClientRect();
			const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
			return hit?.closest(selector) === element || hit === element;
		});
	});
	expect(hitTargets).toEqual([true, true]);
});

/**
 * Pin 9036adcedf4f: collapsing the suggestion area must give its vertical space
 * to the track table. LIBUX-02 replaced independent NEXT/RECC rails with one
 * combined strip block (`.library-panels-strips`); hiding it must shrink that
 * block to zero height and grow `.tt-root` by at least the released pixels.
 *
 * Acceptance:
 *   [if] the table is not taller with strips hidden [then STOP] collapse costs space
 *   [if] strip height stays positive while hidden [then STOP] strips were not unmounted
 *   [if] the table grows by less than the strip height [then STOP] pixels went elsewhere
 */
// pin 5e3ed689ad3a. the maintainer reported the filter as GONE; it was only its control
// that was gone, hidden inside the search-focused options row. The regression
// this guards is precisely "visible without touching the search box", so it
// asserts against a freshly loaded page and never focuses search. No fixture
// identity is needed, so unlike the specs above this runs in both modes.
test('the compatible filter control is visible without focusing search, and persists', async ({
	page
}) => {
	await page.goto('/performance');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	const compatible = page.getByRole('checkbox', {
		name: 'Show only tracks compatible with the reference deck (master, else playing, else any loaded with key and BPM)'
	});
	await expect(compatible).toBeVisible();
	await expect(compatible).not.toBeChecked();

	// try/finally, not a trailing statement: this suite is serial, so an
	// assertion that throws between the check and the reset would leave
	// next_only_filter persisted as true and silently filter the library for
	// every later test in the file (blinded review, PR #1672).
	try {
		await compatible.check();
		await expect(compatible).toBeChecked();
		await page.reload({ waitUntil: 'domcontentloaded' });
		await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
		const afterReload = page.getByRole('checkbox', {
			name: 'Show only tracks compatible with the reference deck (master, else playing, else any loaded with key and BPM)'
		});
		await expect(afterReload).toBeVisible();
		await expect(afterReload).toBeChecked();
	} finally {
		// Through the real control, not a synthesized command: this is the only
		// documented way the pref goes back off, and a made-up dispatch shape
		// silently does nothing (it did, on the first run of this test).
		const box = page.getByRole('checkbox', {
			name: 'Show only tracks compatible with the reference deck (master, else playing, else any loaded with key and BPM)'
		});
		if (await box.isChecked()) await box.uncheck();
	}
	await expect(
		page.getByRole('checkbox', {
			name: 'Show only tracks compatible with the reference deck (master, else playing, else any loaded with key and BPM)'
		})
	).not.toBeChecked();
});

test('library key wheel: click, Compatible, Reset, keyboard; rows only in selected keys at 1280x800', async ({
	page
}) => {
	test.skip(
		!HAS_MANIFEST,
		'fixture manifest required: PERFORMANCE_E2E_FIXTURE=0 personal-library real-path gate is UNAVAILABLE in this CI host'
	);
	// Start from no selection whatever an earlier run left on disk, through the
	// wheel's own HTTP twin (agent parity, #7599).
	const reset = await page.request.post('/api/v1/ui-prefs/library-key-filter', {
		data: { action: 'reset' }
	});
	expect(reset.ok()).toBe(true);
	expect(await reset.json()).toEqual({ library_key_filter: [] });
	// Serial worker + shared fixture data dir: the compatible-filter spec above can
	// leave next_only_filter on disk after its reload path.
	const prefs = await page.request.put('/api/v1/ui-prefs', {
		data: { next_only_filter: false }
	});
	expect(prefs.ok(), await prefs.text()).toBeTruthy();
	// Bootstrap rows at a tall viewport: at 800px the list panel can clip `.table-wrap`
	// to zero visible pixels before PERF-UI-01 strip collapse settles (#13677).
	await page.setViewportSize({ width: 1280, height: 1003 });
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	// Tall viewport first so rows mount; IPC beats a tree click that can sit under
	// strip auto-collapse at 800px (command-bar uses click only after a settled pane).
	await page.evaluate(async () => {
		await window.musicDjToolsPerformance!.dispatch({
			type: 'browser_select_playlist',
			playlist_id: 'all'
		});
	});
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({
		timeout: 30_000
	});
	await page.setViewportSize({ width: 1280, height: 800 });
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({
		timeout: 30_000
	});

	const rowKeysShown = () =>
		page.evaluate(() =>
			[...document.querySelectorAll('[data-testid="track-row"]')]
				.map((row) => row.getAttribute('data-canonical-camelot-key'))
				.filter((key): key is string => key !== null && key !== '')
		);

	const referenceRow = page
		.locator('[data-testid="track-row"][data-canonical-camelot-key]')
		.first();
	await expect(referenceRow).toBeVisible();
	const referenceKey = await referenceRow.getAttribute('data-canonical-camelot-key');
	assert.ok(referenceKey !== null);
	assert.match(referenceKey, /^(?:1[0-2]|[1-9])[AB]$/);

	await referenceRow.click();
	await page.getByRole('button', { name: 'Key', exact: true }).click();

	// Click one segment: that key is pressed and the table holds only it.
	const refSegment = page.getByTestId(`library-key-segment-${referenceKey}`);
	await refSegment.click();
	await expect(page.getByRole('button', { name: 'Key (1)' })).toBeVisible();
	await expect(refSegment).toHaveAttribute('aria-pressed', 'true');
	for (const key of await rowKeysShown()) assert.equal(key, referenceKey);

	// Compatible: reference, +/-1 and the A/B swap, exactly four keys.
	await page.getByTestId('library-key-compatible').click();
	await expect(page.getByRole('button', { name: 'Key (4)' })).toBeVisible();
	const pressed = await page
		.locator('[data-testid^="library-key-segment-"][aria-pressed="true"]')
		.evaluateAll((els) => els.map((el) => el.getAttribute('data-camelot-key') ?? ''));
	assert.equal(pressed.length, 4);
	assert.ok(pressed.includes(referenceKey));
	for (const key of await rowKeysShown()) {
		assert.ok(pressed.includes(key), `row key ${key} must be in the selected set`);
	}

	// Reset clears it.
	await page.getByTestId('library-key-reset').click();
	await expect(page.getByRole('button', { name: 'Key', exact: true })).toBeVisible();
	await expect(refSegment).toHaveAttribute('aria-pressed', 'false');

	// Keyboard path: focus a segment, Space toggles it.
	await refSegment.focus();
	await page.keyboard.press(' ');
	await expect(refSegment).toHaveAttribute('aria-pressed', 'true');
	for (const key of await rowKeysShown()) assert.equal(key, referenceKey);
	await page.getByTestId('library-key-reset').click();
});

// Bot review of PR #1672 (discussion_r3975044689): adding an always-present
// control to the browser header risks pushing the rightmost buttons out of
// the `overflow: hidden` list panel at 1280px, where an editable playlist
// ALSO mounts the 190px AddTrackSearch - clipping Bulk Edit / MyTags out of
// reach rather than visibly overflowing.
//
// This measures real geometry in a real browser at that exact viewport,
// against the REAL AddTrackSearch mounted by selecting the fixture's real
// editable playlist ('E2E Fixture Set', seeded by
// deckload_fixture.py --seed-playlists) - not a synthesized stand-in div.
// A synthesized `<div style="width: 190px">` only ever measures the number
// this test's author typed in; it drifts silently the moment
// AddTrackSearch.svelte's own declared width changes, and it never exercises
// the `{#if editablePane}` branch that actually decides whether the control
// mounts. Selecting the real playlist exercises both. If the fixture
// playlist is missing, this fails loudly rather than silently degrading to
// "no editable pane found".
test('no browser-header control is clipped at 1280x800, even at the widest header state', async ({
	page
}) => {
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/performance');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);

	const fixturePlaylist = page.getByTestId('playlist-row').filter({ hasText: 'E2E Fixture Set' });
	await expect(
		fixturePlaylist,
		'fixture playlist "E2E Fixture Set" is not in the tree - run deckload_fixture.py --seed-playlists'
	).toBeVisible();
	await fixturePlaylist.click();
	// AddTrackSearch mounts only once `editablePane` is true (a real,
	// non-"all", non-blank playlist with a settled etag) - waiting on it is
	// waiting on the exact precondition this test needs, not an arbitrary delay.
	// LIBUX-49 (B8) parks AddTrackSearch: still mounted for an editable pane, but
	// hidden, so it takes no header width. Mounted proves the editable branch ran.
	await expect(page.getByTestId('add-track-parked')).toBeAttached();
	await expect(page.getByTestId('add-track-parked')).toBeHidden();

	const clippedLabels = await page.evaluate(() => {
		const panel = document.querySelector('.list-panel');
		const paneHeader = document.querySelector('.pane-header');
		const header = document.querySelector('.header-right');
		const addTrack = header?.querySelector('.add-track') ?? null;
		if (panel === null || paneHeader === null || header === null || addTrack === null) {
			throw new Error('browser header or the real AddTrackSearch control did not mount');
		}
		// TWO containers, because there are two ways to lose a control and
		// only one of them is clipping (blinded review, PR #1672). A row
		// that overflows its own 24px `.pane-header` is still well inside
		// `.list-panel`, so measuring only the panel would miss it - and
		// `.pane-header` has no overflow rule, so that second line does
		// not vanish, it lands on the track table and is painted over by
		// it. Unreachable either way.
		const panelBounds = panel.getBoundingClientRect();
		const headerBounds = paneHeader.getBoundingClientRect();
		const escapes = (rect: DOMRect, bounds: DOMRect) =>
			rect.right > bounds.right + 0.5 || rect.bottom > bounds.bottom + 0.5;
		return [...header.children]
			.map((child) => ({
				label: (child.textContent ?? '').trim().slice(0, 24) || child.className,
				rect: child.getBoundingClientRect()
			}))
			.filter(
				({ rect }) => rect.width > 0 && (escapes(rect, panelBounds) || escapes(rect, headerBounds))
			)
			.map(({ label }) => label);
	});

	expect(
		clippedLabels,
		`browser-header controls escaped their own header row or the list panel: ${clippedLabels.join(', ')}`
	).toEqual([]);
});

// REQ: LIBUX-17
test('activating a blank list tab keeps the pane header one line and the edit pencil above MASTER', async ({
	page
}) => {
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/performance');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await page.getByRole('button', { name: 'Blank List (+)' }).click();
	const blankTab = page.getByRole('tab', { name: /blank list/i }).last();
	await blankTab.click();
	const geometry = await page.evaluate(() => {
		const paneHeader = document.querySelector('.pane-header');
		const master = document.querySelector('.master-dd');
		const pencil = document.querySelector('[data-testid="library-edit-menu"]');
		if (paneHeader === null || master === null || pencil === null) {
			throw new Error('pane header, MASTER, or the edit pencil missing');
		}
		const pencilEl = pencil;
		return {
			paneHeaderHeight: paneHeader.getBoundingClientRect().height,
			masterTop: master.getBoundingClientRect().top,
			pencilTop: pencilEl.getBoundingClientRect().top
		};
	});
	expect(geometry.paneHeaderHeight).toBeLessThanOrEqual(26);
	expect(geometry.pencilTop).toBeLessThanOrEqual(geometry.masterTop + 1);
});

test('hiding the combined Next / Recommended strip gives its vertical space to the library', async ({
	page
}) => {
	await page.setViewportSize({ width: 1680, height: 1003 });
	await page.goto('/performance');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await page.evaluate(() => {
		const bridge = (window as Window & { __mdtLibraryPanels?: LibraryPanelsBridge })
			.__mdtLibraryPanels;
		if (bridge === undefined) {
			throw new Error('window.__mdtLibraryPanels is not installed');
		}
		bridge.set(false);
	});
	await expect(page.getByRole('button', { name: 'Hide Next / Recommended panels' })).toBeVisible();

	const measure = async () =>
		await page.evaluate(() => {
			const rect = (selector: string): DOMRect => {
				const element = document.querySelector(selector);
				if (element === null) throw new Error(`${selector} missing`);
				return element.getBoundingClientRect();
			};
			const strips = document.querySelector('.library-panels-strips');
			return {
				table: rect('.tt-root').height,
				strips: strips ? strips.getBoundingClientRect().height : 0,
				bar: rect('.library-panels-collapse-bar').height,
				libraryWidth: rect('.list-panel').width
			};
		});

	const expanded = await measure();
	expect(expanded.strips).toBeGreaterThan(0);

	await page.getByRole('button', { name: 'Hide Next / Recommended panels' }).click();
	await expect(page.getByRole('button', { name: 'Show Next / Recommended panels' })).toBeVisible();
	const collapsed = await measure();

	expect(collapsed.strips).toBe(0);
	expect(collapsed.table).toBeGreaterThan(expanded.table);
	expect(collapsed.table - expanded.table).toBeGreaterThanOrEqual(
		expanded.strips - collapsed.strips
	);
	expect(collapsed.bar).toBe(expanded.bar);
	expect(collapsed.libraryWidth).toBe(expanded.libraryWidth);

	await page.getByRole('button', { name: 'Show Next / Recommended panels' }).click();
	await expect(page.getByRole('button', { name: 'Hide Next / Recommended panels' })).toBeVisible();
	await expect(page.locator('.library-panels-strips')).toHaveCount(1);
});
