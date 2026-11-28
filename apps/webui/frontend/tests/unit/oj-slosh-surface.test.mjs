/**
 * requirement: OJ-16466
 *
 * [if] OJ's juice rests, slides or is clicked away from [then] it is orange, sloshes, shrinks, [else stop].
 *
 * Regression lines:
 * - if the pixel juice is not orange and half full at rest, with pulp, then broken
 * - if fizz is drawn while the motion policy is still then broken
 * - if a slide leaves the surface level, or it is not level again after the slosh, then broken
 * - if a slow move sloshes as hard as a fast slide then broken
 * - if pressing outside an undocked panel does not shrink it to the popover then broken
 */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { readFrontendSource } from './engine-source.mjs';
import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';
import { bundleOjGlassClient } from './mount-svelte-client.mjs';
import { installQualityBadgeDom } from './quality-badge-client-harness.mjs';

const FULL = { idleGestures: true, bubbles: true, fillMode: 'animated' };
const STILL = { idleGestures: false, bubbles: false, fillMode: 'static' };

let variants;
let slosh;
let toggle;
let ssr;
let client;
let teardownDom;
let realCustomEvent;

before(async () => {
	variants = await loadTypeScriptModule('src/lib/components/assistant/oj-glass-variants.ts');
	slosh = await loadTypeScriptModule('src/lib/components/assistant/oj-slosh.ts');
	toggle = await loadTypeScriptModule('src/lib/assistant/oj-sidebar-toggle.ts');
	ssr = await loadSvelteSsrModule(
		[
			"export { default as OjGlass } from '$lib/components/assistant/OjGlass.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
	teardownDom = installQualityBadgeDom();
	realCustomEvent = globalThis.CustomEvent;
	globalThis.CustomEvent = class {
		constructor(type, init) {
			this.type = type;
			this.detail = init?.detail;
		}
	};
	client = await bundleOjGlassClient();
});

after(() => {
	globalThis.CustomEvent = realCustomEvent;
	teardownDom?.();
});

/** Hue in degrees of a #rrggbb color. */
function hue(hex) {
	const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
	const max = Math.max(r, g, b);
	const min = Math.min(r, g, b);
	if (max === min) return 0;
	if (max === r) return (60 * ((g - b) / (max - min)) + 360) % 360;
	if (max === g) return 60 * ((b - r) / (max - min)) + 120;
	return 60 * ((r - g) / (max - min)) + 240;
}

//----- at rest: orange, half full, pulp, fizz only while motion is on

test('OJ-16466: if the pixel juice is not a rich orange resting half full then broken', () => {
	const v = variants.OJ_GLASS_VARIANTS.pixel;
	const full = (v.floor - v.surface) / (v.floor - v.rim);
	assert.equal(full, 0.5, `half full, got ${full}`);
	for (const c of [v.juiceColor, v.juiceDeep]) {
		const h = hue(c);
		assert.ok(h >= 20 && h <= 34, `${c} is orange (hue ${h.toFixed(1)}), not yellow or red`);
	}
	assert.ok(hue(v.juiceColor) < hue('#ff9a1f'), 'more orange than Wave 1');
});

test('OJ-16466: if pulp is missing, or fizz shows under a still policy, then broken', () => {
	const live = ssr.render(ssr.OjGlass, { props: { state: 'idle', policy: FULL, size: 48 } }).body;
	const still = ssr.render(ssr.OjGlass, { props: { state: 'idle', policy: STILL, size: 48 } }).body;
	const count = (html, attr) => (html.match(new RegExp(attr, 'g')) ?? []).length;
	assert.equal(count(live, 'data-oj-pulp'), variants.OJ_PIXEL_PULP.length);
	assert.equal(count(still, 'data-oj-pulp'), variants.OJ_PIXEL_PULP.length, 'pulp is static');
	assert.equal(count(live, 'data-oj-fizz'), variants.OJ_PIXEL_FIZZ.length);
	assert.equal(count(still, 'data-oj-fizz'), 0, 'no fizz while a deck plays or Reduce Motion');
	assert.ok(variants.OJ_PIXEL_FIZZ.length >= 6 && variants.OJ_PIXEL_PULP.length >= 6);
});

//----- the surface: a few control points on two damped springs

test('OJ-16466: if the surface frames do not leave level, tip against travel and settle then broken', () => {
	const frames = slosh.ojSurfaceFrames(-1, 1);
	assert.equal(frames.length, slosh.OJ_SLOSH_FRAMES + 1);
	assert.ok(frames.every((f) => f.length === slosh.OJ_SURFACE_POINTS));
	assert.deepEqual(frames[0], [0, 0, 0, 0], 'starts level');
	assert.deepEqual(frames.at(-1), [0, 0, 0, 0], 'ends level');
	const peak = Math.max(...frames.flat().map(Math.abs));
	assert.ok(peak >= 12, `a visible slosh, peak ${peak}px`);
	// Travelling left, the juice piles up on the right (negative y is up).
	const firstMoving = frames.find((f) => f.some((y) => y !== 0));
	assert.ok(firstMoving.at(-1) < firstMoving[0], `right edge up first: ${firstMoving}`);
	// Pulp sits below the deepest dip so the slosh never strands a fleck above the surface.
	const minPulp = Math.min(...variants.OJ_PIXEL_PULP.map(([, y]) => y));
	const minFizz = Math.min(...variants.OJ_PIXEL_FIZZ.map(([, y]) => y)) - variants.OJ_FIZZ_RISE_PX;
	assert.ok(
		peak + 4 < Math.min(minPulp, minFizz),
		`peak ${peak} clears pulp ${minPulp}, fizz ${minFizz}`
	);
});

test('OJ-16466: if a slow move sloshes as hard as a fast slide then broken', () => {
	assert.equal(slosh.ojSloshAmp(slosh.OJ_SLIDE_SPEED), 1);
	assert.equal(slosh.ojSloshAmp(100), 1, 'clamped');
	assert.equal(slosh.ojSloshAmp(0), slosh.OJ_SLOSH_MIN_AMP, 'a drop still sloshes a little');
	const peak = (amp) => Math.max(...slosh.ojSurfaceFrames(1, amp).flat().map(Math.abs));
	assert.ok(peak(slosh.ojSloshAmp(0.4)) < peak(1) * 0.6, 'a slow drag is gentler');
	assert.throws(() => slosh.ojSloshAmp(Number.NaN), RangeError);
});

test('OJ-16466: if the level path is not flat at the surface, or offsets do not step it, then broken', () => {
	const flat = slosh.ojPixelSurfacePath(null, 80, 24, 96, 168);
	assert.equal(
		flat,
		'M24 168' +
			' V80 H32 V80 H40 V80 H48 V80 H56 V80 H64 V80 H72 V80 H80 V80 H88 V80 H96' +
			' V168 Z'
	);
	const tipped = slosh.ojPixelSurfacePath([8, 4, -4, -8], 80, 24, 96, 168);
	const ys = [...tipped.matchAll(/V(\d+) H/g)].map((m) => Number(m[1]));
	assert.equal(ys.length, 9);
	assert.ok(ys[0] > ys.at(-1), `left low, right high: ${ys}`);
	assert.ok(
		ys.every((y) => y % 4 === 0),
		'snapped to the art grid'
	);
});

//----- live glass: a kick plays the frames, then rests

function mountGlass(t, props) {
	const host = document.createElement('div');
	document.body.appendChild(host);
	const instance = client.mount(client.OjGlass, { target: host, props });
	client.flushSync();
	t.after(() => {
		client.unmount(instance);
		host.remove();
	});
	return host;
}

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

test('OJ-16466: if a slide does not lay out moving surface frames, then clear them, then broken', async (t) => {
	const live = mountGlass(t, { state: 'idle', policy: FULL, size: 48, sloshTarget: 'panel' });
	const still = mountGlass(t, { state: 'idle', policy: STILL, size: 48, sloshTarget: 'panel' });
	const frames = (host) => [...host.querySelectorAll('.frame')];
	const rest = live.querySelector('.crest').getAttribute('d');
	assert.equal(frames(live).length, 0, 'no frames at rest');
	client.kickOjSlosh('panel', -1, slosh.OJ_SLIDE_SPEED);
	client.flushSync();
	await wait(0);
	client.flushSync();
	const shown = frames(live);
	assert.equal(shown.length, slosh.OJ_SLOSH_FRAMES - 1, 'every in-between frame');
	const ds = new Set(shown.map((g) => g.querySelector('path').getAttribute('d')));
	assert.ok(ds.size >= 6, `several distinct frames: ${ds.size}`);
	assert.ok(
		[...ds].some((d) => d !== rest),
		'the surface moves'
	);
	// The unit DOM drops inline styles, so read the delay the style is built from.
	const delays = shown.map((g) => Number(g.getAttribute('data-oj-frame-delay-ms')));
	assert.deepEqual(
		delays,
		shown.map((_, i) => (i + 1) * 50),
		'one 50 ms step per frame, in order'
	);
	assert.match(live.querySelector('svg').getAttribute('class'), /\bsurface-moving\b/);
	assert.equal(frames(still).length, 0, 'a still glass lays out no frames');
	assert.equal(live.querySelector('.crest').getAttribute('d'), rest, 'rest path kept');
	await wait(slosh.OJ_SLOSH_MS + 50);
	client.flushSync();
	assert.equal(frames(live).length, 0, 'frames cleared after the slosh');
});

test('OJ-16466: if the frame CSS can lose the juice when animation is off then broken', () => {
	const src = readFrontendSource('src/lib/components/assistant/OjGlassGraphic.svelte');
	// Frames are hidden unless their own animation shows them; the rest path hides only by animation.
	assert.match(src, /\.oj-glass \.frame \{\s*opacity: 0;\s*animation: oj-frame 50ms step-end;/);
	assert.match(
		src,
		/\.oj-glass\.surface-moving \.rest \{\s*animation: oj-rest-hide 1\.2s step-end both;/
	);
	assert.doesNotMatch(
		src,
		/\.rest \{[^}]*opacity:\s*0/,
		'the rest path is never hidden statically'
	);
	assert.doesNotMatch(src, /setInterval|requestAnimationFrame/, 'no per-frame JavaScript');
});

//----- click away

test('OJ-16466: if pressing outside an undocked panel does not shrink it to the popover then broken', () => {
	assert.equal(toggle.ojClickAwayView('panel', false, false), 'popover');
	assert.equal(toggle.ojClickAwayView('panel', false, true), null, 'a press inside OJ');
	assert.equal(toggle.ojClickAwayView('panel', true, false), null, 'a docked panel is pinned');
	for (const view of ['popover', 'icon', 'closed'])
		assert.equal(toggle.ojClickAwayView(view, false, false), null, `${view} stays`);
	const mount = readFrontendSource('src/lib/components/assistant/AgentSidebarMount.svelte');
	assert.match(mount, /<svelte:document onpointerdowncapture=\{onPointerDownAway\}/);
	assert.match(mount, /bind:this=\{dockEl\}/);
});
