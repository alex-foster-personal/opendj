/**
 * A11Y-11403: tabbing through /performance shows the one keyboard focus ring
 * on every control kind, and a mouse click does not.
 *
 *   [if] Tab never reaches the top bar, a play button, a knob, the crossfader or a library row [then ⛔️]
 *   [if] any of those stops has computed outline-style none or under 2px [then ⛔️]
 *   [if] a mouse click on a knob or play button leaves a visible ring [then ⛔️]
 *   [if] Tab focuses a selector-registered control while the selector ring is on that node [then ⛔️ if the ring hides the focus outline]
 *   [if] live selector state is active and Tab moves focus to another control [then ⛔️ if the selected ring or new focus outline disappears]
 *   [if] a mouse click focuses a registered control while the selector ring is shown [then ⛔️ if a keyboard ring appears or selection vanishes]
 *   [if] each shipped skin is selected in dark theme, or the default skin in light theme [then ⛔️ if Tab
 *        reaches a top bar control, a play button or a knob without a visible 2px focus ring] (#12554)
 */
import { expect, test, type Page } from '@playwright/test';

import { waitForPerformanceIpc } from './support/performance-ready';
import { applySkin, restoreThemeAfterEach, type Appearance } from './support/skin-prefs';
import {
	assertFocusAndSelectorRingsDistinguishable,
	readFocusSelectorCoexistence,
	syncSelectorRingToNodeId
} from './support/selector-focus-ring';

type Stop = { target: string | null; outlineStyle: string; outlineWidth: string };

/** A disabled play button is not a tab stop, so load a fixture track first. */
async function loadDeckOne(page: Page): Promise<void> {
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

const TARGETS: Record<string, string> = {
	topbar: '.rb-topbar *',
	play: '[data-testid^="play-deck-"]',
	knob: '.knob',
	crossfader: '.xfader',
	row: '[data-testid="track-row"]'
};

test('Tab shows a 2px focus ring on the top bar, play, knob, crossfader and a library row', async ({
	page
}) => {
	test.setTimeout(240_000); // up to 600 Tab presses across the whole /performance tab order
	await page.goto('/performance');
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);
	await loadDeckOne(page);
	await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());

	const seen: Record<string, Stop> = {};
	for (let i = 0; i < 600 && Object.keys(seen).length < Object.keys(TARGETS).length; i++) {
		await page.keyboard.press('Tab');
		const stop = await page.evaluate((targets) => {
			const el = document.activeElement as HTMLElement | null;
			if (!el || el === document.body) return null;
			const target = Object.keys(targets).find((k) => el.matches(targets[k])) ?? null;
			const cs = getComputedStyle(el);
			return { target, outlineStyle: cs.outlineStyle, outlineWidth: cs.outlineWidth };
		}, TARGETS);
		if (stop?.target && !seen[stop.target]) seen[stop.target] = stop;
	}

	for (const name of Object.keys(TARGETS)) {
		const stop = seen[name];
		expect(stop, `Tab never reached ${name}; reached ${Object.keys(seen).join(', ')}`).toBeTruthy();
		expect(stop.outlineStyle, `${name} has no visible focus ring`).not.toBe('none');
		expect(parseFloat(stop.outlineWidth), `${name} ring under 2px`).toBeGreaterThanOrEqual(2);
	}
});

test('[if] Tab focuses a selector-registered knob and the live selector is active [then] a later Tab moves DOM focus while both rings stay distinct, [else stop]', async ({
	page
}) => {
	test.setTimeout(240_000);
	await page.goto('/performance');
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);
	await loadDeckOne(page);
	await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());

	let knobSelNodeId: string | null = null;
	for (let i = 0; i < 600; i++) {
		await page.keyboard.press('Tab');
		const hit = await page.evaluate(() => {
			const el = document.activeElement as HTMLElement | null;
			if (el === null || !el.matches('.knob')) return null;
			return el.closest('[data-sel-node]')?.getAttribute('data-sel-node') ?? null;
		});
		if (hit !== null) {
			knobSelNodeId = hit;
			break;
		}
	}
	expect(knobSelNodeId, 'Tab never reached a selector-registered knob').toBeTruthy();

	await syncSelectorRingToNodeId(page, knobSelNodeId as string);
	await expect(page.getByTestId('selector-ring')).toBeVisible();

	const snapshot = await readFocusSelectorCoexistence(page);
	assertFocusAndSelectorRingsDistinguishable(snapshot, 'tabbed knob');

	const liveSelection = await page.evaluate(() => {
		const keyboard = window.__odjKeyboard;
		if (keyboard === undefined) throw new Error('__odjKeyboard is not installed');
		const result = keyboard.run('selector.move.right');
		if (!result.ok) throw new Error(`live selector command refused: ${result.refusal}`);
		const selectedId = keyboard.selector().selectedId;
		if (selectedId === null) throw new Error('live selector command did not select a node');
		return { result, selectedId };
	});
	await expect(page.getByTestId('selector-ring')).toHaveCount(1);
	await expect(page.getByTestId('selector-ring')).toBeVisible();
	expect(liveSelection.result.selected).toBe(liveSelection.selectedId);
	expect(liveSelection.selectedId).not.toBe(knobSelNodeId);
	const activeSelectionSnapshot = await readFocusSelectorCoexistence(page);
	assertFocusAndSelectorRingsDistinguishable(
		activeSelectionSnapshot,
		'live selector with knob focused'
	);

	const previousFocus = await page.evaluateHandle(() => document.activeElement);
	await page.keyboard.press('Tab');
	try {
		const tabbedFocus = await page.evaluate((previous) => {
			const active = document.activeElement;
			return {
				changed: active !== previous,
				isRealControl: active instanceof HTMLElement && active !== document.body,
				previousFocusVisible: previous instanceof HTMLElement && previous.matches(':focus-visible')
			};
		}, previousFocus);
		expect(tabbedFocus.changed, 'Tab did not move DOM focus').toBe(true);
		expect(tabbedFocus.isRealControl, 'Tab did not reach a real control').toBe(true);
		expect(tabbedFocus.previousFocusVisible, 'the previous control kept :focus-visible').toBe(
			false
		);
	} finally {
		await previousFocus.dispose();
	}

	const afterTabSelection = await page.evaluate(() => {
		const keyboard = window.__odjKeyboard;
		if (keyboard === undefined) throw new Error('__odjKeyboard is not installed');
		return keyboard.selector().selectedId;
	});
	expect(afterTabSelection).toBe(liveSelection.selectedId);
	await expect(page.getByTestId('selector-ring')).toHaveCount(1);
	await expect(page.getByTestId('selector-ring')).toBeVisible();
	const focusedSelNode = await page.evaluate(
		() => document.activeElement?.closest('[data-sel-node]')?.getAttribute('data-sel-node') ?? null
	);
	expect(focusedSelNode).not.toBe(liveSelection.selectedId);
	const afterTabSnapshot = await readFocusSelectorCoexistence(page);
	assertFocusAndSelectorRingsDistinguishable(afterTabSnapshot, 'Tab with live selector active');
	expect(afterTabSnapshot.focus?.outlineColor).not.toMatch(/^(transparent|rgba\(.*\s*0\))$/);
});

test('[if] a mouse click focuses a selector-registered knob [then] no focus-visible ring shows but the selector ring stays, [else stop]', async ({
	page
}) => {
	await page.goto('/performance');
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	const knob = page.locator('.knob').first();
	await knob.click();

	const selNodeId = await page.evaluate(() => {
		const el = document.activeElement as HTMLElement;
		return el.closest('[data-sel-node]')?.getAttribute('data-sel-node') ?? null;
	});
	expect(selNodeId, 'clicked knob sits under a selector node').toBeTruthy();
	await syncSelectorRingToNodeId(page, selNodeId as string);
	await expect(page.getByTestId('selector-ring')).toBeVisible();

	const snapshot = await readFocusSelectorCoexistence(page);
	expect(snapshot.focus?.focusVisible).toBe(false);
	expect(snapshot.focus?.outlineStyle).toBe('none');
	expect(snapshot.selectorRing).not.toBeNull();
});

test('a mouse click on a knob does not show the keyboard focus ring', async ({ page }) => {
	await page.goto('/performance');
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	const knob = page.locator('.knob').first();
	await knob.click();
	const state = await page.evaluate(() => {
		const el = document.activeElement as HTMLElement;
		return {
			focusVisible: el.matches(':focus-visible'),
			outlineStyle: getComputedStyle(el).outlineStyle
		};
	});
	expect(state.focusVisible).toBe(false);
	expect(state.outlineStyle).toBe('none');
});

/** Every shipped skin on the dark theme, then the default skin on the light theme. */
const APPEARANCES: Appearance[] = [
	'default',
	'mono-dev',
	'light',
	'green-room',
	'practice-ddj-flx4',
	'theme-light'
];
const APPEARANCE_TARGETS = ['topbar', 'play', 'knob'] as const;

type AppearanceStop = Stop & { focusVisible: boolean; outlineColor: string };

restoreThemeAfterEach();

for (const appearance of APPEARANCES) {
	test(`#12554: Tab shows a visible 2px focus ring in the ${appearance} appearance`, async ({
		page
	}) => {
		test.setTimeout(240_000);
		await page.goto('/performance');
		await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({
			timeout: 30_000
		});
		await waitForPerformanceIpc(page);
		await applySkin(page, appearance);
		await loadDeckOne(page);
		await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());

		const seen: Partial<Record<string, AppearanceStop>> = {};
		for (let i = 0; i < 600 && APPEARANCE_TARGETS.some((t) => !seen[t]); i++) {
			await page.keyboard.press('Tab');
			const stop = await page.evaluate((targets) => {
				const el = document.activeElement as HTMLElement | null;
				if (!el || el === document.body) return null;
				const target = Object.keys(targets).find((k) => el.matches(targets[k])) ?? null;
				const cs = getComputedStyle(el);
				return {
					target,
					outlineStyle: cs.outlineStyle,
					outlineWidth: cs.outlineWidth,
					outlineColor: cs.outlineColor,
					focusVisible: el.matches(':focus-visible')
				};
			}, TARGETS);
			if (stop?.target && !seen[stop.target]) seen[stop.target] = stop;
		}

		for (const name of APPEARANCE_TARGETS) {
			const stop = seen[name];
			expect(stop, `${appearance}: Tab never reached ${name}`).toBeTruthy();
			expect(stop!.focusVisible, `${appearance}: ${name} is not :focus-visible`).toBe(true);
			expect(stop!.outlineStyle, `${appearance}: ${name} has no focus ring`).not.toBe('none');
			expect(
				parseFloat(stop!.outlineWidth),
				`${appearance}: ${name} ring under 2px`
			).toBeGreaterThanOrEqual(2);
			expect(stop!.outlineColor, `${appearance}: ${name} ring is transparent`).not.toMatch(
				/^(transparent|rgba\(.*,\s*0\))$/
			);
		}
	});
}
