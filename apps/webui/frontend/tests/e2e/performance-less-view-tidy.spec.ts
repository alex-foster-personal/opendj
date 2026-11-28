/**
 * requirement: LESSV-01, LESSV-02, LESSV-05
 *
 * the maintainer, Tue 6 Oct 2026, on the LESS (2-deck) view:
 * - "The deck heights should be the same as for MORE. Only the central mixer
 *   needs re-arranging to keep it all fitting vertically." (LESSV-01)
 * - hide the less important feature buttons in LESS (LESSV-02), and the
 *   playlist Set name / Set bar behind MORE (LESSV-05).
 *
 * Hidden is not removed: every hidden control stays mounted, MORE shows it
 * again, and the API routes and commands behind it keep working while it is
 * hidden, so an agent loses nothing.
 *
 * Regression lines:
 * - if deck 1 is a different height in LESS than in MORE at 800, 900 or 1080px tall then broken
 * - if any mixer control in LESS extends past the visible mixer panel then broken
 * - if a LESS-hidden control is unmounted rather than hidden, or MORE does not show it again, then broken
 * - if a route behind a LESS-hidden control stops answering while it is hidden then broken
 */
import { expect, test, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { FIXTURE_MANIFEST_PATH } from './playwright.performance.config';

type Manifest = { populated_playlist_id: string; tracks: { stable_id: string }[] };

function manifest(): Manifest {
	return JSON.parse(readFileSync(FIXTURE_MANIFEST_PATH, 'utf8')) as Manifest;
}

async function setLayout(page: Page, mode: 'MORE' | 'LESS'): Promise<void> {
	await page.locator('.deck-layout-toggle').getByRole('button', { name: mode, exact: true }).click();
	if (mode === 'LESS') {
		await expect(page.locator('.perf-root')).toHaveClass(/deck-layout-less/);
		await expect
			.poll(async () => (await page.locator(".rb-deck[data-deck='3']").boundingBox())?.height ?? -1)
			.toBeLessThanOrEqual(0.5);
	} else {
		await expect(page.locator('.perf-root')).not.toHaveClass(/deck-layout-less/);
		await expect
			.poll(async () => (await page.locator(".rb-deck[data-deck='3']").boundingBox())?.height ?? -1)
			.toBeGreaterThan(200);
	}
}

/** Open the library pencil menu (LIBUX-49) if it is shut. */
async function openEditMenu(page: Page): Promise<void> {
	const pencil = page.getByTestId('library-edit-menu');
	if ((await pencil.getAttribute('aria-expanded')) !== 'true') await pencil.click();
	await expect(pencil).toHaveAttribute('aria-expanded', 'true');
}

async function deckOneHeight(page: Page): Promise<number> {
	const box = await page.locator(".rb-deck[data-deck='1']").boundingBox();
	if (box === null) throw new Error('deck 1 has no box');
	return box.height;
}

/** The worst overshoot of any visible mixer control past the mixer's bottom edge. */
async function mixerOvershootPx(page: Page): Promise<{ px: number; who: string }> {
	return page.evaluate(() => {
		const mixer = document.querySelector('.rb-mixer');
		if (mixer === null) throw new Error('no .rb-mixer');
		const bottom = mixer.getBoundingClientRect().bottom;
		let worst = { px: -Infinity, who: '' };
		for (const el of mixer.querySelectorAll(
			'.strip-slot:not(.collapsed) *, .lower *, .deck-layout-toggle *'
		)) {
			const r = el.getBoundingClientRect();
			if (r.width === 0 || r.height === 0) continue;
			if (r.bottom - bottom > worst.px) worst = { px: r.bottom - bottom, who: el.className.toString() };
		}
		return worst;
	});
}

test('LESS keeps deck 1 the same height as MORE, and the whole mixer fits', async ({ page }) => {
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/performance?muted=1');
	await page.waitForSelector('.rb-mixer');
	for (const viewport of [
		{ width: 1280, height: 800 },
		{ width: 1280, height: 900 },
		{ width: 1440, height: 900 },
		{ width: 1920, height: 1080 }
	]) {
		await page.setViewportSize(viewport);
		await setLayout(page, 'MORE');
		const more = await deckOneHeight(page);
		await setLayout(page, 'LESS');
		const less = await deckOneHeight(page);
		const label = `${viewport.width}x${viewport.height}`;
		expect(more, `${label}: MORE deck 1 must be a real deck`).toBeGreaterThanOrEqual(247);
		expect(Math.abs(less - more), `${label}: LESS deck 1 ${less}px vs MORE ${more}px`).toBeLessThanOrEqual(0.5);
		const overshoot = await mixerOvershootPx(page);
		expect(
			overshoot.px,
			`${label}: ${overshoot.who} ends ${overshoot.px}px past the LESS mixer panel`
		).toBeLessThanOrEqual(0);
	}
});

test('LESS hides the less important controls without unmounting them, and MORE shows them again', async ({
	page
}) => {
	// 1920 wide so no width tier (TopBar.svelte) evicts anything in MORE.
	await page.setViewportSize({ width: 1920, height: 1080 });
	// The first-run enrichment card floats over the library's bottom right and
	// would take the click meant for the pencil menu.
	await page.addInitScript(() => sessionStorage.setItem('odj.enrich-card.hidden', '1'));
	await page.goto('/performance?muted=1');
	await page.waitForSelector('.rb-mixer');
	await page.getByTestId('playlist-row').filter({ hasText: 'E2E Fixture Set' }).click();
	await expect(page.getByTestId('playlist-set-tabs')).toBeAttached();

	const hidden = [
		['voice command', page.locator('input[aria-label="text command entry"]')],
		['LINK', page.locator('.link-btn')],
		// PAD left this list with TOPVIEW-04: it is a live pad-bank toggle now and LESS keeps it.
		['FX (unfinished)', page.locator('button[aria-label="FX panel"]')],
		// CSS, not role, locators: a role query skips display:none, and MOUNTED is the point.
		['Find & Replace', page.locator('[data-testid="library-edit-menu-list"] > button', { hasText: 'Find & Replace' })],
		['Bulk Edit', page.locator('[data-testid="library-edit-menu-list"] > button', { hasText: 'Bulk Edit' })],
		['Set bar', page.getByTestId('playlist-set-tabs')]
		// R and M left the strips for the Levels modal (MIXUX-15653), in both views.
	] as const;
	await expect(page.locator('.rb-mixer button[aria-label="meter red anchor channel 1"]')).toHaveCount(0);

	// Find & Replace and Bulk Edit live in the library pencil menu (LIBUX-49), so
	// the menu is opened in each view before they are judged.
	await setLayout(page, 'MORE');
	await openEditMenu(page);
	for (const [name, locator] of hidden) {
		await expect(locator, `${name} must be visible in MORE`).toBeVisible();
	}
	await setLayout(page, 'LESS');
	await openEditMenu(page);
	for (const [name, locator] of hidden) {
		await expect(locator, `${name} must be hidden in LESS`).toBeHidden();
		await expect(locator, `${name} must stay MOUNTED in LESS (hidden, not removed)`).toHaveCount(1);
	}
	// Kept on purpose: the real 2-deck toggle and MyTags. MyTags showing also proves
	// the menu is open, so its two siblings are hidden by LESS, not by a shut menu.
	await expect(page.getByRole('button', { name: '2 deck view' })).toBeVisible();
	await expect(page.getByRole('menuitem', { name: 'MyTags', exact: true })).toBeVisible();
	await setLayout(page, 'MORE');
	await openEditMenu(page);
	for (const [name, locator] of hidden) {
		await expect(locator, `${name} must come back in MORE`).toBeVisible();
	}

	// LYR-12: Stage lives in the LYR hover menu now. LESS hides its row there;
	// MORE shows it. The menu itself (LYR's explainer) opens in both.
	const lyr = page.locator('button.topbar-slot-lyr');
	const stage = page.getByTestId('lyr-menu-stage');
	await setLayout(page, 'LESS');
	await lyr.hover();
	await expect(page.getByTestId('lyr-menu')).toBeVisible();
	await expect(stage, 'Stage must be hidden in LESS').toBeHidden();
	await expect(stage, 'Stage must stay MOUNTED in the LESS menu').toHaveCount(1);
	await page.mouse.move(0, 400);
	await setLayout(page, 'MORE');
	await lyr.hover();
	await expect(stage, 'Stage must come back in MORE').toBeVisible();
});

test('the routes behind LESS-hidden controls keep working while they are hidden', async ({ page }) => {
	const { populated_playlist_id: playlistId, tracks } = manifest();
	const stableId = tracks[0].stable_id;
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/performance?muted=1');
	await page.waitForSelector('.rb-mixer');
	await setLayout(page, 'LESS');
	await expect(page.locator('input[aria-label="text command entry"]')).toBeHidden();

	// Voice command entry -> POST /api/v1/voice/probe.
	const probe = await page.request.post('/api/v1/voice/probe', { data: { text: 'load next track' } });
	expect(probe.status(), await probe.text()).toBe(200);

	// Find & Replace -> preview; Bulk Edit -> a no-op write with the preview's etag.
	const preview = await page.request.post('/api/v1/find-replace/preview', {
		data: { stable_ids: [stableId], field: 'comments', find: 'lessv-never-matches', replace: 'x' }
	});
	expect(preview.status(), await preview.text()).toBe(200);
	const row = ((await preview.json()) as { results: { etag: string; current_value: string | null }[] })
		.results[0];
	const bulk = await page.request.patch('/api/v1/bulk-edit', {
		data: { stable_ids: [stableId], expected_etags: { [stableId]: row.etag }, comments: row.current_value ?? '' }
	});
	expect(bulk.status(), await bulk.text()).toBe(200);

	// Set name / Set bar -> create then list a set on the playlist.
	const name = `lessv-${Date.now()}`;
	const created = await page.request.post(`/api/v1/playlists/${playlistId}/sets`, { data: { name } });
	expect(created.status(), await created.text()).toBeLessThan(300);
	const listed = await page.request.get(`/api/v1/playlists/${playlistId}/sets`);
	expect(listed.status()).toBe(200);
	expect(((await listed.json()) as { sets: { name: string }[] }).sets.map((s) => s.name)).toContain(name);
});

// CORE review of #5584 (Tue 6 Oct 2026): in the mixer's crossfader row the
// "magic crossfader" label was clipped under its own chevron and read as
// running into the crossfader. Both skins, both views, the two common windows.
test('the crossfade curve label is never clipped and never touches the crossfader', async ({ page }) => {
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.goto('/performance?muted=1');
	await page.waitForSelector('.rb-mixer');
	for (const skin of ['default', 'mono-dev']) {
		for (let i = 0; i < 4; i++) {
			if ((await page.locator('[data-skin-current]').getAttribute('data-skin-current')) === skin) break;
			await page.locator('[data-skin-current]').click();
		}
		await expect(page.locator('[data-skin-current]')).toHaveAttribute('data-skin-current', skin);
		for (const mode of ['MORE', 'LESS'] as const) {
			await setLayout(page, mode);
			for (const viewport of [
				{ width: 1440, height: 900 },
				{ width: 1280, height: 800 }
			]) {
				await page.setViewportSize(viewport);
				const m = await page.evaluate(() => {
					const select = document.querySelector('.rb-mixer select.xf-curve') as HTMLSelectElement;
					const fader = document.querySelector('.rb-mixer .xfader') as HTMLElement;
					if (select === null || fader === null) throw new Error('crossfader row not mounted');
					const probe = select.cloneNode(true) as HTMLSelectElement;
					probe.style.maxWidth = 'none';
					probe.style.position = 'absolute';
					probe.style.visibility = 'hidden';
					select.parentElement!.appendChild(probe);
					const intrinsic = probe.getBoundingClientRect().width;
					probe.remove();
					const thumb = fader.querySelector('.thumb-visual')?.getBoundingClientRect() ?? null;
					return {
						rendered: select.getBoundingClientRect().width,
						intrinsic,
						selectRight: select.getBoundingClientRect().right,
						faderLeft: fader.getBoundingClientRect().left,
						thumbLeft: thumb?.left ?? Infinity
					};
				});
				const label = `${skin} ${mode} ${viewport.width}x${viewport.height}`;
				expect(m.rendered, `${label}: label clipped (${m.rendered}px of ${m.intrinsic}px)`).toBeGreaterThanOrEqual(
					m.intrinsic - 0.5
				);
				expect(m.selectRight, `${label}: label overlaps the crossfader`).toBeLessThanOrEqual(m.faderLeft);
				expect(m.selectRight, `${label}: label touches the crossfader handle`).toBeLessThan(m.thumbLeft);
			}
		}
	}
});
