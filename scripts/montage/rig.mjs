// Montage capture rig: headless Chromium, a visible injected cursor, DevTools screencast frames
// kept only inside each scene's start..end window, and a small step interpreter so every scene is
// data in scenes.json. No audio device: --mute-audio plus --disable-audio-output.
import { chromium } from 'playwright-core';
import { mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { writeFile } from 'node:fs/promises';
import { execFileSync } from 'node:child_process';
import { join } from 'node:path';

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const CHROME_ARGS = [
	'--mute-audio',
	'--disable-audio-output',
	'--autoplay-policy=no-user-gesture-required',
	'--ignore-gpu-blocklist',
	'--enable-gpu-rasterization',
	'--use-angle=metal',
	'--disable-background-timer-throttling',
	'--disable-renderer-backgrounding'
];

/** Skin values in the app's ui_skin pref. */
export const SKINS = { gothic: 'mono-dev', main: 'default' };
const PREFS_KEY = 'mdt.rb.ui-prefs.v1';

/** Injected before any page script: visible cursor, click ring, recording-only CSS, frame probe. */
const PAGE_INIT = ({ skin, prefsKey }) => {
	try {
		// Only edit a blob the app wrote itself (a partial blob fails its validation with a 500).
		const raw = localStorage.getItem(prefsKey);
		if (raw) {
			const blob = JSON.parse(raw);
			if (blob.ui_skin !== skin) { blob.ui_skin = skin; localStorage.setItem(prefsKey, JSON.stringify(blob)); }
		}
	} catch {
		/* first paint of a fresh profile: the app writes defaults, the bus set_skin step fixes it */
	}
	window.__mtgFrames = [];
	const tick = (t) => {
		window.__mtgFrames.push(t);
		requestAnimationFrame(tick);
	};
	requestAnimationFrame(tick);
	const install = () => {
		if (document.getElementById('__mtg_cursor')) return;
		const c = document.createElement('div');
		c.id = '__mtg_cursor';
		const s = Math.max(1, innerWidth / 1920);
		c.innerHTML = `<svg width="${30 * s}" height="${30 * s}" viewBox="0 0 30 30"><path d="M4 2 L4 24 L9.6 18.6 L13.6 27.6 L17.4 26 L13.4 17.2 L21 17.2 Z" fill="#fff" stroke="#111" stroke-width="1.6" stroke-linejoin="round"/></svg>`;
		Object.assign(c.style, {
			position: 'fixed', left: '0', top: '0', pointerEvents: 'none', zIndex: '2147483647',
			transform: 'translate(-400px,-400px)', filter: 'drop-shadow(0 2px 3px rgba(0,0,0,.55))'
		});
		const style = document.createElement('style');
		style.textContent =
			`@keyframes __mtg_ring{from{transform:translate(-50%,-50%) scale(.3);opacity:.9}to{transform:translate(-50%,-50%) scale(1.6);opacity:0}}` +
			`.__mtg_ring{position:fixed;width:${34 * s}px;height:${34 * s}px;border-radius:50%;border:${2 * s}px solid rgba(255,255,255,.9);pointer-events:none;z-index:2147483646;animation:__mtg_ring .45s ease-out forwards}` +
			'[data-testid="build-lineage"],.build-identity,#single-hover-tip{visibility:hidden!important}[data-testid="session-restore-banner"],[data-testid="bluetooth-headset-mode-banner"]{display:none!important}';
		document.documentElement.appendChild(style);
		document.documentElement.appendChild(c);
		const at = (e) => (c.style.transform = `translate(${e.clientX - 4 * s}px,${e.clientY - 2 * s}px)`);
		addEventListener('mousemove', at, true);
		addEventListener('pointermove', at, true);
		addEventListener('mousedown', (e) => {
			const r = document.createElement('div');
			r.className = '__mtg_ring';
			r.style.left = `${e.clientX}px`;
			r.style.top = `${e.clientY}px`;
			document.documentElement.appendChild(r);
			setTimeout(() => r.remove(), 500);
		}, true);
	};
	if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install);
	else install();
};

/** First load writes the app's own prefs blob; the init script then sets the skin on reload. */
export async function gotoInSkin(page, url, skin, readySel) {
	await page.goto(url, { waitUntil: 'load' });
	if (readySel) await page.locator(readySel).first().waitFor({ timeout: 90_000 });
	const now = await page.evaluate((k) => JSON.parse(localStorage.getItem(k) || '{}').ui_skin ?? null, PREFS_KEY);
	if (now === skin) return;
	await page.waitForFunction((k) => !!localStorage.getItem(k), PREFS_KEY, { timeout: 30_000 });
	await page.reload({ waitUntil: 'load' });
	if (readySel) await page.locator(readySel).first().waitFor({ timeout: 90_000 });
	const after = await page.evaluate((k) => JSON.parse(localStorage.getItem(k) || '{}').ui_skin ?? null, PREFS_KEY);
	if (after !== skin) throw new Error(`skin ${skin} not applied (prefs say ${after})`);
}

export function openBrowser() {
	// MONTAGE_CHROME: an installed headless shell when the playwright package expects another build.
	return chromium.launch({ headless: true, args: CHROME_ARGS, executablePath: process.env.MONTAGE_CHROME || undefined });
}

// ----------------------------------------------------------------- engine calls

export function engine(base) {
	const api = async (method, path, body, timeoutMs = 150_000) => {
		const res = await fetch(`${base}/api/v1${path}`, {
			method,
			headers: { 'Content-Type': 'application/json' },
			body: body === undefined ? undefined : JSON.stringify(body),
			signal: AbortSignal.timeout(timeoutMs)
		});
		const text = await res.text();
		if (!res.ok) throw new Error(`${method} ${path} -> ${res.status} ${text.slice(0, 300)}`);
		return text ? JSON.parse(text) : {};
	};
	/** A performance-bus command; 503 means no page leads yet, so wait for the new page to claim it. */
	const bus = async (command) => {
		for (let attempt = 0; ; attempt++) {
			const res = await fetch(`${base}/api/v1/commands`, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ single: command }),
				signal: AbortSignal.timeout(150_000)
			});
			const text = await res.text();
			if (res.status === 503 && attempt < 30) {
				await sleep(1000);
				continue;
			}
			if (!res.ok) throw new Error(`bus ${command.type} -> ${res.status} ${text.slice(0, 300)}`);
			return text ? JSON.parse(text) : {};
		}
	};
	return { api, bus };
}

// ----------------------------------------------------------------- one take

/** One browser context per take, so each take is one video and one localStorage. */
export async function newTake(browser, dir, { width, height, skin }) {
	mkdirSync(dir, { recursive: true });
	const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1 });
	await ctx.addInitScript(PAGE_INIT, { skin, prefsKey: PREFS_KEY });
	const page = await ctx.newPage();
	const S = width / 1920; // step offsets are written for a 1920 wide layout and scaled
	const cast = { frames: [], writes: [], dir: join(dir, 'cast'), on: false };
	mkdirSync(cast.dir, { recursive: true });
	const cdp = await ctx.newCDPSession(page);
	cdp.on('Page.screencastFrame', (frame) => {
		cdp.send('Page.screencastFrameAck', { sessionId: frame.sessionId }).catch(() => {});
		if (!cast.on) return;
		const file = join(cast.dir, `${String(cast.frames.length).padStart(6, '0')}.jpg`);
		cast.frames.push({ file, ts: frame.metadata.timestamp });
		cast.writes.push(writeFile(file, Buffer.from(frame.data, 'base64')));
	});
	let pos = { x: width / 2, y: height / 2 };
	const take = {
		ctx, page, S, width, height, marks: {}, probes: {}, castT0: null,
		/** clip: [x, y, w, h] switches to clipped screenshots of that area (steady ~20 fps, no screencast holds). */
		async castStart(clip = null) {
			cast.on = true;
			if (clip) {
				take.clipMode = true;
				cast.loop = (async () => {
					while (cast.on) {
						const r = await cdp.send('Page.captureScreenshot', {
							format: 'jpeg', quality: 80, optimizeForSpeed: true,
							clip: { x: clip[0], y: clip[1], width: clip[2], height: clip[3], scale: 1 }
						}).catch(() => null);
						if (!r || !cast.on) continue;
						const file = join(cast.dir, `${String(cast.frames.length).padStart(6, '0')}.jpg`);
						cast.frames.push({ file, ts: Date.now() / 1000 });
						cast.writes.push(writeFile(file, Buffer.from(r.data, 'base64')));
					}
				})();
				return;
			}
			await cdp.send('Page.startScreencast', { format: 'jpeg', quality: Number(process.env.MONTAGE_JPEG_Q ?? 72), maxWidth: width, maxHeight: height, everyNthFrame: Number(process.env.MONTAGE_NTH ?? 1) });
		},
		async castStop() {
			cast.on = false;
			if (cast.loop) await cast.loop;
			await cdp.send('Page.stopScreencast').catch(() => {});
		},
		/** Seconds since the first kept frame (for stills at probe times). */
		castClock() {
			return cast.frames.length ? Date.now() / 1000 - cast.frames[0].ts : 0;
		},
		/** Eased move over ms of wall clock: a slow host sends fewer moves, never a longer glide. */
		async glide(x, y, ms = 600) {
			const from = { ...pos };
			const t0 = Date.now();
			for (;;) {
				const k = Math.min(1, (Date.now() - t0) / ms);
				const e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
				pos = { x: from.x + (x - from.x) * e, y: from.y + (y - from.y) * e };
				await page.mouse.move(pos.x, pos.y);
				if (k >= 1) break;
				await sleep(16);
			}
		},
		async park(x, y) {
			pos = { x, y };
			await page.mouse.move(x, y);
		},
		async close(out) {
			await take.castStop();
			await Promise.all(cast.writes);
			await ctx.close();
			const built = castToVideo(cast, out);
			rmSync(cast.dir, { recursive: true, force: true });
			return built;
		}
	};
	return take;
}

// ----------------------------------------------------------------- geometry

export async function boxOf(page, sel, timeout = 15_000) {
	const el = page.locator(sel).first();
	await el.waitFor({ state: 'visible', timeout });
	const b = await el.boundingBox();
	if (!b) throw new Error(`no box for ${sel}`);
	return b;
}

/**
 * A point from a target spec: {sel, dx, dy, px:[x,y]} (fractions inside the box plus an offset in
 * 1920-layout pixels, scaled), or {xy:[fx, fy]} as fractions of the viewport.
 */
export async function pointOf(take, spec) {
	if (spec.xy) return { x: spec.xy[0] * take.width, y: spec.xy[1] * take.height };
	const b = await boxOf(take.page, spec.sel);
	const [ox, oy] = spec.px ?? [0, 0];
	return { x: b.x + b.width * (spec.dx ?? 0.5) + ox * take.S, y: b.y + b.height * (spec.dy ?? 0.5) + oy * take.S };
}

/** Crop from the live layout: union of the selectors' boxes plus padding, grown to 16:9, clamped. */
export async function cropOf(take, crop) {
	if (!crop) return null;
	const boxes = [];
	for (const sel of crop.sels) boxes.push(await boxOf(take.page, sel));
	const pad = (crop.pad ?? 24) * take.S;
	let x0 = Math.min(...boxes.map((b) => b.x)) - pad;
	let y0 = Math.min(...boxes.map((b) => b.y)) - pad;
	let x1 = Math.max(...boxes.map((b) => b.x + b.width)) + pad;
	let y1 = Math.max(...boxes.map((b) => b.y + b.height)) + pad;
	let w = x1 - x0;
	let h = y1 - y0;
	// At least the output width (1600) in source pixels, so a close-up is never upscaled.
	const minW = Math.max(take.width * (crop.minFraction ?? 0), Math.min(take.width, 1600));
	if (w < minW) { x0 -= (minW - w) / 2; w = minW; }
	if (w / h > 16 / 9) { const nh = w * 9 / 16; y0 -= (nh - h) / 2; h = nh; }
	else { const nw = h * 16 / 9; x0 -= (nw - w) / 2; w = nw; }
	w = Math.min(w, take.width);
	h = Math.min(h, take.height);
	x0 = Math.max(0, Math.min(x0, take.width - w));
	y0 = Math.max(0, Math.min(y0, take.height - h));
	const even = (v) => Math.round(v / 2) * 2;
	return [even(x0), even(y0), even(w), even(h)];
}

// ----------------------------------------------------------------- expected-change checks

/** Read one value for a check: text, an attribute, a computed style, the box, or input value. */
export async function readValue(page, check) {
	const el = page.locator(check.sel).first();
	if ((await el.count()) === 0) return null;
	const how = check.read ?? 'text';
	if (how === 'visible') return await el.isVisible();
	if (how === 'count') return await page.locator(check.sel).count();
	if (how === 'text') return (await el.innerText({ timeout: 3000 }).catch(() => null))?.trim() ?? null;
	if (how === 'clock') {
		// The deck clock (elapsed, like 01:46.0) nearest above the given element, as seconds. Climbing
		// from a known control is fast; a layout selector over a 15k-row page took 30 s.
		const t = ((await el.evaluate((n) => {
			for (let a = n; a; a = a.parentElement) { const e = a.querySelector('.clocks .elapsed'); if (e) return e.textContent; }
			return '';
		}).catch(() => '')) ?? '').trim();
		const m = t.match(/(-?)(\d+):(\d+(?:\.\d+)?)/);
		return m ? (m[1] ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3])) : null;
	}
	if (how === 'value') return await el.inputValue({ timeout: 3000 }).catch(() => null);
	if (how === 'box') {
		const b = await el.boundingBox();
		return b && [Math.round(b.x), Math.round(b.y), Math.round(b.width), Math.round(b.height)].join(',');
	}
	if (how.startsWith('attr:')) return await el.getAttribute(how.slice(5));
	if (how.startsWith('style:')) {
		const prop = how.slice(6);
		return await el.evaluate((n, p) => getComputedStyle(n).getPropertyValue(p), prop);
	}
	if (how === 'subtree') {
		// Positions and transforms of the element and its descendants: catches a thumb that moved.
		return await el.evaluate((n) => [n, ...n.querySelectorAll('*')].slice(0, 60)
			.map((c) => { const r = c.getBoundingClientRect(); return `${Math.round(r.x)},${Math.round(r.y)},${getComputedStyle(c).transform}`; }).join('|'));
	}
	throw new Error(`unknown read ${how}`);
}

// ----------------------------------------------------------------- frames -> video

/** Screencast frames -> a 60 fps CFR MP4 whose t=0 is the first kept frame. */
function castToVideo(cast, out) {
	if (cast.frames.length < 2) return null;
	const lines = [];
	let maxGap = 0;
	let longGaps = 0;
	for (let i = 0; i < cast.frames.length; i++) {
		const next = cast.frames[i + 1];
		const dur = next ? next.ts - cast.frames[i].ts : 1 / 60;
		if (next) maxGap = Math.max(maxGap, dur * 1000);
		if (next && dur > (cast.loop ? 0.09 : 0.067)) longGaps++;
		lines.push(`file '${cast.frames[i].file}'`, `duration ${Math.max(dur, 0.001).toFixed(4)}`);
	}
	lines.push(`file '${cast.frames[cast.frames.length - 1].file}'`);
	const list = join(cast.dir, 'list.txt');
	writeFileSync(list, lines.join('\n') + '\n');
	execFileSync('ffmpeg', ['-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', list, '-vf', 'fps=60,format=yuv420p',
		'-c:v', 'libx264', '-preset', 'veryfast', '-crf', '17', out]);
	const seconds = cast.frames[cast.frames.length - 1].ts - cast.frames[0].ts;
	return { file: out, frames: cast.frames.length, seconds: Math.round(seconds * 100) / 100, maxGapMs: Math.round(maxGap), longGaps, t0: cast.frames[0].ts };
}
