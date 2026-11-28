/**
 * OJ-SKILLS editor on the real page: the skill list rail, autosave, a failed save, the layout
 * when the editor opens either way, and the sheet's size and place.
 *
 * [if] the rail is visible before the pointer reaches the left edge, or stays hidden after it does [then ⛔]
 * [if] a typed edit is not saved, or a reload does not show it, or an open with no edit writes [then ⛔]
 * [if] a failed save shows "Saved" [then ⛔]
 * [if] opening the editor (pop-out or sheet) moves any deck or waveform box by more than 1 px [then ⛔]
 * [if] a corner drag does not resize the sheet, or a reopen loses the size [then ⛔]
 *
 * Skills are seeded and removed through the engine's own routes, never as files.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

import { spendBootLanding } from './support/boot-landing';

test.setTimeout(120_000);

const SKILLS = '/api/v1/assistant/skills';
const LINKED = 'e2e-skill-pick-by-energy';
const MAIN = 'e2e-skill-build-a-set';
const MAIN_BODY = `1. Read the plan with \`plan_read\`.\n2. Pick an opener, see [[${LINKED}]].\n3. Save the order with \`plan_write\`.`;

async function seed(request: APIRequestContext): Promise<void> {
	for (const [name, description, body] of [
		[
			LINKED,
			'Use when choosing the next track by energy.',
			'1. List tracks within 3 bpm.\n2. Pick one a step up.\n3. Say why.'
		],
		[MAIN, 'Use when the DJ asks for a set.', MAIN_BODY]
	]) {
		const answer = await request.put(`${SKILLS}/${name}`, { data: { description, body } });
		expect(answer.ok(), `seed ${name}: ${answer.status()}`).toBe(true);
	}
}

test.beforeEach(async ({ page, request }) => {
	await spendBootLanding(page);
	await seed(request);
});

test.afterEach(async ({ request }) => {
	for (const name of [MAIN, LINKED]) await request.delete(`${SKILLS}/${name}`);
});

async function openEditor(page: Page, name: string): Promise<void> {
	await page.goto(`/oj/skills?name=${name}`);
	await expect(page.getByTestId('skills-body')).toHaveValue(/./, { timeout: 30_000 });
}

const rail = (page: Page) => page.getByTestId('skills-editor').getAttribute('data-rail');

test('the skill list rail shows only at the left edge, and lists the uses branch', async ({
	page
}) => {
	await openEditor(page, MAIN);
	await page.mouse.move(700, 400);
	expect(await rail(page)).toBe('hidden');
	await page.mouse.move(13, 400);
	expect(await rail(page)).toBe('hidden');
	await page.mouse.move(6, 400);
	await expect.poll(() => rail(page)).toBe('shown');
	await page.mouse.move(700, 400);
	await expect.poll(() => rail(page)).toBe('hidden');
	await page.keyboard.press('ControlOrMeta+Backslash');
	await expect.poll(() => rail(page)).toBe('shown');
	await page
		.getByRole('treeitem', { name: new RegExp(MAIN) })
		.locator('.twisty')
		.click();
	await page.getByTestId('skills-rail-uses').first().click();
	await expect(page.getByTestId('skills-rail-link')).toHaveText([LINKED]);
});

test('a typed edit autosaves, a reload shows it, and an open with no edit writes nothing', async ({
	page,
	request
}) => {
	const versions = async () =>
		((await (await request.get(`${SKILLS}/${MAIN}/history`)).json()) as unknown[]).length;
	const before = await versions();
	await openEditor(page, MAIN);
	await page.waitForTimeout(1500);
	expect(await versions()).toBe(before);
	await page.getByTestId('skills-body').click();
	await page.keyboard.press('ControlOrMeta+End');
	await page.keyboard.type('\nTyped by the e2e test.');
	await expect(page.getByTestId('skills-saved')).toHaveText('Saved', { timeout: 10_000 });
	const body = ((await (await request.get(`${SKILLS}/${MAIN}`)).json()) as { body: string }).body;
	expect(body).toBe(`${MAIN_BODY}\n4. Typed by the e2e test.`);
	await page.reload();
	await expect(page.getByTestId('skills-body')).toHaveValue(body);
});

test('a failed save never shows "Saved"', async ({ page }) => {
	await openEditor(page, MAIN);
	await page.route(`**${SKILLS}/${MAIN}`, (route) =>
		route.request().method() === 'PUT' ? route.abort('connectionrefused') : route.continue()
	);
	await page.getByTestId('skills-body').click();
	await page.keyboard.type(' unsaved');
	const seen = new Set<string>();
	for (let i = 0; i < 30; i += 1) {
		seen.add(await page.getByTestId('skills-saved').innerText());
		await page.waitForTimeout(100);
	}
	expect([...seen]).not.toContain('Saved');
	await expect(page.getByTestId('skills-saved')).toHaveText(/^Not saved: /);
	await expect(page.getByTestId('skills-retry')).toBeVisible();
});

async function deckBoxes(page: Page): Promise<Record<string, number[]>> {
	return page.evaluate(() => {
		const out: Record<string, number[]> = {};
		for (let d = 1; d <= 4; d += 1)
			for (const label of [`play deck ${d}`, `waveform seek deck ${d}`, `cue deck ${d}`]) {
				const r = document.querySelector(`[aria-label="${label}"]`)?.getBoundingClientRect();
				if (r) out[label] = [r.x, r.y, r.width, r.height];
			}
		return out;
	});
}

function largestMove(a: Record<string, number[]>, b: Record<string, number[]>): number {
	return Math.max(
		0,
		...Object.keys(a).map((k) =>
			Math.max(...a[k].map((v, i) => Math.abs(v - (b[k]?.[i] ?? Infinity))))
		)
	);
}

/** OJ mounts after boot, so the door may be drawn before it opens anything: press until it does. */
async function openOj(page: Page): Promise<void> {
	await expect(async () => {
		if (!(await page.getByTestId('oj-skills').isVisible()))
			await page
				.locator('[aria-label="Open OJ"]:visible, [aria-label="OJ"]:visible')
				.first()
				.click();
		await expect(page.getByTestId('oj-skills')).toBeVisible({ timeout: 3_000 });
	}).toPass({ timeout: 45_000 });
}

test('opening the editor as a pop-out or as the sheet moves no deck or waveform box', async ({
	page
}) => {
	await page.goto('/performance');
	await expect(page.getByLabel('play deck 1')).toBeVisible({ timeout: 60_000 });
	await openOj(page);
	const base = await deckBoxes(page);
	expect(Object.keys(base).length).toBeGreaterThanOrEqual(6);
	const [popup] = await Promise.all([
		page.waitForEvent('popup'),
		page.getByTestId('oj-skills').click()
	]);
	await popup.waitForLoadState();
	expect(new URL(popup.url()).pathname).toBe('/oj/skills');
	expect(largestMove(base, await deckBoxes(page))).toBeLessThanOrEqual(1);
	await popup.close();
	// The desktop shell refuses window.open, so the editor opens as the sheet there.
	await page.evaluate(() => (window.open = () => null));
	await page.getByTestId('oj-skills').click();
	await expect(page.getByTestId('skills-sheet')).toBeVisible();
	expect(largestMove(base, await deckBoxes(page))).toBeLessThanOrEqual(1);
});

test('a corner drag resizes the sheet and a reopen keeps the size', async ({ page }) => {
	await page.goto('/pairings');
	await page.evaluate(() => (window.open = () => null));
	await openOj(page);
	await page.getByTestId('oj-skills').click();
	const sheet = page.getByTestId('skills-sheet');
	await expect(sheet).toBeVisible();
	const viewport = page.viewportSize()!;
	const b0 = (await sheet.boundingBox())!;
	expect(Math.abs(b0.height - viewport.height * 0.8)).toBeLessThanOrEqual(1);
	const corner = (await page.getByTestId('skills-sheet-edge-sw').boundingBox())!;
	await page.mouse.move(corner.x + 6, corner.y + 6);
	await page.mouse.down();
	await page.mouse.move(corner.x + 106, corner.y - 74, { steps: 6 });
	await page.mouse.up();
	const b1 = (await sheet.boundingBox())!;
	expect(Math.round(b1.width)).toBe(Math.round(b0.width) - 100);
	expect(Math.round(b1.height)).toBe(Math.round(b0.height) - 80);
	await page.getByLabel('Close the skills editor').click();
	await page.getByTestId('oj-skills').click();
	await expect(sheet).toBeVisible();
	const b2 = (await sheet.boundingBox())!;
	expect([b2.x, b2.y, b2.width, b2.height].map(Math.round)).toEqual(
		[b1.x, b1.y, b1.width, b1.height].map(Math.round)
	);
});
