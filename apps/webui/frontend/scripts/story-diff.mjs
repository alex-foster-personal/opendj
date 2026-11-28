#!/usr/bin/env node
// Base-vs-head pixel diff of Storybook stories for visual regression on changed files.
//
//   node scripts/story-diff.mjs --base <static> --head <static> [--out story-diff]
//        [--only-changed <file> ...] [--max-diff-ratio 0]
//
// Pairs story ids across two static Storybook builds. Verdicts: PASS, FAIL (writes a
// diff PNG), BLANK (both frames one flat color), NEW (story exists only in head).
//
// When every selected story has a frame at <build>/story-diff-frames/<id>.png (unit-test
// fixtures), those PNGs are used instead of launching Chromium.
//
// Exit 0 when every compared story is PASS; 1 when any FAIL or BLANK; 2 on setup errors.

import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { PNG } from 'pngjs';

import { blank, diffPngs } from './story-pixel-compare.mjs';
import {
	boxMoved,
	launchStorybookBrowser,
	loadStoriesMap,
	serve,
	shot
} from './storybook-static-capture.mjs';

const FRONTEND = resolve(dirname(fileURLToPath(import.meta.url)), '..');

export function parseStoryDiffArgv(argv = process.argv) {
	const positional = [];
	const onlyChanged = [];
	for (let i = 2; i < argv.length; i++) {
		const token = argv[i];
		if (token === '--only-changed') {
			while (i + 1 < argv.length && !argv[i + 1].startsWith('--')) onlyChanged.push(argv[++i]);
			continue;
		}
		if (token.startsWith('--')) continue;
		positional.push(token);
	}
	function arg(name, fallback) {
		const i = argv.indexOf(`--${name}`);
		return i >= 0 ? argv[i + 1] : fallback;
	}
	if (argv.includes('--max-diff'))
		return { error: '--max-diff was renamed --max-diff-ratio (a 0..1 share of pixels)' };
	const maxDiff = Number(arg('max-diff-ratio', '0'));
	if (!Number.isFinite(maxDiff) || maxDiff < 0 || maxDiff > 1) {
		return {
			error: `--max-diff-ratio must be a number from 0 to 1, got ${arg('max-diff-ratio', '0')}`
		};
	}
	return {
		baseDir: resolve(FRONTEND, arg('base', positional[0] ?? 'storybook-static-base')),
		headDir: resolve(FRONTEND, arg('head', positional[1] ?? 'storybook-static')),
		outDir: resolve(FRONTEND, arg('out', 'story-diff')),
		onlyChanged,
		maxDiff
	};
}

/** Repo-relative or frontend paths to the paths Storybook lists on a story entry. */
export function pathsForStory(entry) {
	const stem = entry.importPath.replace(/^\.\//, '');
	const base = stem.replace(/\.stories\.(ts|tsx)$/, '');
	return [stem, `${base}.svelte`, `${base}.tsx`, `${base}.contract.ts`, `${base}.svelte.ts`];
}

export function normalizeChangedPath(file) {
	const n = file.replace(/\\/g, '/');
	const fromRepo = n.match(/(?:^|\/)apps\/webui\/frontend\/(.+)$/);
	if (fromRepo) return fromRepo[1];
	return n.replace(/^\.\//, '');
}

export function storyTouchesChanged(entry, changedFiles) {
	if (changedFiles.length === 0) return true;
	const touched = new Set(pathsForStory(entry));
	const norms = changedFiles.map(normalizeChangedPath);
	return norms.some((changed) => touched.has(changed));
}

function frameFromDisk(buildDir, id) {
	const file = join(buildDir, 'story-diff-frames', `${id}.png`);
	if (!existsSync(file)) return null;
	return { png: PNG.sync.read(readFileSync(file)), box: null, tags: [] };
}

export function compareStoryFrames(base, head, { maxDiff = 0 } = {}) {
	if (base.error || head.error) {
		return {
			verdict: 'FAIL',
			note: `story errored: ${base.error ? 'base ' + base.error : 'head ' + head.error}`
		};
	}
	const moved = boxMoved(base.box, head.box);
	if (moved) return { verdict: 'FAIL', note: moved };
	const d = diffPngs(base.png, head.png);
	if (d.ratio === 0 && blank(base.png)) {
		return { verdict: 'BLANK', note: 'both renders are a single flat color; compared nothing' };
	}
	const ok = d.ratio <= maxDiff;
	return {
		verdict: ok ? 'PASS' : 'FAIL',
		note: `${(d.ratio * 100).toFixed(3)}% pixels differ`,
		diffPng: ok ? null : d.png
	};
}

function selectStoryIds(base, head, changedFiles) {
	const ids = new Set();
	for (const [id, entry] of head) {
		if (!storyTouchesChanged(entry, changedFiles)) continue;
		ids.add(id);
	}
	for (const [id, entry] of base) {
		if (!head.has(id) && storyTouchesChanged(entry, changedFiles)) ids.add(id);
	}
	return [...ids].sort((a, b) => a.localeCompare(b));
}

async function captureFrame(page, baseUrl, buildDir, id) {
	const disk = frameFromDisk(buildDir, id);
	if (disk) return disk;
	if (!page) throw new Error(`no frame for ${id} in ${buildDir} and Chromium was not started`);
	return shot(page, baseUrl, id);
}

export async function runStoryDiff(options) {
	const base = loadStoriesMap(options.baseDir);
	const head = loadStoriesMap(options.headDir);
	if (!base)
		return { exit: 2, stderr: `[UNKNOWN] ${join(options.baseDir, 'index.json')} not found` };
	if (!head)
		return { exit: 2, stderr: `[UNKNOWN] ${join(options.headDir, 'index.json')} not found` };

	const ids = selectStoryIds(base, head, options.onlyChanged ?? []);
	const rows = [];
	mkdirSync(options.outDir, { recursive: true });

	const needsBrowser = ids.some(
		(id) =>
			head.has(id) &&
			base.has(id) &&
			(!frameFromDisk(options.baseDir, id) || !frameFromDisk(options.headDir, id))
	);

	let browser;
	let page;
	let bSrv;
	let hSrv;
	let bBase;
	let hBase;

	if (needsBrowser) {
		[bSrv, hSrv] = await Promise.all([serve(options.baseDir), serve(options.headDir)]);
		bBase = `http://127.0.0.1:${bSrv.address().port}`;
		hBase = `http://127.0.0.1:${hSrv.address().port}`;
		try {
			browser = await launchStorybookBrowser();
		} catch (error) {
			bSrv.close();
			hSrv.close();
			return {
				exit: 2,
				stderr: `[UNKNOWN] chromium did not launch: ${error.message.split('\n')[0]}`
			};
		}
		page = await browser.newPage({ viewport: { width: 800, height: 400 }, deviceScaleFactor: 1 });
	}

	try {
		for (const id of ids) {
			if (head.has(id) && !base.has(id)) {
				rows.push({ id, verdict: 'NEW', note: head.get(id).importPath });
				continue;
			}
			if (base.has(id) && !head.has(id)) {
				rows.push({ id, verdict: 'FAIL', note: 'story missing from head build' });
				continue;
			}
			const b = await captureFrame(page, bBase, options.baseDir, id);
			const h = await captureFrame(page, hBase, options.headDir, id);
			const result = compareStoryFrames(b, h, { maxDiff: options.maxDiff });
			if (result.verdict === 'FAIL' && b.png && h.png) {
				writeFileSync(join(options.outDir, `${id}.base.png`), PNG.sync.write(b.png));
				writeFileSync(join(options.outDir, `${id}.head.png`), PNG.sync.write(h.png));
				if (result.diffPng)
					writeFileSync(join(options.outDir, `${id}.diff.png`), PNG.sync.write(result.diffPng));
			}
			rows.push({ id, verdict: result.verdict, note: result.note });
		}
	} finally {
		if (browser) await browser.close();
		if (bSrv) bSrv.close();
		if (hSrv) hSrv.close();
	}

	const count = (v) => rows.filter((r) => r.verdict === v).length;
	const summary = {
		pass: count('PASS'),
		fail: count('FAIL'),
		blank: count('BLANK'),
		new: count('NEW')
	};
	writeFileSync(join(options.outDir, 'report.json'), JSON.stringify({ summary, rows }, null, '\t'));

	const lines = rows.map((r) => `[${r.verdict}] ${r.id}: ${r.note}`);
	const fail = summary.fail + summary.blank > 0;
	return {
		exit: ids.length === 0 ? 2 : fail ? 1 : 0,
		stdout: [...lines, `[summary] ${JSON.stringify(summary)}`].join('\n') + '\n',
		stderr: ids.length === 0 ? '[UNKNOWN] no story matched the selection\n' : '',
		rows,
		summary
	};
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
	const parsed = parseStoryDiffArgv();
	if (parsed.error) {
		console.error(`[UNKNOWN] ${parsed.error}`);
		process.exit(2);
	}
	const result = await runStoryDiff(parsed);
	if (result.stdout) process.stdout.write(result.stdout);
	if (result.stderr) process.stderr.write(result.stderr);
	process.exit(result.exit);
}
