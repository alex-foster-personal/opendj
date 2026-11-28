/**
 * LIGHT-74 (#9909): the /lighting stage visualiser in replay mode changes its look at a
 * section boundary.
 *
 * The fixture is `opendj lighting render sample-show-plan --patch club --from-s 28 --to-s 36
 * --fps 10 --seed 1` over tests/lighting/fixtures/track_profile_sample.json (120 BPM, a downbeat
 * every 2 s, the buildup-to-drop boundary at bar 17) with the four-par "club" patch that
 * tests/lighting/test_offline_render.py builds. Replay time 0 is the first frame (28 s).
 *
 * Acceptance:
 * - [if] the spec runs [then] it passes and asserts a colour change within one beat of bar 17
 *   [else stop]
 */
import { expect, test, type Page } from '@playwright/test';
import { fileURLToPath } from 'node:url';

const FIXTURE = fileURLToPath(new URL('./fixtures/lighting-frames-boundary.json', import.meta.url));
const REPLAY_START_S = 28;
const BEAT_S = 0.5;
/** Bar 17's downbeat in track time: downbeats_s[16] of the sample profile. */
const BAR_17_S = 32;

async function signatureAt(page: Page, trackS: number): Promise<string> {
	// A range input normalises its value ("3.00" reads back "3"), so pass the shortest form.
	const elapsed = String(Number((trackS - REPLAY_START_S).toFixed(2)));
	await page.getByLabel('Replay position (seconds)').fill(elapsed);
	const stage = page.getByTestId('lighting-stage');
	await expect(stage).toHaveAttribute('data-stage-signature', /=/);
	return (await stage.getAttribute('data-stage-signature')) ?? '';
}

test('[if] the replayed show crosses bar 17 [then] the fixture colours change within one beat of it, [else stop].', async ({
	page
}) => {
	await page.goto('/lighting');
	await page.getByTestId('lighting-replay-file').setInputFiles(FIXTURE);
	await expect(page.getByLabel('Replay position (seconds)')).toBeVisible();
	const toggle = page.getByRole('button', { name: /^(Play|Pause)$/ });
	if ((await toggle.textContent())?.trim() === 'Pause') await toggle.click();
	await expect(toggle).toHaveText('Play');

	const before = await signatureAt(page, BAR_17_S - 2 * BEAT_S);
	const after = await signatureAt(page, BAR_17_S + 2 * BEAT_S);
	expect(after, 'the look after bar 17 is the look before it').not.toBe(before);

	// Walk forward in tenths from two beats before bar 17; the first new look is the change.
	let changedAtS: number | null = null;
	for (
		let tenths = (BAR_17_S - 2 * BEAT_S) * 10;
		tenths <= (BAR_17_S + 2 * BEAT_S) * 10;
		tenths++
	) {
		if ((await signatureAt(page, tenths / 10)) !== before) {
			changedAtS = tenths / 10;
			break;
		}
	}
	expect(changedAtS, 'the look never changed around bar 17').not.toBeNull();
	expect(Math.abs(changedAtS! - BAR_17_S)).toBeLessThanOrEqual(BEAT_S);
});

test('[if] lighting overrides are absent [then] unrelated shell actions stay quiet and usable, [else stop].', async ({
	page
}) => {
	await page.setViewportSize({ width: 1280, height: 800 });
	const overrideResponses: number[] = [];
	page.on('response', (response) => {
		if (response.url().endsWith('/api/v1/lighting/overrides'))
			overrideResponses.push(response.status());
	});

	await page.goto('/lighting', { waitUntil: 'domcontentloaded' });
	const overrides = page.getByRole('region', { name: 'Lighting overrides' });
	await expect(
		overrides.getByText('Lighting overrides are not available in this build.')
	).toBeVisible({ timeout: 15_000 });
	await expect.poll(() => overrideResponses.length).toBe(1);
	expect(overrideResponses).toEqual([404]);
	await expect(overrides.getByRole('alert')).toHaveCount(0);

	const assertQuiet = async () => {
		await expect(
			page.locator('[role="alert"]:visible').filter({ hasText: 'Lighting overrides unavailable' })
		).toHaveCount(0);
		await expect(page.getByText('Lighting overrides unavailable', { exact: false })).toHaveCount(0);
	};

	const setNotes = page.getByRole('button', { name: 'Show set notes' });
	await setNotes.click();
	await expect(page.getByTestId('set-notes-pad')).toBeVisible();
	await assertQuiet();
	await page.getByRole('button', { name: 'Hide set notes' }).click();
	await expect(page.getByTestId('set-notes-pad')).toBeHidden();
	await assertQuiet();

	const pin = page.locator('.fb-dock .fb-shell-pin');
	await expect(pin).toBeVisible({ timeout: 15_000 });
	await pin.click();
	await expect(pin).toHaveAttribute('aria-pressed', 'true');
	await assertQuiet();
	await page.keyboard.press('Escape');
	await expect(pin).toHaveAttribute('aria-pressed', 'false');
	await assertQuiet();

	const buildIdentity = page.locator('.build-identity button.summary');
	await buildIdentity.click();
	await expect(page.locator('.build-identity .detail-wrap')).toBeVisible();
	await assertQuiet();
	await buildIdentity.click();
	await expect(page.locator('.build-identity .detail-wrap')).toBeHidden();
	await assertQuiet();

	const support = page.getByRole('button', { name: 'Open support and feedback' });
	await support.click();
	await expect(page.getByRole('dialog', { name: 'Support and feedback' })).toBeVisible();
	await assertQuiet();
	await page.getByRole('button', { name: 'Close support panel' }).click();
	await expect(page.getByRole('dialog', { name: 'Support and feedback' })).toHaveCount(0);
	await assertQuiet();

	await page.waitForTimeout(1_600);
	expect(
		overrideResponses.length,
		'missing optional overrides must not poll after the first 404'
	).toBe(1);
});
