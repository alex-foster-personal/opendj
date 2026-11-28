#!/usr/bin/env node
/**
 * SETREC-17116: image compare of the embeddable replay against the real app.
 *
 * Plays one replay bundle in the REAL app (`/performance?replay=<bundle>`, flag
 * sets.replay_live, engine + daemon running) and, at each target mix time, takes one
 * full-page screenshot and records the mix clock it was taken at. Then renders the SAME
 * bundle in the static embed (`/sets/embed?t=<that clock>&fit=none`) and compares deck 1,
 * the mixer and deck 2 crop by crop with pixelmatch. Writes diff PNGs and scores.json /
 * scores.md to --out, and exits 1 when any crop is over --max-diff.
 *
 * Headless only, and never on silver or the Air (run it on demon-llama).
 *
 *   node scripts/embed-replay-compare.mjs --real http://127.0.0.1:18732 \
 *     --bundle /replay-demo/ --embed http://127.0.0.1:18733/sets/embed --out /tmp/embed-compare \
 *     --times 4,10,16,22,28,36 --skin default --max-diff 0.08
 */
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import pixelmatch from 'pixelmatch';
import { chromium } from 'playwright';
import { PNG } from 'pngjs';

const { values: args } = parseArgs({
	options: {
		real: { type: 'string' },
		bundle: { type: 'string' },
		embed: { type: 'string' },
		out: { type: 'string' },
		times: { type: 'string', default: '4,10,16,22,28,36' },
		skin: { type: 'string', default: 'default' },
		'max-diff': { type: 'string', default: '0.08' },
		width: { type: 'string', default: '1280' },
		height: { type: 'string', default: '800' },
		/** A browser binary when the pinned Playwright build is not downloaded on this host. */
		chromium: { type: 'string' }
	}
});
for (const need of ['real', 'bundle', 'embed', 'out']) {
	if (!args[need]) throw new Error(`--${need} is required`);
}
const TIMES = args.times.split(',').map(Number);
const MAX_DIFF = Number(args['max-diff']);
const VIEWPORT = { width: Number(args.width), height: Number(args.height) };
const CROPS = {
	deck1: ".deck-col [data-deck='1']",
	mixer: '.rb-mixer',
	deck2: ".deck-col [data-deck='2']"
};
const OUT = args.out;
mkdirSync(OUT, { recursive: true });

// -----------------------------------------------------------------------------
// helpers

async function boxes(page) {
	return page.evaluate((crops) => {
		const out = {};
		for (const [name, sel] of Object.entries(crops)) {
			const el = document.querySelector(sel);
			if (el === null) throw new Error(`no element for ${name}: ${sel}`);
			const r = el.getBoundingClientRect();
			out[name] = {
				x: Math.round(r.x),
				y: Math.round(r.y),
				w: Math.round(r.width),
				h: Math.round(r.height)
			};
		}
		return out;
	}, CROPS);
}

function crop(png, box, w, h) {
	const out = new PNG({ width: w, height: h });
	PNG.bitblt(png, out, box.x, box.y, w, h, 0, 0);
	return out;
}

async function mixClock(page) {
	return page.evaluate(() => {
		const mixes = window.__odjMixes ?? [];
		return mixes.length === 0 ? null : mixes[mixes.length - 1].currentTime;
	});
}

/** The real app reads its skin from its saved prefs: let it write a full blob once, then patch ui_skin. */
async function skinReal(page) {
	if (args.skin === 'default') return;
	await page.goto(`${args.real}/performance`);
	await page.waitForSelector(CROPS.mixer, { timeout: 60_000 });
	await page.evaluate((skin) => {
		const STORAGE_KEY = 'mdt.rb.ui-prefs.v1';
		const prefs = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? 'null');
		if (prefs === null) throw new Error(`${STORAGE_KEY} was not written by the app`);
		localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...prefs, ui_skin: skin }));
	}, args.skin);
}

// -----------------------------------------------------------------------------
// real app

async function captureReal(browser) {
	const context = await browser.newContext({ viewport: VIEWPORT });
	await context.addInitScript(() => {
		const Native = window.Audio;
		window.__odjMixes = [];
		window.Audio = function (...a) {
			const el = new Native(...a);
			window.__odjMixes.push(el);
			return el;
		};
		window.Audio.prototype = Native.prototype;
	});
	const page = await context.newPage();
	page.on('pageerror', (e) => console.error(`[real pageerror] ${e.message}`));
	await skinReal(page);
	await page.goto(`${args.real}/performance?replay=${encodeURIComponent(args.bundle)}`);
	await page.waitForSelector(CROPS.mixer, { timeout: 60_000 });
	const shots = [];
	for (const target of TIMES) {
		for (;;) {
			const t = await mixClock(page);
			if (t !== null && t >= target) break;
			await page.waitForTimeout(20);
		}
		const before = await mixClock(page);
		const png = PNG.sync.read(await page.screenshot({ animations: 'disabled' }));
		const after = await mixClock(page);
		const at = (before + after) / 2;
		const area = await page.evaluate(() => {
			const r = document.querySelector('.deck-area').getBoundingClientRect();
			return { w: Math.round(r.width), h: Math.round(r.height) };
		});
		shots.push({ target, at, png, area, boxes: await boxes(page) });
		writeFileSync(join(OUT, `real-t${target}.png`), PNG.sync.write(png));
		console.log(`[real] t=${target} captured at ${at.toFixed(3)} s`);
	}
	await context.close();
	return shots;
}

// -----------------------------------------------------------------------------
// embed

async function captureEmbed(browser, at, target, area) {
	const context = await browser.newContext({ viewport: VIEWPORT });
	const page = await context.newPage();
	const skin = args.skin === 'default' ? '' : `&skin=${args.skin}`;
	// Same deck-area box as the real page, in the four-deck MORE view /performance opens in.
	await page.goto(
		`${args.embed}?t=${at.toFixed(3)}&fit=none&layout=more&w=${area.w}&h=${area.h}${skin}`
	);
	await page.waitForSelector("[data-testid='sets-embed-stage'][data-status='ready']", {
		timeout: 30_000
	});
	await page.evaluate(
		() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
	);
	await page.waitForTimeout(300);
	const png = PNG.sync.read(await page.screenshot({ animations: 'disabled', fullPage: true }));
	writeFileSync(join(OUT, `embed-t${target}.png`), PNG.sync.write(png));
	const result = { png, boxes: await boxes(page) };
	await context.close();
	return result;
}

// -----------------------------------------------------------------------------
// main

const browser = await chromium.launch({
	headless: true,
	...(args.chromium ? { executablePath: args.chromium } : {}),
	args: ['--autoplay-policy=no-user-gesture-required']
});
const rows = [];
try {
	const real = await captureReal(browser);
	for (const shot of real) {
		const embed = await captureEmbed(browser, shot.at, shot.target, shot.area);
		for (const name of Object.keys(CROPS)) {
			const a = shot.boxes[name];
			const b = embed.boxes[name];
			const w = Math.min(a.w, b.w);
			const h = Math.min(a.h, b.h);
			const ra = crop(shot.png, a, w, h);
			const rb = crop(embed.png, b, w, h);
			const diff = new PNG({ width: w, height: h });
			const bad = pixelmatch(ra.data, rb.data, diff.data, w, h, { threshold: 0.1 });
			const file = `diff-t${shot.target}-${name}.png`;
			writeFileSync(join(OUT, file), PNG.sync.write(diff));
			// real | embed | diff, side by side, for a human look.
			const side = new PNG({ width: w * 3 + 8, height: h });
			[ra, rb, diff].forEach((img, i) => PNG.bitblt(img, side, 0, 0, w, h, i * (w + 4), 0));
			writeFileSync(join(OUT, `side-t${shot.target}-${name}.png`), PNG.sync.write(side));
			const score = bad / (w * h);
			rows.push({
				target_s: shot.target,
				at_s: Number(shot.at.toFixed(3)),
				crop: name,
				real_size: `${a.w}x${a.h}`,
				embed_size: `${b.w}x${b.h}`,
				diff_ratio: Number(score.toFixed(5)),
				pass: score <= MAX_DIFF,
				diff_png: file
			});
		}
	}
} finally {
	await browser.close();
}
writeFileSync(
	join(OUT, 'scores.json'),
	JSON.stringify({ skin: args.skin, max_diff: MAX_DIFF, rows }, null, 2)
);
const md = [
	`# Embed vs real app (skin ${args.skin}, threshold ${MAX_DIFF})`,
	'',
	'| t (s) | captured at | crop | real px | embed px | diff ratio | pass | diff |',
	'| --- | --- | --- | --- | --- | --- | --- | --- |',
	...rows.map(
		(r) =>
			`| ${r.target_s} | ${r.at_s} | ${r.crop} | ${r.real_size} | ${r.embed_size} | ${r.diff_ratio} | ${r.pass ? 'yes' : 'NO'} | ${r.diff_png} |`
	)
].join('\n');
writeFileSync(join(OUT, 'scores.md'), `${md}\n`);
console.log(md);
process.exit(rows.every((r) => r.pass) ? 0 : 1);
