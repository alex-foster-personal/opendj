// requirement: none (story-diff base-vs-head previews, #9424)
//
// Regression lines:
// - if identical base/head frames do not PASS then unchanged stories false-fail
// - if a one-pixel color change does not FAIL with a diff PNG then regressions hide
// - if a head-only story is FAIL instead of NEW then new stories block merges wrongly

import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { PNG } from 'pngjs';

import {
	compareStoryFrames,
	normalizeChangedPath,
	pathsForStory,
	runStoryDiff,
	storyTouchesChanged
} from '../../scripts/story-diff.mjs';

const SCRIPT = fileURLToPath(new URL('../../scripts/story-diff.mjs', import.meta.url));

function solidPng(width, height, rgba) {
	const png = new PNG({ width, height });
	for (let i = 0; i < png.data.length; i += 4) {
		png.data[i] = rgba[0];
		png.data[i + 1] = rgba[1];
		png.data[i + 2] = rgba[2];
		png.data[i + 3] = rgba[3];
	}
	return png;
}

function checkerPng(size, a, b) {
	const png = new PNG({ width: size, height: size });
	for (let y = 0; y < size; y++) {
		for (let x = 0; x < size; x++) {
			const i = (size * y + x) << 2;
			const c = (x + y) % 2 === 0 ? a : b;
			png.data[i] = c[0];
			png.data[i + 1] = c[1];
			png.data[i + 2] = c[2];
			png.data[i + 3] = c[3];
		}
	}
	return png;
}

function writeIndex(root, stories) {
	writeFileSync(
		join(root, 'index.json'),
		JSON.stringify({
			entries: Object.fromEntries(
				stories.map((s) => [
					s.id,
					{ type: 'story', id: s.id, importPath: s.importPath, title: s.title, name: s.name }
				])
			)
		})
	);
}

function writeFrame(root, id, png) {
	const dir = join(root, 'story-diff-frames');
	mkdirSync(dir, { recursive: true });
	writeFileSync(join(dir, `${id}.png`), PNG.sync.write(png));
}

function buildPair(t, { headStories, headFrames }) {
	const baseRoot = mkdtempSync(join(tmpdir(), 'story-diff-base-'));
	const headRoot = mkdtempSync(join(tmpdir(), 'story-diff-head-'));
	const outRoot = mkdtempSync(join(tmpdir(), 'story-diff-out-'));
	t.after(() => {
		rmSync(baseRoot, { recursive: true, force: true });
		rmSync(headRoot, { recursive: true, force: true });
		rmSync(outRoot, { recursive: true, force: true });
	});
	const baseStories = headStories.filter((s) => s.id !== 'fixture--new');
	writeIndex(baseRoot, baseStories);
	writeIndex(headRoot, headStories);
	for (const story of baseStories) {
		writeFrame(baseRoot, story.id, headFrames[story.id]);
	}
	for (const story of headStories) {
		writeFrame(headRoot, story.id, headFrames[story.id]);
	}
	return { baseRoot, headRoot, outRoot };
}

const STORIES = [
	{
		id: 'fixture--alpha',
		importPath: './src/lib/fixture/Alpha.stories.ts',
		title: 'Fixture/Alpha',
		name: 'Alpha'
	},
	{
		id: 'fixture--beta',
		importPath: './src/lib/fixture/Beta.stories.ts',
		title: 'Fixture/Beta',
		name: 'Beta'
	}
];

test('identical two-story fixture builds give all PASS', async (t) => {
	const png = checkerPng(4, [20, 40, 60, 255], [200, 100, 50, 255]);
	const frames = { 'fixture--alpha': png, 'fixture--beta': png };
	const { baseRoot, headRoot, outRoot } = buildPair(t, {
		headStories: STORIES,
		headFrames: frames
	});
	const result = await runStoryDiff({
		baseDir: baseRoot,
		headDir: headRoot,
		outDir: outRoot,
		onlyChanged: [],
		maxDiff: 0
	});
	assert.equal(result.exit, 0, result.stderr);
	assert.deepEqual(result.summary, { pass: 2, fail: 0, blank: 0, new: 0 });
});

test('a one-pixel colour change FAILs with a diff PNG path', async (t) => {
	const basePng = checkerPng(8, [10, 20, 30, 255], [20, 30, 40, 255]);
	const headPng = PNG.sync.read(PNG.sync.write(basePng));
	headPng.data[0] = 200;
	headPng.data[1] = 100;
	headPng.data[2] = 50;
	const frames = {
		'fixture--alpha': basePng,
		'fixture--beta': basePng
	};
	const headFrames = {
		'fixture--alpha': headPng,
		'fixture--beta': PNG.sync.read(PNG.sync.write(basePng))
	};
	const baseRoot = mkdtempSync(join(tmpdir(), 'story-diff-base-'));
	const headRoot = mkdtempSync(join(tmpdir(), 'story-diff-head-'));
	const outRoot = mkdtempSync(join(tmpdir(), 'story-diff-out-'));
	t.after(() => {
		rmSync(baseRoot, { recursive: true, force: true });
		rmSync(headRoot, { recursive: true, force: true });
		rmSync(outRoot, { recursive: true, force: true });
	});
	writeIndex(baseRoot, STORIES);
	writeIndex(headRoot, STORIES);
	writeFrame(baseRoot, 'fixture--alpha', frames['fixture--alpha']);
	writeFrame(baseRoot, 'fixture--beta', frames['fixture--beta']);
	writeFrame(headRoot, 'fixture--alpha', headFrames['fixture--alpha']);
	writeFrame(headRoot, 'fixture--beta', headFrames['fixture--beta']);
	const result = await runStoryDiff({
		baseDir: baseRoot,
		headDir: headRoot,
		outDir: outRoot,
		onlyChanged: [],
		maxDiff: 0
	});
	assert.equal(result.exit, 1);
	const row = result.rows.find((r) => r.id === 'fixture--alpha');
	assert.equal(row.verdict, 'FAIL');
	const diffPath = join(outRoot, 'fixture--alpha.diff.png');
	assert.ok(readFileSync(diffPath));
});

test('a head-only story is NEW, not FAIL', async (t) => {
	const png = checkerPng(4, [128, 64, 32, 255], [32, 64, 128, 255]);
	const headStories = [
		...STORIES,
		{
			id: 'fixture--new',
			importPath: './src/lib/fixture/New.stories.ts',
			title: 'Fixture/New',
			name: 'New'
		}
	];
	const frames = { 'fixture--alpha': png, 'fixture--beta': png, 'fixture--new': png };
	const { baseRoot, headRoot, outRoot } = buildPair(t, { headStories, headFrames: frames });
	const result = await runStoryDiff({
		baseDir: baseRoot,
		headDir: headRoot,
		outDir: outRoot,
		onlyChanged: ['apps/webui/frontend/src/lib/fixture/New.stories.ts'],
		maxDiff: 0
	});
	assert.equal(result.exit, 0);
	const row = result.rows.find((r) => r.id === 'fixture--new');
	assert.equal(row.verdict, 'NEW');
	assert.notEqual(row.verdict, 'FAIL');
});

test('compareStoryFrames reports BLANK for matching flat fills', () => {
	const png = solidPng(2, 2, [5, 5, 5, 255]);
	const verdict = compareStoryFrames(
		{ png, box: null, tags: [] },
		{ png, box: null, tags: [] },
		{ maxDiff: 0 }
	);
	assert.equal(verdict.verdict, 'BLANK');
});

test('storyTouchesChanged honors --only-changed paths', () => {
	const entry = { importPath: './src/lib/fixture/Alpha.stories.ts' };
	assert.equal(storyTouchesChanged(entry, []), true);
	assert.equal(
		storyTouchesChanged(entry, ['apps/webui/frontend/src/lib/fixture/Alpha.stories.ts']),
		true
	);
	assert.equal(
		storyTouchesChanged(entry, ['apps/webui/frontend/src/lib/fixture/Alpha.svelte']),
		true
	);
	assert.equal(
		storyTouchesChanged(entry, ['apps/webui/frontend/src/lib/other/Other.svelte']),
		false
	);
	assert.equal(
		normalizeChangedPath('apps/webui/frontend/src/lib/fixture/Alpha.stories.ts'),
		'src/lib/fixture/Alpha.stories.ts'
	);
	assert.deepEqual(pathsForStory(entry), [
		'src/lib/fixture/Alpha.stories.ts',
		'src/lib/fixture/Alpha.svelte',
		'src/lib/fixture/Alpha.tsx',
		'src/lib/fixture/Alpha.contract.ts',
		'src/lib/fixture/Alpha.svelte.ts'
	]);
});

test('story-diff refuses the old --max-diff name', () => {
	const run = spawnSync(process.execPath, [SCRIPT, '--max-diff', '0'], { encoding: 'utf8' });
	assert.equal(run.status, 2);
	assert.match(run.stderr, /--max-diff was renamed --max-diff-ratio/);
});
