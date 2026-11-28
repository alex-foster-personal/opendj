// Record montage scenes from scenes.json. See README.md.
//
//   node record.mjs --scenes scenes.json --picks picks.local.json --base http://127.0.0.1:8797 \
//        --out <dir> --scene <id[,id...]|all> [--skin gothic|main|both] [--viewport 3360x1890]
//        [--preflight-only]
//
// Per scene and skin it writes <out>/<scene>/<skin>/take.mp4 (60 fps, full viewport), still PNGs
// at each probe, and a result entry in <out>/report.json: PASS only when every expected change was
// seen, no forbidden element showed and the worst frame gap stayed under the limit.
import { readFileSync, writeFileSync, existsSync, mkdirSync, statfsSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { loadavg } from 'node:os';
import { join, resolve } from 'node:path';
import { parseArgs } from 'node:util';
import { openBrowser, newTake, engine, pointOf, cropOf, readValue, boxOf, sleep, SKINS, gotoInSkin } from './rig.mjs';

const { values: A } = parseArgs({
	options: {
		scenes: { type: 'string', default: 'scenes.json' },
		picks: { type: 'string' },
		base: { type: 'string' },
		out: { type: 'string' },
		scene: { type: 'string', default: 'all' },
		skin: { type: 'string', default: 'both' },
		viewport: { type: 'string' },
		'real-app': { type: 'string', default: 'http://127.0.0.1:7700' },
		'preflight-only': { type: 'boolean', default: false },
		'min-free-gb': { type: 'string', default: '6' },
		'max-load': { type: 'string', default: '90' }
	}
});
for (const k of ['picks', 'base', 'out', 'viewport']) if (!A[k]) throw new Error(`--${k} is required (no default)`);
const [W, H] = A.viewport.split('x').map(Number);
if (!(W > 0 && H > 0)) throw new Error(`--viewport must be WxH, got ${A.viewport}`);
const FILE = JSON.parse(readFileSync(A.scenes, 'utf8'));
const PICKS = JSON.parse(readFileSync(A.picks, 'utf8'));
const { api, bus } = engine(A.base);
const SKIN_LIST = A.skin === 'both' ? ['gothic', 'main'] : [A.skin];
for (const s of SKIN_LIST) if (!SKINS[s]) throw new Error(`unknown skin ${s}`);
const wanted = A.scene === 'all' ? FILE.scenes : A.scene.split(',').map((id) => {
	const s = FILE.scenes.find((x) => x.id === id);
	if (!s) throw new Error(`no scene ${id} in ${A.scenes}`);
	return s;
});
A.out = resolve(A.out);
mkdirSync(A.out, { recursive: true });
const REPORT = join(A.out, 'report.json');
const report = existsSync(REPORT) ? JSON.parse(readFileSync(REPORT, 'utf8')) : {};
const save = () => writeFileSync(REPORT, JSON.stringify(report, null, 2));
const Q = '?launch=0&muted=1';

// ----------------------------------------------------------------- picks substitution

function pick(key) {
	const hit = PICKS.ids[key] ?? PICKS.playlists?.[key]?.name ?? PICKS.text?.[key];
	if (hit === undefined) throw new Error(`picks file has no ${key}`);
	return hit;
}

/** "$deck1" -> the picked id; "$dur:deck1" -> its duration; anything else unchanged. */
function sub(v) {
	if (typeof v === 'string' && v.startsWith('$dur:')) return PICKS.duration_ms[PICKS.ids[v.slice(5)]];
	if (typeof v === 'string' && /^\$\w+$/.test(v)) return pick(v.slice(1));
	if (typeof v === 'string' && /\$[a-z]\w*/.test(v)) return v.replace(/\$([a-z]\w*)/g, (_, k) => pick(k));
	if (Array.isArray(v)) return v.map(sub);
	if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, sub(x)]));
	return v;
}

// ----------------------------------------------------------------- preflight (blockers)

const REQUIRES = {
	/** A real model answer through the clone engine (402 means the OpenRouter balance is spent). */
	async oj_model() {
		const st = await api('GET', '/assistant/status');
		if (!st.configured) return `OJ not configured (${JSON.stringify(st).slice(0, 120)})`;
		const key = process.env.MONTAGE_OPENROUTER_KEY;
		if (!key) return 'MONTAGE_OPENROUTER_KEY not set, so the OpenRouter balance cannot be checked';
		const res = await fetch('https://openrouter.ai/api/v1/credits', { headers: { Authorization: `Bearer ${key}` } });
		if (!res.ok) return `OpenRouter credits check answered ${res.status}`;
		const body = await res.json();
		const left = (body.data?.total_credits ?? 0) - (body.data?.total_usage ?? 0);
		// nosemgrep: typescript.react.security.react-insecure-request -- loopback relay probe, never leaves the host
		const relay = await fetch('http://127.0.0.1:18797/').then((r) => r.status).catch(() => 0);
		if (relay !== 404) return 'OJ relay on 127.0.0.1:18797 is not running (the sandboxed engine reaches the model only through it)';
		return left > 0.5 ? null : `OpenRouter credit left ${left.toFixed(2)} USD (model calls answer 402)`;
	},
	async offload() {
		const cfg = await api('GET', '/offload/config');
		return cfg.configured ? null : `cloud offload not configured on the recording engine, missing ${cfg.missing?.join(', ')} (CLIPR2 R2 key still pending)`;
	},
	async two_engines() {
		return 'needs a second paired engine; the clone engine is a single host (scene parked)';
	},
	async phone_page() {
		return 'needs a request session and a second phone-size page side by side (not built in this rig yet)';
	},
	async sampler_group_seeded() {
		return null; // checked inside the take: the scene's expect fails it when the sampler strip is closed
	},
	async usb_image() {
		return 'needs a disk image mounted as a USB stick; mounting one on silver is outside this job';
	}
};

async function blockerFor(scene) {
	if (scene.blocked) return scene.blocked;
	for (const r of scene.requires ?? []) {
		if (!REQUIRES[r]) throw new Error(`${scene.id}: unknown requirement ${r}`);
		const why = await REQUIRES[r]();
		if (why) return `${r}: ${why}`;
	}
	return null;
}

function hostGuard() {
	const st = statfsSync('/System/Volumes/Data');
	const freeGb = (st.bavail * st.bsize) / 1e9;
	if (freeGb < Number(A['min-free-gb'])) return `free disk ${freeGb.toFixed(1)} GB under ${A['min-free-gb']}`;
	const l5 = loadavg()[1];
	if (l5 > Number(A['max-load'])) return `load5 ${l5.toFixed(1)} over ${A['max-load']}`;
	return null;
}

// ----------------------------------------------------------------- steps

async function lead(take) {
	for (let i = 0; i < 40; i++) {
		try {
			await bus({ type: 'fader', deck: 1, value: 0.8 });
			return;
		} catch (err) {
			if (i === 39) throw err;
			await sleep(500);
		}
	}
}

async function selectPlaylist(take, name) {
	const page = take.page;
	const search = page.locator('[data-testid="playlist-tree-search"] input, input[placeholder="Search playlists"]').first();
	await search.waitFor({ timeout: 30_000 });
	await search.fill(name.split(' ')[0]);
	const row = page.locator(`[data-testid="playlist-row"]:has-text("${name}")`).first();
	await row.waitFor({ timeout: 15_000 });
	await row.click();
	await search.fill('');
	await page.locator('[data-testid="track-row"]').first().waitFor({ timeout: 30_000 });
	await sleep(1500);
}

async function dismissLeftovers(page) {
	await page.evaluate(() => document.querySelectorAll('.toast-dismiss, button[aria-label^="Dismiss deck "]').forEach((b) => b.click())).catch(() => {});
}

async function probe(take, scene, name) {
	const values = {};
	for (const [i, c] of (scene.expect ?? []).entries()) values[`expect${i}`] = await readValue(take.page, c).catch((e) => `ERR ${e.message}`);
	for (const [i, f] of (scene.forbid ?? []).entries()) values[`forbid${i}`] = await take.page.locator(f.sel).first().isVisible().catch(() => false);
	// Box of the first checked control, for a zoomed still the visual check can read.
	const zoomSel = scene.expect?.[0]?.zoom ?? scene.expect?.[0]?.sel;
	const box = zoomSel ? await take.page.locator(zoomSel).first().boundingBox().catch(() => null) : null;
	take.probes[name] = { t: take.castClock(), values, box };
}

const OPS = {
	async gig(take, s) {
		await gotoInSkin(take.page, `${A.base}/performance${Q}`, take.skin, '[data-testid="play-deck-1"]');
		await lead(take);
		for (const deck of [1, 2, 3, 4]) await bus({ type: 'unload', deck }).catch(() => {});
		await sleep(1500);
		if (s.playlist !== null) await selectPlaylist(take, sub(s.playlist ?? '$peak'));
	},
	async goto(take, s) {
		await gotoInSkin(take.page, `${A.base}${s.route}${Q}`, take.skin, s.wait);
		await sleep(s.settle ?? 1500);
	},
	async load(take, s) {
		const decks = sub(s.decks);
		for (const [deck, id] of Object.entries(decks)) await bus({ type: 'load', deck: Number(deck), stable_id: id });
		await sleep(8000);
		for (const [deck, id] of Object.entries(decks)) {
			// Engine state outlives a take (a previous take's pitch stays); every seed starts at tempo 1.0.
			await bus({ type: 'tempo', deck: Number(deck), ratio: 1 });
			await bus({ type: 'fader', deck: Number(deck), value: s.faders?.[deck] ?? 0.8 });
			const dur = PICKS.duration_ms[id];
			if (dur) await bus({ type: 'seek', deck: Number(deck), position_ms: Math.round(dur * (s.seek ?? 0.35)) });
			if (s.play !== false) await bus({ type: 'play', deck: Number(deck), playing: true });
		}
		await sleep(2500);
	},
	async bus(take, s) { await bus(sub(s.cmd)); },
	async api(take, s) { await api(s.method, sub(s.path), sub(s.body)); },
	async oj(take) {
		const input = take.page.locator('textarea[aria-label="Message the assistant"]').first();
		// The panel mounts lazily and remembers being open: toggle only after a long wait, at most twice.
		for (let i = 0; i < 2; i++) {
			try { await input.waitFor({ state: 'visible', timeout: 12_000 }); return; } catch { await bus({ type: 'oj_toggle' }); }
		}
		await input.waitFor({ state: 'visible', timeout: 15_000 });
	},
	async playlist(take, s) { await selectPlaylist(take, sub(s.name)); },
	async park(take, s) { const p = await pointOf(take, s.at); await take.park(p.x, p.y); },
	async glide(take, s) { const p = await pointOf(take, s.to); await take.glide(p.x, p.y, s.ms ?? 650); },
	async click(take, s) {
		const p = await pointOf(take, s.at ?? { sel: s.sel, dx: s.dx, dy: s.dy, px: s.px });
		await take.glide(p.x, p.y, s.ms ?? 650);
		await sleep(120);
		const mods = [...(s.shift ? ['Shift'] : []), ...(s.modifiers ?? [])];
		for (const m of mods) await take.page.keyboard.down(m);
		await take.page.mouse.down({ button: s.button ?? 'left' });
		await sleep(90);
		await take.page.mouse.up({ button: s.button ?? 'left' });
		for (const m of mods.reverse()) await take.page.keyboard.up(m);
	},
	async down(take) { await take.page.mouse.down(); },
	async up(take) { await take.page.mouse.up(); },
	async drag(take, s) {
		const a = await pointOf(take, s.from);
		const b = await pointOf(take, s.to);
		await take.glide(a.x, a.y, s.approachMs ?? 450);
		await take.page.mouse.down();
		await take.glide(b.x, b.y, s.ms ?? 900);
		await take.page.mouse.up();
	},
	async type(take, s) { await take.page.keyboard.type(sub(s.text), { delay: s.delay ?? 60 }); },
	async key(take, s) { await take.page.keyboard.press(s.key); },
	async wheel(take, s) { for (let i = 0; i < (s.times ?? 1); i++) { await take.page.mouse.wheel(0, s.dy * take.S); await sleep(s.gap ?? 110); } },
	async wait(take, s) { await sleep(s.ms); },
	async waitFor(take, s) { await take.page.locator(s.sel).first().waitFor({ state: s.state ?? 'visible', timeout: s.timeout ?? 20_000 }); },
	async dismiss(take) { await dismissLeftovers(take.page); },
	/** Drop focus so a focused control's overlay (fader louder/quieter labels) clears before the end frame. */
	async blur(take) { await take.page.evaluate(() => document.activeElement?.blur?.()); await sleep(600); },
	async start(take, s, scene) {
		await dismissLeftovers(take.page);
		await sleep(450);
		take.crop = await cropOf(take, scene.crop);
		await take.castStart(take.useClip ? (take.crop ?? [0, 0, take.width, take.height]) : null);
		await sleep(200);
		await probe(take, scene, 'before');
	},
	async probe(take, s, scene) { await probe(take, scene, s.name); },
	async end(take, s, scene) {
		await probe(take, scene, 'after');
		await sleep(250);
		await take.castStop();
	}
};

// ----------------------------------------------------------------- verdict

function verdict(scene, take, video) {
	const fails = [];
	const before = take.probes.before?.values ?? {};
	const after = take.probes.after?.values ?? {};
	for (const [i, c] of (scene.expect ?? []).entries()) {
		const b = before[`expect${i}`];
		const a = (take.probes[c.at ?? 'after']?.values ?? {})[`expect${i}`]; // c.at: compare against a named probe
		const label = c.what ?? c.sel;
		if (typeof a === 'string' && a.startsWith('ERR')) fails.push(`${label}: ${a}`);
		else if (c.change && JSON.stringify(a) === JSON.stringify(b)) fails.push(`${label}: no change (${JSON.stringify(a)?.slice(0, 80)})`);
		else if (c.min_delta !== undefined && !(Math.abs(Number(a) - Number(b)) >= c.min_delta)) fails.push(`${label}: moved ${Math.abs(Number(a) - Number(b)).toFixed(2)}, needs ${c.min_delta}`);
		else if (c.jump !== undefined) {
			// The position moved by more than playback alone explains (a hot cue or beat jump happened).
			const wall = (take.probes[c.at ?? 'after']?.t ?? 0) - (take.probes.before?.t ?? 0);
			const extra = Math.abs(Number(a) - Number(b)) - (c.paused ? 0 : wall);
			if (!(Math.abs(extra) >= c.jump)) fails.push(`${label}: position change ${(Number(a) - Number(b)).toFixed(1)} s over ${wall.toFixed(1)} s, no jump`);
		}
		else if (c.equals !== undefined && a !== c.equals) fails.push(`${label}: ${JSON.stringify(a)} != ${JSON.stringify(c.equals)}`);
		else if (c.matches && !new RegExp(c.matches).test(String(a))) fails.push(`${label}: ${JSON.stringify(a)?.slice(0, 80)} !~ ${c.matches}`);
	}
	for (const [i, f] of (scene.forbid ?? []).entries()) {
		for (const [name, p] of Object.entries(take.probes)) if (p.values[`forbid${i}`]) fails.push(`forbidden visible at ${name}: ${f.why ?? f.sel}`);
	}
	if (!video) fails.push('no frames kept');
	// The screencast holds a frame for 100 to 133 ms a few times per take at this size even when the
	// page renders every frame (measured Fri 20 Nov: page worst 17 ms). Long or frequent holds fail;
	// the hold count is kept in the report for a re-record if it shows.
	else if (video.maxGapMs > 150 || video.longGaps > 10) fails.push(`stutter: worst gap ${video.maxGapMs} ms, ${video.longGaps} gaps over 67 ms`);
	return fails;
}

function stills(video, take, dir) {
	const out = {};
	for (const [name, p] of Object.entries(take.probes)) {
		const t = Math.max(0, Math.min(p.t, (video?.seconds ?? 0) - 0.05));
		const file = join(dir, `still-${name}.png`);
		const vf = (take.crop ? `crop=${take.crop[2]}:${take.crop[3]}:${take.crop[0]}:${take.crop[1]},` : '') + 'scale=960:-2';
		execFileSync('ffmpeg', ['-v', 'error', '-y', '-ss', t.toFixed(3), '-i', video.file, '-frames:v', '1', '-vf', vf, file]);
		out[name] = file;
		const b = take.probes.before?.box;
		if (b && !take.clipMode) {
			// 640x360 source pixels around the control, shown at 2x.
			const zw = 640, zh = 360;
			const zx = Math.max(0, Math.min(take.width - zw, Math.round(b.x + b.width / 2 - zw / 2)));
			const zy = Math.max(0, Math.min(take.height - zh, Math.round(b.y + b.height / 2 - zh / 2)));
			const zfile = join(dir, `zoom-${name}.png`);
			execFileSync('ffmpeg', ['-v', 'error', '-y', '-ss', t.toFixed(3), '-i', video.file, '-frames:v', '1', '-vf', `crop=${zw}:${zh}:${zx}:${zy},scale=1280:-2`, zfile]);
			out[`zoom-${name}`] = zfile;
		}
	}
	return out;
}

// ----------------------------------------------------------------- main

const blockers = {};
for (const scene of wanted) blockers[scene.id] = await blockerFor(scene);
for (const [id, why] of Object.entries(blockers)) if (why) console.log(`[BLOCKED] ${id}: ${why}`);
if (A['preflight-only']) process.exit(0);

const browser = await openBrowser();
try {
	for (const scene of wanted) {
		for (const skin of SKIN_LIST) {
			const key = `${scene.id}/${skin}`;
			if (blockers[scene.id]) {
				report[key] = { status: 'BLOCKED', reason: blockers[scene.id], at: new Date().toISOString() };
				save();
				continue;
			}
			const guard = hostGuard();
			if (guard) {
				console.log(`[STOP] before ${key}: ${guard}`);
				throw new Error(`host guard: ${guard}`);
			}
			for (let attempt = 1; attempt <= 2; attempt++) {
			const dir = join(A.out, scene.id, skin);
			const take = await newTake(browser, dir, { width: W, height: H, skin: SKINS[skin] });
			take.skin = SKINS[skin];
			take.useClip = attempt > 1;
			let error = null;
			try {
				for (const step of scene.steps) {
					const fn = OPS[step.op];
					if (!fn) throw new Error(`unknown op ${step.op}`);
					await fn(take, sub(step), scene);
				}
			} catch (err) {
				error = String(err?.stack ?? err).slice(0, 900);
				await take.page.screenshot({ path: join(dir, 'error.png') }).catch(() => {});
			}
			// Page-side frame timing over the kept window: tells app jank apart from capture cost.
			const pageFrames = await take.page.evaluate(() => {
				const f = window.__mtgFrames ?? [];
				const tail = f.slice(-600);
				let worst = 0, long = 0;
				for (let i = 1; i < tail.length; i++) { const g = tail[i] - tail[i - 1]; worst = Math.max(worst, g); if (g > 67) long++; }
				return { frames: tail.length, worstMs: Math.round(worst), longGaps: long };
			}).catch(() => null);
			const skinSeen = await take.page.evaluate(() => document.documentElement.dataset.skin ?? document.body?.dataset.skin ?? null).catch(() => null);
			const video = await take.close(join(dir, 'take.mp4'));
			const fails = error ? [`step error: ${error.split('\n')[0]}`] : verdict(scene, take, video);
			if (take.clipMode) { take.cropUsed = take.crop; take.crop = null; }
			const shots = video ? stills(video, take, dir) : {};
			report[key] = {
				status: fails.length ? 'FAIL' : 'PASS', fails, video, crop: take.crop ?? null, capture: take.clipMode ? 'clip' : 'screencast', cropUsed: take.cropUsed ?? null, viewport: [W, H],
				probes: take.probes, stills: shots, skinSeen, pageFrames, error, at: new Date().toISOString()
			};
			save();
			report[key].attempt = attempt;
			save();
			console.log(`${report[key].status} ${key} ${fails.join(' ; ')} ${video ? `${video.seconds}s gap ${video.maxGapMs}ms` : ''}${attempt > 1 ? ' (retry)' : ''}`);
			// Capture holds do not repeat between takes; retry once when stutter is the only failure.
			if (!(fails.length && fails.every((f) => f.startsWith('stutter')))) break;
			}
		}
	}
} finally {
	await browser.close();
}
