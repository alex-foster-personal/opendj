/**
 * FX blind A/B page (FXCAL, issue #9776): builds tools/fx-ab from a three-pair
 * manifest (path clips, a mixed pair and recipe clips) with the real CLI, opens
 * the single HTML file and drives it like a rater.
 *
 * Runs under tests/e2e/playwright.fx-ab.config.ts (no dev server).
 *
 * Requirements:
 *
 * - ✔︎ The build embeds every clip; the page requests nothing but file:, data: and blob: URLs.
 * - ✔︎ Each clip draws a waveform; a click 75% across seeks playback there.
 * - ✔︎ a, b and n pick A, B and no difference; picks come back in manifest terms.
 * - ✔︎ On-screen side order matches sideOrder(seed); the ratings JSON and the download have the exact shape.
 * - ✔︎ Published as an Artifact with db + user, ratings persist at ratings/<viewer id>.
 *
 * Acceptance tests:
 *
 * - [if] the page requests any non-file, non-data URL [then ⛔️] the no-external-audio check fails.
 * - [if] a pair's on-screen A is not the side sideOrder(seed) names [then ⛔️] the side-order check fails.
 * - [if] the JSON has a key outside {family, round, rater, seed, answers} or a pick not in manifest terms [then ⛔️] the shape check fails.
 */
import { expect, test, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import {
	pickFromKey,
	sideOrder,
	type Label,
	type Ratings
} from '../../../../../tools/fx-ab/fx-ab-core';

const REPO_ROOT = fileURLToPath(new URL('../../../../../', import.meta.url));
const SCHEMA = join(REPO_ROOT, 'tools/fx-ab/manifest.schema.json');
/** Gives a mix with ids p1..p3 (p1 straight, p2 and p3 swapped), so the test is blind to a page that never swaps. */
const SEED = 12345;
const IDS = ['p1', 'p2', 'p3'];
const SR = 48000;

type Win = {
	__fxab: { ratings(): Ratings };
	__sets: { path: string; body: Record<string, unknown> }[];
};

let html = '';

//----------------------------------------------------------------------------- fixture

/** 16-bit mono PCM WAV of `seconds` of a sine at `hz`. */
function wav(hz: number, seconds: number): Buffer {
	const n = Math.round(seconds * SR);
	const buf = Buffer.alloc(44 + n * 2);
	buf.write('RIFF', 0);
	buf.writeUInt32LE(36 + n * 2, 4);
	buf.write('WAVEfmt ', 8);
	buf.writeUInt32LE(16, 16);
	buf.writeUInt16LE(1, 20);
	buf.writeUInt16LE(1, 22);
	buf.writeUInt32LE(SR, 24);
	buf.writeUInt32LE(SR * 2, 28);
	buf.writeUInt16LE(2, 32);
	buf.writeUInt16LE(16, 34);
	buf.write('data', 36);
	buf.writeUInt32LE(n * 2, 40);
	for (let i = 0; i < n; i++)
		buf.writeInt16LE(Math.round(Math.sin((2 * Math.PI * hz * i) / SR) * 0.4 * 32767), 44 + i * 2);
	return buf;
}

function writeFixture(dir: string): string {
	mkdirSync(join(dir, 'clips'));
	writeFileSync(join(dir, 'clips/p1-a.wav'), wav(220, 1));
	writeFileSync(join(dir, 'clips/p1-b.wav'), wav(330, 1));
	writeFileSync(join(dir, 'clips/p2-a.wav'), wav(440, 1));
	const manifest = {
		family: 'e2e',
		round: 3,
		seed: 99,
		renderer: 'fx-ab-page.spec.ts',
		pairs: [
			{
				id: 'p1',
				question: 'Which tone is warmer?',
				a: 'clips/p1-a.wav',
				b: 'clips/p1-b.wav',
				meta: { variant_key: 'x' }
			},
			{
				id: 'p2',
				question: 'Which is better?',
				a: 'clips/p2-a.wav',
				b: { recipe: { fixture: { kind: 'pink', seconds: 1 } } }
			},
			{
				id: 'p3',
				question: 'Any difference?',
				a: { recipe: { fixture: { kind: 'pink', seconds: 1 }, gainDb: -6 } },
				b: { recipe: { fixture: { kind: 'sweep', seconds: 1, fromHz: 200, toHz: 2000 } } }
			}
		]
	};
	const schema = JSON.parse(readFileSync(SCHEMA, 'utf8')) as {
		required: string[];
		properties: { pairs: { items: { required: string[] } } };
	};
	for (const key of schema.required)
		expect(manifest, `fixture has schema key ${key}`).toHaveProperty(key);
	for (const pair of manifest.pairs)
		for (const key of schema.properties.pairs.items.required) expect(pair).toHaveProperty(key);
	const path = join(dir, 'pairs.json');
	writeFileSync(path, JSON.stringify(manifest, null, 2));
	return path;
}

//----------------------------------------------------------------------------- helpers

async function openPage(page: Page, query: string): Promise<string[]> {
	const external: string[] = [];
	page.on('request', (req) => {
		if (!/^(file|data|blob):/.test(req.url())) external.push(req.url());
	});
	await page.goto(`${pathToFileURL(html).href}${query}`);
	await expect(page.locator('[data-testid="waveform"][data-drawn="1"]')).toHaveCount(6);
	return external;
}

async function sideLayout(page: Page): Promise<Record<string, string>> {
	return page.evaluate(() =>
		Object.fromEntries(
			[...document.querySelectorAll('[data-pair-id]')].map((card) => [
				card.getAttribute('data-pair-id') ?? '',
				card.querySelector('[data-label="A"]')?.getAttribute('data-side') ?? ''
			])
		)
	);
}

//----------------------------------------------------------------------------- tests

test.beforeAll(() => {
	const dir = mkdtempSync(join(tmpdir(), 'fx-ab-'));
	const manifest = writeFixture(dir);
	html = join(dir, 'page.html');
	execFileSync('node', ['tools/fx-ab/build.mjs', '--manifest', manifest, '--out', html], {
		cwd: REPO_ROOT,
		stdio: 'pipe'
	});
	const text = readFileSync(html, 'utf8');
	expect(text).not.toContain('clips/');
	expect(text).toContain('data:audio/wav;base64,');
});

test('three pairs: waveforms seek, keys pick, sides follow the seed, JSON has the exact shape', async ({
	page
}) => {
	const external = await openPage(page, `?seed=${SEED}&rater=e2e`);
	await expect(page.locator('[data-pair-id]')).toHaveCount(3);

	const swapped = sideOrder(SEED, IDS);
	expect(Object.values(swapped)).toContain(true);
	expect(Object.values(swapped)).toContain(false);
	const layout = await sideLayout(page);
	for (const id of IDS) expect(layout[id], `pair ${id} on-screen A`).toBe(swapped[id] ? 'b' : 'a');

	const first = page.locator('[data-pair-id="p1"] [data-testid="waveform"]').first();
	const box = await first.boundingBox();
	expect(box?.width ?? 0).toBeGreaterThan(0);
	await first.click({ position: { x: (box?.width ?? 0) * 0.75, y: (box?.height ?? 0) / 2 } });
	const duration = Number(await first.getAttribute('data-duration-sec'));
	expect(duration).toBeCloseTo(1, 2);
	await expect
		.poll(async () => Number(await first.getAttribute('data-playhead-sec')))
		.toBeGreaterThanOrEqual(0.6 * duration);

	const keys: [string, Label][] = [
		['a', 'A'],
		['b', 'B'],
		['n', 'same']
	];
	for (const [key] of keys) await page.keyboard.press(key);
	await expect(page.locator('#status')).toContainText('3/3 answered');

	const ratings = await page.evaluate(() => (window as unknown as Win).__fxab.ratings());
	expect(Object.keys(ratings).sort()).toEqual(['answers', 'family', 'rater', 'round', 'seed']);
	expect(ratings).toMatchObject({ family: 'e2e', round: 3, rater: 'e2e', seed: SEED });
	expect(ratings.answers.map((a) => a.id)).toEqual(IDS);
	ratings.answers.forEach((answer, i) => {
		expect(Object.keys(answer).sort()).toEqual(['id', 'ms', 'pick']);
		expect(Number.isInteger(answer.ms) && answer.ms >= 0).toBe(true);
		expect(answer.pick).toBe(pickFromKey(keys[i][1], swapped[answer.id]));
	});
	expect(ratings.answers.map((a) => a.pick)).toEqual(['a', 'a', 'same']);

	const pending = page.waitForEvent('download');
	await page.click('#download');
	const download = await pending;
	expect(download.suggestedFilename()).toBe('fx-ab-e2e-r3-e2e.json');
	expect(JSON.parse(readFileSync(await download.path(), 'utf8'))).toEqual(ratings);

	await openPage(page, '?rater=e2e');
	expect(await sideLayout(page)).toEqual(layout);
	expect(await page.evaluate(() => (window as unknown as Win).__fxab.ratings())).toEqual(ratings);
	expect(external).toEqual([]);
});

test('published as an Artifact with db + user, ratings persist at ratings/<viewer id>', async ({
	page
}) => {
	await page.addInitScript(() => {
		const w = window as unknown as Win & { claude: { use(name: string): Promise<unknown> } };
		w.__sets = [];
		const db = {
			doc: (path: string) => ({
				get: async () => ({ exists: false, data: () => undefined }),
				set: async (body: Record<string, unknown>) => {
					w.__sets.push({ path, body });
				}
			})
		};
		const caps: Record<string, unknown> = { db, user: { id: async () => 'u1' }, downloads: null };
		w.claude = { use: async (name: string) => caps[name] ?? null };
	});
	await openPage(page, `?seed=${SEED}`);
	await expect(page.locator('#storage')).toContainText('save to this page');
	await page.keyboard.press('n');
	await expect
		.poll(() => page.evaluate(() => (window as unknown as Win).__sets.length))
		.toBeGreaterThan(0);
	const sets = await page.evaluate(() => (window as unknown as Win).__sets);
	const last = sets[sets.length - 1];
	expect(last.path).toBe('ratings/u1');
	expect(last.body).toMatchObject({
		family: 'e2e',
		round: 3,
		rater: 'u1',
		seed: SEED,
		answers: [{ id: 'p1', pick: 'same' }]
	});
	expect(Object.keys(last.body).sort()).toEqual([
		'answers',
		'family',
		'rater',
		'round',
		'seed',
		'updated'
	]);
});
