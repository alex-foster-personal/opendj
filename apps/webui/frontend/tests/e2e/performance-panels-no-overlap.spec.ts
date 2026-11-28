/**
 * requirement: PERFLAYOUT-16133
 *
 * the maintainer, Wed 18 Nov 2026: "some panels in some situations incorrectly overlap. compatible sometimes has a
 * dark band where some of I think deck panel goes over it's background. And stem mini waveforms can bleed
 * over the mixer columns".
 *
 * Cause: the page reserved 3 stem rows per wave row while the row draws 5, so the waveform stack grew past
 * its grid track over the decks and mixer, and on a short window the fixed root scrolled, pushing the deck
 * row over the library header. Measured here with four decks loaded and stems on, MORE and LESS, mirrored
 * and not, at four window sizes.
 *
 * Regression lines:
 * - if any stem mini waveform box intersects a mixer column box then broken
 * - if the Compatible panel's box is intersected by a deck panel's painted area then broken
 * - if the page root is scrolled, or the deck row reaches into the library row, then broken
 */
import { expect, test, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { FIXTURE_MANIFEST_PATH } from './playwright.performance.config';

type Manifest = { tracks: { stable_id: string }[] };
const PREFS_KEY = 'mdt.rb.ui-prefs.v1';
const SIZES = [
	[1280, 800],
	[1470, 920],
	[1728, 1080],
	[2560, 1400]
] as const;

test.setTimeout(300_000);

async function seedPrefs(page: Page, mirror: boolean): Promise<void> {
	await page.evaluate(
		([key, mirrored]) => {
			const raw = localStorage.getItem(key as string);
			if (raw === null) throw new Error('no ui-prefs blob after first load');
			localStorage.setItem(
				key as string,
				JSON.stringify({
					...JSON.parse(raw),
					show_stems: true,
					start_menu_skip: true,
					deck_left_mirror: mirrored,
					deck_right_mirror: mirrored
				})
			);
		},
		[PREFS_KEY, mirror] as const
	);
	await page.reload();
	await page.waitForSelector('.rb-mixer');
}

async function loadFourDecks(page: Page): Promise<void> {
	const { tracks } = JSON.parse(readFileSync(FIXTURE_MANIFEST_PATH, 'utf8')) as Manifest;
	expect(tracks.length).toBeGreaterThanOrEqual(1);
	for (const deck of [1, 2, 3, 4]) {
		const stableId = tracks[(deck - 1) % tracks.length].stable_id;
		await page.evaluate(
			async (command) => {
				const ipc = window.musicDjToolsPerformance;
				if (ipc === undefined) throw new Error('performance IPC is not installed');
				await ipc.dispatch(command as never);
			},
			{ type: 'load', deck, stable_id: stableId }
		);
	}
	await expect(page.locator('.stem-wave-stack').first()).toBeAttached({ timeout: 20_000 });
}

async function setLayout(page: Page, mode: 'MORE' | 'LESS'): Promise<void> {
	await page
		.locator('.deck-layout-toggle')
		.getByRole('button', { name: mode, exact: true })
		.click();
	if (mode === 'LESS') await expect(page.locator('.perf-root')).toHaveClass(/deck-layout-less/);
	else await expect(page.locator('.perf-root')).not.toHaveClass(/deck-layout-less/);
	await page.waitForTimeout(400);
}

/** Every overlap the owner named, measured from boxes and from what is painted on top. */
async function measureOverlaps(page: Page): Promise<string[]> {
	const chip = page.locator('[aria-label^="Show only tracks compatible"]').first();
	if ((await chip.count()) > 0) {
		await chip.hover();
		await page.waitForTimeout(700);
	}
	return page.evaluate(() => {
		const faults: string[] = [];
		const visible = (el: Element): DOMRect | null => {
			const r = el.getBoundingClientRect();
			const style = getComputedStyle(el);
			return r.width > 1 &&
				r.height > 1 &&
				style.visibility !== 'hidden' &&
				style.display !== 'none'
				? r
				: null;
		};
		const hit = (a: DOMRect, b: DOMRect): boolean =>
			Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5 &&
			Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5;
		const root = document.querySelector('.perf-root');
		if (root === null) return ['no .perf-root'];
		if (root.scrollTop !== 0) faults.push(`page root scrolled ${root.scrollTop}px`);
		const strips = [...document.querySelectorAll('.rb-mixer .strip')]
			.map(visible)
			.filter((r) => r !== null);
		for (const stem of document.querySelectorAll('.stem-wave-row')) {
			const s = visible(stem);
			if (s === null) continue;
			for (const strip of strips)
				if (hit(s, strip)) faults.push(`stem row at y ${Math.round(s.top)} over a mixer column`);
		}
		const deckArea = document.querySelector('.deck-area')?.getBoundingClientRect();
		const library = document
			.querySelector('.rb-browser, [data-testid="browser-panel"]')
			?.getBoundingClientRect();
		if (deckArea && library && library.height > 1 && deckArea.bottom - library.top > 0.5)
			faults.push(
				`deck row reaches ${Math.round(deckArea.bottom - library.top)}px into the library`
			);
		for (const panel of document.querySelectorAll('.compat-filter-panel')) {
			const r = visible(panel);
			if (r === null) continue;
			for (let gx = 0.05; gx < 1; gx += 0.1)
				for (let gy = 0.02; gy < 1; gy += 0.04) {
					const x = r.left + r.width * gx;
					const y = r.top + r.height * gy;
					if (x >= innerWidth || y >= innerHeight) continue;
					const top = document.elementFromPoint(x, y);
					if (top !== null && !panel.contains(top) && top.closest('.rb-deck, .rb-mixer') !== null)
						faults.push(
							`deck or mixer painted over the Compatible panel at ${Math.round(x)},${Math.round(y)}`
						);
				}
		}
		return faults;
	});
}

for (const mirror of [false, true]) {
	test(`no panel overlap with stems on, four decks, ${mirror ? 'mirrored' : 'standard'} decks`, async ({
		page
	}) => {
		await page.setViewportSize({ width: 1280, height: 800 });
		await page.goto('/performance?muted=1');
		await page.waitForSelector('.rb-mixer');
		await seedPrefs(page, mirror);
		await loadFourDecks(page);
		const faults: string[] = [];
		for (const [width, height] of SIZES) {
			await page.setViewportSize({ width, height });
			for (const mode of ['MORE', 'LESS'] as const) {
				await setLayout(page, mode);
				for (const fault of await measureOverlaps(page))
					faults.push(`${width}x${height} ${mode}: ${fault}`);
			}
		}
		expect(faults).toEqual([]);
	});
}
