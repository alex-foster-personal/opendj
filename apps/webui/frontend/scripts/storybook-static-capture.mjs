import { createReadStream, existsSync, readFileSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, isAbsolute, join, relative, resolve, sep } from 'node:path';

import { chromium } from 'playwright';
import { PNG } from 'pngjs';

const TYPES = {
	'.html': 'text/html',
	'.js': 'text/javascript',
	'.mjs': 'text/javascript',
	'.css': 'text/css',
	'.json': 'application/json',
	'.svg': 'image/svg+xml',
	'.woff2': 'font/woff2',
	'.png': 'image/png'
};

export function loadStoriesMap(dir) {
	const file = join(dir, 'index.json');
	if (!existsSync(file)) return null;
	const entries = Object.values(JSON.parse(readFileSync(file, 'utf8')).entries);
	return new Map(entries.filter((e) => e.type === 'story').map((e) => [e.id, e]));
}

export function serve(root) {
	const server = createServer((req, res) => {
		const path = decodeURIComponent(new URL(req.url, 'http://x').pathname);
		let file = resolve(root, `.${path}`);
		const rel = relative(root, file);
		if (rel === '..' || rel.startsWith(`..${sep}`) || isAbsolute(rel))
			return void res.writeHead(403).end();
		if (existsSync(file) && statSync(file).isDirectory()) file = join(file, 'index.html');
		if (!existsSync(file)) return void res.writeHead(404).end();
		res.writeHead(200, { 'content-type': TYPES[extname(file)] ?? 'application/octet-stream' });
		createReadStream(file).pipe(res);
	});
	return new Promise((ok) => server.listen(0, '127.0.0.1', () => ok(server)));
}

export async function shot(page, base, id) {
	await page.goto(`${base}/iframe.html?id=${encodeURIComponent(id)}&viewMode=story`);
	await page.waitForFunction(
		() => {
			const phase = window.__STORYBOOK_PREVIEW__?.currentRender?.phase;
			return (
				['completed', 'finished', 'errored', 'aborted'].includes(phase) ||
				document.body.classList.contains('sb-show-errordisplay')
			);
		},
		null,
		{ timeout: 20000 }
	);
	if (await page.evaluate(() => document.body.classList.contains('sb-show-errordisplay'))) {
		return {
			error: (
				await page
					.locator('#error-message')
					.innerText()
					.catch(() => 'story errored')
			).trim()
		};
	}
	const phase = await page.evaluate(() => window.__STORYBOOK_PREVIEW__?.currentRender?.phase);
	if (phase === 'errored' || phase === 'aborted')
		return { error: `render phase ${phase} (play failed or was cut short)` };
	const tags = await page.evaluate(
		() => window.__STORYBOOK_PREVIEW__?.currentRender?.story?.tags ?? null
	);
	if (!Array.isArray(tags)) return { error: 'the preview exposed no story tags' };
	await page.evaluate(() => document.fonts.ready);
	await page.mouse.move(0, 0);
	await page.waitForTimeout(150);
	const clip = await page.evaluate(() => {
		for (const a of document.getAnimations()) {
			try {
				a.finish();
			} catch (error) {
				if (!(error instanceof DOMException && error.name === 'InvalidStateError')) throw error;
				a.cancel();
			}
		}
		const root = document.querySelector('#storybook-root') ?? document.body;
		let x0 = Infinity,
			y0 = Infinity,
			x1 = -Infinity,
			y1 = -Infinity;
		for (const el of root.querySelectorAll('*')) {
			const r = el.getBoundingClientRect();
			if (r.width === 0 || r.height === 0) continue;
			x0 = Math.min(x0, r.left);
			y0 = Math.min(y0, r.top);
			x1 = Math.max(x1, r.right);
			y1 = Math.max(y1, r.bottom);
		}
		if (x0 === Infinity) return null;
		const vw = window.innerWidth,
			vh = window.innerHeight;
		const x = Math.max(0, Math.floor(x0) - 4),
			y = Math.max(0, Math.floor(y0) - 4);
		return {
			x,
			y,
			width: Math.min(vw, Math.ceil(x1) + 4) - x,
			height: Math.min(vh, Math.ceil(y1) + 4) - y
		};
	});
	const used = clip && clip.width > 0 && clip.height > 0 ? clip : null;
	return {
		png: PNG.sync.read(
			await page.screenshot({ animations: 'disabled', ...(used ? { clip: used } : {}) })
		),
		box: used,
		tags
	};
}

export function boxMoved(a, b, labels = ['base', 'head']) {
	if (!a && !b) return null;
	const fmt = (box) => (box ? `(${box.x},${box.y})` : 'the whole viewport');
	if (!a || !b || a.x !== b.x || a.y !== b.y) {
		return `drawn box starts at ${fmt(a)} in ${labels[0]} but ${fmt(b)} in ${labels[1]}`;
	}
	return null;
}

export async function launchStorybookBrowser() {
	return chromium.launch(
		process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH } : {}
	);
}
