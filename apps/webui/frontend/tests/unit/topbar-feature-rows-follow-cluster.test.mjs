/**
 * Issue #11516 / #9330: feature-icon overflow rows and menu use fixed coordinates from
 * the cluster rect; the placement effect must re-run when the top bar layout moves
 * the cluster.
 *
 * requirement: FICON-9516
 * requirement: FICON-14921
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { transformSync } from 'esbuild';
import { compile } from 'svelte/compiler';

import { loadTypeScriptModule } from './load-typescript.mjs';

const filename = fileURLToPath(
	new URL('../../src/lib/components/rb/TopBar.svelte', import.meta.url)
);
const source = readFileSync(filename, 'utf8');
const { clampToViewport } = await loadTypeScriptModule('src/lib/ui/clamp-to-viewport.ts');

function matchBrace(openBraceIdx) {
	let depth = 0;
	for (let i = openBraceIdx; i < source.length; i++) {
		if (source[i] === '{') depth++;
		else if (source[i] === '}') {
			depth -= 1;
			if (depth === 0) return i;
		}
	}
	throw new Error('unbalanced braces');
}

/** Extract `function NAME(...) { ... }` verbatim. */
function extractFunction(name) {
	const m = new RegExp(`(async\\s+)?function\\s+${name}\\s*\\(`).exec(source);
	assert.ok(m, `${name} not found`);
	const braceStart = source.indexOf('{', m.index);
	const braceEnd = matchBrace(braceStart);
	return source.slice(m.index, braceEnd + 1);
}

/** Extract the `$effect(() => { ... })` arrow whose block contains `anchor`. */
function extractEffectArrow(anchor) {
	const anchorIdx = source.indexOf(anchor);
	assert.notEqual(anchorIdx, -1, `${anchor} not found`);
	const header = '$effect(() => {';
	const headerStart = source.lastIndexOf(header, anchorIdx);
	assert.notEqual(headerStart, -1, `${header} not found before anchor`);
	const braceStart = headerStart + header.length - 1;
	const braceEnd = matchBrace(braceStart);
	return source.slice(headerStart + '$effect('.length, braceEnd + 1);
}

function compileTs(code) {
	return transformSync(code, { loader: 'ts' }).code;
}

const placeExtraSrc = compileTs(extractFunction('_placeFeatureExtra'));
const placeMenuSrc = compileTs(extractFunction('_placeFeatureMenu'));
const effectArrowSrc = compileTs(extractEffectArrow('_placeFeatureExtra();'));

class RecordingResizeObserver {
	/** @param {() => void} cb */
	constructor(cb) {
		/** @type {() => void} */
		this._cb = cb;
		/** @type {unknown[]} */
		this.targets = [];
		this.disconnected = false;
	}
	/** @param {unknown} target */
	observe(target) {
		this.targets.push(target);
	}
	disconnect() {
		this.disconnected = true;
	}
}

class RecordingMutationObserver {
	/** @param {() => void} cb */
	constructor(cb) {
		/** @type {() => void} */
		this._cb = cb;
		/** @type {unknown | null} */
		this.observed = null;
		/** @type {MutationObserverInit | null} */
		this.options = null;
		this.disconnected = false;
	}
	/** @param {unknown} target @param {MutationObserverInit} options */
	observe(target, options) {
		this.observed = target;
		this.options = options;
	}
	disconnect() {
		this.disconnected = true;
	}
}

/**
 * @param {{
 *   singleClick?: () => boolean;
 *   menuOpen?: boolean;
 *   clusterRect: { left: number; bottom: number; width?: number; height?: number; top?: number; right?: number };
 *   extraRect?: { left: number; bottom: number; height: number; width?: number; top?: number; right?: number } | null;
 *   menuRect?: { width: number; height: number };
 * }} opts
 */
function runPlacementHarness(opts) {
	const clusterRect = {
		top: 12,
		right: 210,
		width: 10,
		height: 28,
		...opts.clusterRect
	};
	const cluster = {
		getBoundingClientRect() {
			return { ...clusterRect };
		}
	};
	const sibling = {
		getBoundingClientRect() {
			return { left: 0, bottom: 40, width: 100, height: 28, top: 12, right: 100 };
		}
	};
	const row = { children: [sibling, cluster] };

	const extraBox = opts.extraRect ?? {
		left: clusterRect.left,
		bottom: clusterRect.bottom + 30,
		height: 28,
		width: 10,
		top: clusterRect.bottom + 2,
		right: clusterRect.left + 10
	};
	const extraEl = {
		getBoundingClientRect() {
			return { ...extraBox };
		}
	};
	const featureIconsEl = {
		querySelector(sel) {
			return sel === '.icon-cluster-extra' ? extraEl : null;
		}
	};

	const menuBox = opts.menuRect ?? { width: 180, height: 120 };
	const featureMenuEl = {
		getBoundingClientRect() {
			return { ...menuBox, left: 0, top: 0, right: menuBox.width, bottom: menuBox.height };
		}
	};

	const resizeListeners = [];
	const fakeWindow = {
		innerWidth: 1200,
		innerHeight: 800,
		addEventListener(type, fn) {
			if (type === 'resize') resizeListeners.push(fn);
		},
		removeEventListener(type, fn) {
			const i = resizeListeners.indexOf(fn);
			if (i !== -1) resizeListeners.splice(i, 1);
		}
	};

	/** @type {{ instance?: RecordingResizeObserver }} */
	const roBox = {};
	/** @type {{ instance?: RecordingMutationObserver }} */
	const moBox = {};

	const harness = new Function(
		'_cluster',
		'_row',
		'_featureIconsEl',
		'_featureMenuEl',
		'featureIconSingleClick',
		'initialMenuOpen',
		'ResizeObserver',
		'MutationObserver',
		'window',
		'tick',
		'clampToViewport',
		`const iconClusterEl = _cluster;
const topBarRowEl = _row;
const featureIconsEl = _featureIconsEl;
let featureMenuEl = _featureMenuEl;
${placeExtraSrc}
${placeMenuSrc}
let featureExtraStyle = 'visibility:hidden';
let featureMenuStyle = '';
let featureMenuOpen = initialMenuOpen;
const __effect__ = ${effectArrowSrc};
const cleanup = __effect__();
return {
  cleanup,
  get extraStyle() { return featureExtraStyle; },
  get menuStyle() { return featureMenuStyle; },
  get menuOpen() { return featureMenuOpen; }
};`
	);

	class HarnessResizeObserver extends RecordingResizeObserver {
		constructor(cb) {
			super(cb);
			roBox.instance = this;
		}
	}

	class HarnessMutationObserver extends RecordingMutationObserver {
		constructor(cb) {
			super(cb);
			moBox.instance = this;
		}
	}

	const out = harness(
		cluster,
		row,
		featureIconsEl,
		featureMenuEl,
		opts.singleClick ?? (() => false),
		opts.menuOpen ?? false,
		HarnessResizeObserver,
		HarnessMutationObserver,
		fakeWindow,
		async () => {},
		clampToViewport
	);

	return {
		out,
		clusterRect,
		ro: roBox.instance,
		mo: moBox.instance,
		resizeListeners,
		sibling,
		row,
		cluster
	};
}

test('TopBar.svelte still compiles', () => {
	compile(source, { filename, generate: 'client' });
});

test('[if] overflow rows are shown and a sibling shift moves the cluster [then] extra left follows, [else stop]', () => {
	const { out, clusterRect, ro } = runPlacementHarness({
		clusterRect: { left: 200, bottom: 40 }
	});
	assert.ok(ro, 'ResizeObserver was constructed');
	assert.match(out.extraStyle, /^left:200px;/, 'initial placement uses cluster left');
	clusterRect.left = 260;
	ro._cb();
	assert.match(
		out.extraStyle,
		/^left:260px;/,
		'callback re-reads cluster rect after sibling-driven shift'
	);
});

test('[if] the feature menu is open and layout moves the cluster [then] menu left is re-measured, [else stop]', async () => {
	const { out, clusterRect, ro } = runPlacementHarness({
		clusterRect: { left: 300, bottom: 50 },
		menuOpen: true,
		extraRect: { left: 300, bottom: 82, height: 28, top: 54, right: 310, width: 10 }
	});
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.match(out.menuStyle, /^left:300px;/, 'menu anchors to cluster left');
	clusterRect.left = 360;
	ro._cb();
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.match(out.menuStyle, /^left:360px;/, 'open menu follows cluster after layout shift');
});

test('[if] only the window resizes [then] overflow rows still follow the cluster, [else stop]', () => {
	const { out, clusterRect, resizeListeners } = runPlacementHarness({
		clusterRect: { left: 180, bottom: 36 }
	});
	assert.equal(resizeListeners.length, 1);
	assert.match(out.extraStyle, /^left:180px;/);
	clusterRect.left = 220;
	resizeListeners[0]();
	assert.match(
		out.extraStyle,
		/^left:220px;/,
		'window resize path re-places from live cluster rect'
	);
});

test('[if] feature_icon_single_click is on [then] placement still updates extra rows, [else stop]', () => {
	const { out, clusterRect, ro } = runPlacementHarness({
		singleClick: () => true,
		clusterRect: { left: 140, bottom: 30 }
	});
	assert.equal(out.menuOpen, false, 'single-click mode clears the menu');
	assert.match(out.extraStyle, /^left:140px;/);
	clusterRect.left = 190;
	ro._cb();
	assert.match(
		out.extraStyle,
		/^left:190px;/,
		'single-click mode still runs _placeFeatureExtra on layout shifts'
	);
});

test('placement effect observes cluster, top-bar row, row children; teardown disconnects observers', () => {
	const { out, ro, mo, resizeListeners, cluster, row, sibling } = runPlacementHarness({
		clusterRect: { left: 200, bottom: 40 }
	});
	assert.ok(ro);
	assert.ok(mo);
	assert.ok(ro.targets.includes(cluster), 'observed icon cluster');
	assert.ok(ro.targets.includes(row), 'observed top-bar row');
	assert.ok(ro.targets.includes(sibling), 'observed a row child');
	assert.strictEqual(mo.observed, row);
	assert.deepEqual(mo.options, { childList: true });
	const cleanup = out.cleanup;
	assert.equal(typeof cleanup, 'function');
	cleanup();
	assert.equal(ro.disconnected, true);
	assert.equal(mo.disconnected, true);
	assert.equal(resizeListeners.length, 0);
});
