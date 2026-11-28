/**
 * LIBUX-44 / issue #12593: compatible-key cells paint a four-sided ring above the
 * row separator in default and mono-dev skins.
 *
 * Acceptance:
 *   [if] a compatible key cell is highlighted in the default skin [then ⛔️]
 *   [if] a compatible key cell is highlighted in mono-dev [then ⛔️]
 *   [if] a highlighted row meets a row separator [then ⛔️]
 *   [if] a non-compatible key cell renders [then ⛔️]
 */
// requirement: KEYCELLBORDER-16418, LIBUX-44
import assert from 'node:assert/strict';
import { expect, test, type Locator, type Page } from '@playwright/test';

import { applySkin, restoreThemeAfterEach } from './support/skin-prefs';
import { waitForPerformanceIpc } from './support/performance-ready';

const MONO_DEV_RING_RGB = 'rgb(244, 244, 244)';

type RingProbe = {
	content: string;
	borderTopWidth: number;
	borderRightWidth: number;
	borderBottomWidth: number;
	borderLeftWidth: number;
	borderTopColor: string;
	borderRightColor: string;
	borderBottomColor: string;
	borderLeftColor: string;
	bottom: number;
	height: number;
	cellHeight: number;
};

async function probeKeyRing(cell: Locator): Promise<RingProbe> {
	return cell.evaluate((el) => {
		const cellHeight = el.getBoundingClientRect().height;
		const cs = getComputedStyle(el, '::after');
		const px = (v: string) => Number.parseFloat(v) || 0;
		return {
			content: cs.content,
			borderTopWidth: px(cs.borderTopWidth),
			borderRightWidth: px(cs.borderRightWidth),
			borderBottomWidth: px(cs.borderBottomWidth),
			borderLeftWidth: px(cs.borderLeftWidth),
			borderTopColor: cs.borderTopColor,
			borderRightColor: cs.borderRightColor,
			borderBottomColor: cs.borderBottomColor,
			borderLeftColor: cs.borderLeftColor,
			bottom: px(cs.bottom),
			height: px(cs.height),
			cellHeight
		};
	});
}

function assertFourSidedRing(probe: RingProbe, skin: 'default' | 'mono-dev'): void {
	expect(probe.content, `${skin}: ring pseudo-element is generated`).not.toBe('none');
	for (const side of [
		'borderTopWidth',
		'borderRightWidth',
		'borderBottomWidth',
		'borderLeftWidth'
	] as const) {
		expect(probe[side], `${skin}: ${side}`).toBe(1);
	}
	expect(probe.bottom, `${skin}: ring clears the row separator`).toBeGreaterThanOrEqual(1);
	expect(probe.height, `${skin}: ring height sits above the 1px separator`).toBeLessThanOrEqual(
		probe.cellHeight - 1 + 0.5
	);
	const colors = [
		probe.borderTopColor,
		probe.borderRightColor,
		probe.borderBottomColor,
		probe.borderLeftColor
	];
	for (const color of colors) {
		expect(color, `${skin}: border color is painted`).not.toBe('rgba(0, 0, 0, 0)');
	}
	if (skin === 'mono-dev') {
		for (const color of colors) {
			expect(color, 'mono-dev ring uses the neutral compat token').toBe(MONO_DEV_RING_RGB);
		}
	} else {
		for (const color of colors) {
			expect(color, 'default skin keeps the master-key hue, not mono-dev gray').not.toBe(
				MONO_DEV_RING_RGB
			);
		}
	}
}

async function prepareMasterLibrary(page: Page): Promise<{
	compatCell: Locator;
	nonCompatCell: Locator;
}> {
	await page.setViewportSize({ width: 1280, height: 1003 });
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	await page.evaluate(async () => {
		await window.musicDjToolsPerformance!.dispatch({
			type: 'browser_select_playlist',
			playlist_id: 'all'
		});
	});
	const rows = page.locator('[data-testid="track-row"]');
	await expect(rows.first()).toBeVisible({ timeout: 30_000 });

	const masterPick = await page.evaluate(() => {
		for (const row of document.querySelectorAll('[data-testid="track-row"]')) {
			const key = row.getAttribute('data-canonical-camelot-key');
			const stableId = row.getAttribute('data-stable-id');
			if (
				key !== null &&
				key !== '' &&
				stableId !== null &&
				stableId !== '' &&
				/^(?:1[0-2]|[1-9])[AB]$/.test(key)
			) {
				return { stableId, key };
			}
		}
		return null;
	});
	assert.ok(masterPick, 'fixture library needs at least one row with a Camelot key');

	await page.evaluate(async (stableId) => {
		await window.musicDjToolsPerformance!.dispatch({ type: 'load', deck: 1, stable_id: stableId });
		await window.musicDjToolsPerformance!.dispatch({ type: 'master', deck: 1 });
	}, masterPick.stableId);
	await expect(page.locator('section.rb-deck[data-deck="1"]')).toContainText('webkit-fixture', {
		timeout: 30_000
	});

	const compatCell = page.locator('td.c-key.key-compat').first();
	await expect(
		compatCell,
		`no compatible key cell after master ${masterPick.key}; fixture library is too sparse`
	).toBeVisible({ timeout: 15_000 });

	const nonCompatCell = page.locator('td.c-key:not(.key-compat)').first();
	await expect(
		nonCompatCell,
		'fixture library needs a non-compatible key cell control'
	).toBeVisible();

	return { compatCell, nonCompatCell };
}

restoreThemeAfterEach();

test('[if] a default-skin compatible key cell highlights [then] four ring edges paint, [else stop].', async ({
	page
}) => {
	const { compatCell, nonCompatCell } = await prepareMasterLibrary(page);
	assertFourSidedRing(await probeKeyRing(compatCell), 'default');

	const nonCompat = await probeKeyRing(nonCompatCell);
	const noRing =
		nonCompat.content === 'none' ||
		(nonCompat.borderTopWidth === 0 &&
			nonCompat.borderRightWidth === 0 &&
			nonCompat.borderBottomWidth === 0 &&
			nonCompat.borderLeftWidth === 0);
	expect(noRing, 'non-compatible key cell must not paint the compat ring').toBe(true);
});

test('[if] a mono-dev compatible key cell highlights [then] four neutral ring edges paint, [else stop].', async ({
	page
}) => {
	const { compatCell, nonCompatCell } = await prepareMasterLibrary(page);
	await applySkin(page, 'mono-dev');
	assertFourSidedRing(await probeKeyRing(compatCell), 'mono-dev');

	const nonCompat = await probeKeyRing(nonCompatCell);
	const noRing =
		nonCompat.content === 'none' ||
		(nonCompat.borderTopWidth === 0 &&
			nonCompat.borderRightWidth === 0 &&
			nonCompat.borderBottomWidth === 0 &&
			nonCompat.borderLeftWidth === 0);
	expect(noRing, 'mono-dev non-compatible key cell must not paint the compat ring').toBe(true);
});
