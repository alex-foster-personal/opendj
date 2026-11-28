/**
 * requirement: OJ-16183
 *
 * OJ is Glass R, Pulp Pixel, from "OJ Design Wave 1" (the owner's pick, Wed 18 Nov 2026).
 *
 * Regression lines:
 * - if any eye, or anything that contains an eye, is scaled unevenly in any state then broken
 * - if the big smile is the rest smile drawn wider instead of an open-mouth grin then broken
 * - if opening the sidebar does not slosh the juice in the header glass then broken
 * - if Reduce Motion, or a reply in progress, lets the juice slosh then broken
 * - if the slosh keyframes drift from the damped spring in oj-slosh.ts then broken
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { after, before, test } from 'node:test';

import { compile } from 'svelte/compiler';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';
import { bundleOjGlassClient } from './mount-svelte-client.mjs';
import { installQualityBadgeDom } from './quality-badge-client-harness.mjs';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const GRAPHIC = `${FRONTEND_ROOT}/src/lib/components/assistant/OjGlassGraphic.svelte`;
const STATES = ['idle', 'smile', 'slosh', 'think'];
const FULL = { idleGestures: true, bubbles: true, fillMode: 'animated' };
const STILL = { idleGestures: false, bubbles: false, fillMode: 'static' };

let variants;
let slosh;
let ssr;
let client;
let teardownDom;
let realCustomEvent;

before(async () => {
	variants = await loadTypeScriptModule('src/lib/components/assistant/oj-glass-variants.ts');
	slosh = await loadTypeScriptModule('src/lib/components/assistant/oj-slosh.ts');
	ssr = await loadSvelteSsrModule(
		[
			"export { default as OjGlass } from '$lib/components/assistant/OjGlass.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
	teardownDom = installQualityBadgeDom();
	// The node DOM shim sets event.target itself, which a real Node Event refuses.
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

//----- eyes are never stretched or squashed

/** Classes on an eye or on anything that contains one (root, body, face, eyes, eye). */
const EYE_CHAIN = /\.(oj-glass|px|smooth|body|face|swim|eyes|eye|open|shut)(?![\w-])/;
/** Element classes that are never an eye's ancestor. */
const NOT_EYE_CHAIN =
	/\.(juice|juice-level|col|bubbles?|grin|mouth|cheeks|think-dots|dot|d\d|glass-tint|outline)(?![\w-])/;

function unevenScale(value) {
	if (/scale[XY]\s*\(|scale3d\s*\(|matrix/.test(value)) return true;
	for (const m of value.matchAll(/scale\(\s*([^,)]+)\s*,\s*([^)]+)\)/g)) {
		if (m[1].trim() !== m[2].trim()) return true;
	}
	return false;
}

function keyframeBodies(css) {
	const out = new Map();
	const re = /@keyframes\s+([\w-]+)\s*\{/g;
	let m;
	while ((m = re.exec(css))) {
		let depth = 1;
		let i = re.lastIndex;
		while (i < css.length && depth > 0) {
			if (css[i] === '{') depth++;
			else if (css[i] === '}') depth--;
			i++;
		}
		out.set(m[1], css.slice(re.lastIndex, i - 1));
	}
	return out;
}

/** Every rule that targets an eye or an eye's ancestor and scales it unevenly, as messages. */
function eyeScaleFaults(css) {
	const frames = keyframeBodies(css);
	const plain = css.replace(/@keyframes\s+[\w-]+\s*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}/g, '');
	const faults = [];
	for (const rule of plain.matchAll(/([^{}@]+)\{([^{}]*)\}/g)) {
		const body = rule[2];
		for (const sel of rule[1].split(',').map((s) => s.trim())) {
			const last = sel.split(/\s+/).pop() ?? '';
			if (!EYE_CHAIN.test(last) || NOT_EYE_CHAIN.test(last)) continue;
			const transform = /transform\s*:\s*([^;]+)/.exec(body)?.[1] ?? '';
			if (unevenScale(transform)) faults.push(`${sel}: transform ${transform}`);
			const anim = /animation(?:-name)?\s*:\s*([^;]+)/.exec(body)?.[1] ?? '';
			for (const [name, kf] of frames) {
				if (new RegExp(`(^|\\s)${name}(\\s|$)`).test(anim) && unevenScale(kf))
					faults.push(`${sel}: animation ${name} scales unevenly`);
			}
		}
	}
	return faults;
}

test('OJ-16183: if any eye or an eye ancestor is scaled unevenly in any state then broken', () => {
	const source = readFileSync(GRAPHIC, 'utf8');
	const css = compile(source, { filename: 'OjGlassGraphic.svelte', generate: 'client' }).css.code;
	assert.deepEqual(eyeScaleFaults(css), []);
	// The checker itself catches the artifact's old squash blink and squash idle.
	const squash =
		'.oj-glass .eye{animation:b 1s}@keyframes b{0%{transform:scaleY(1)}50%{transform:scaleY(.1)}}';
	assert.equal(eyeScaleFaults(squash).length, 1);
	assert.equal(eyeScaleFaults('.oj-glass.idle .body{transform:scale(1.035, .965)}').length, 1);
	assert.equal(eyeScaleFaults('.oj-glass .col{transform:scaleY(2)}').length, 0);
	for (const [key, v] of Object.entries(variants.OJ_GLASS_VARIANTS)) {
		for (const eye of [...v.eyesOpen, ...v.eyesShut])
			assert.doesNotMatch(eye, /transform|scale/, `${key}: an eye drawing carries a transform`);
		for (const state of STATES) {
			const html = ssr.render(ssr.OjGlass, { props: { state, variant: key, size: 64 } }).body;
			const eyeChain = html.slice(0, html.indexOf('data-oj-mouth="rest"'));
			for (const t of eyeChain.matchAll(/transform[:=]\s*"?([^";]+)/g))
				assert.ok(!unevenScale(t[1]), `${key} ${state}: inline ${t[1]}`);
			assert.equal((html.match(/data-oj-eye="open"/g) ?? []).length, 2, `${key} ${state}`);
			assert.equal((html.match(/data-oj-eye="shut"/g) ?? []).length, 2, `${key} ${state}`);
		}
	}
});

//----- the big smile is an open-mouth grin

test('OJ-16183: if the smile state is not an open-mouth grin with a flat top then broken', () => {
	const pixel = variants.OJ_GLASS_VARIANTS.pixel;
	const html = ssr.render(ssr.OjGlass, { props: { state: 'smile', size: 64 } }).body;
	assert.match(html, /class="[^"]*\bsmile\b/);
	const grin = /data-oj-mouth="grin"[^>]*>(.*?)<\/g>/s.exec(html)?.[1] ?? '';
	// A flat top edge as wide as the mouth, and a filled inside under it.
	assert.match(grin, /<rect x="44" y="60" width="32" height="4" fill="currentColor"/);
	assert.match(grin, /fill="#4a1c06"/, 'the open mouth has a filled inside');
	assert.match(grin, /fill="#ff7a8a"/, 'and a tongue');
	assert.doesNotMatch(pixel.mouthRest, /#4a1c06/, 'the rest smile is not open');
	for (const [key, v] of Object.entries(variants.OJ_GLASS_VARIANTS)) {
		assert.match(v.grin, /#4a1c06/, `${key}: grin has an open inside`);
		assert.notEqual(v.grin, v.mouthRest, `${key}: grin differs from the rest smile`);
	}
	const css = compile(readFileSync(GRAPHIC, 'utf8'), {
		filename: 'OjGlassGraphic.svelte',
		generate: 'client'
	}).css.code;
	assert.match(css, /\.oj-glass\.smile[^{]*\.grin[^{]*\{\s*opacity:\s*1/);
	assert.match(css, /\.oj-glass\.smile[^{]*\.mouth[^{]*\{\s*opacity:\s*0/);
});

test('OJ-16183: if the drawn glass is not the one key OJ_GLASS_VARIANT names then broken', () => {
	assert.equal(variants.OJ_GLASS_VARIANT, 'pixel', 'Glass R is Pulp Pixel');
	const html = ssr.render(ssr.OjGlass, { props: {} }).body;
	assert.match(html, /data-oj-variant="pixel"/);
	assert.match(html, /class="[^"]*\bpx\b/, 'pixel glass renders crisp and stepped');
	const tumbler = ssr.render(ssr.OjGlass, { props: { variant: 'tumbler' } }).body;
	assert.match(tumbler, /data-oj-variant="tumbler"/);
	const launch = readFileSync(`${FRONTEND_ROOT}/src/lib/launch/LaunchGlass.svelte`, 'utf8');
	assert.match(launch, /variant=\{OJ_GLASS_VARIANT\}/, 'the launch glass is the same glass');
});

//----- slosh: a damped spring, only when motion is on and no reply is pouring

test('OJ-16183: if the slosh keyframes drift from the damped spring then broken', () => {
	const frames = slosh.ojSloshFrames();
	assert.equal(frames.length, slosh.OJ_SLOSH_FRAMES + 1);
	assert.equal(frames[0].col, 0, 'starts level');
	assert.equal(frames.at(-1).col, 0, 'ends level');
	const peaks = [];
	let sign = 0;
	for (const f of frames) {
		const s = Math.sign(f.col);
		if (s !== 0 && s !== sign) {
			peaks.push(0);
			sign = s;
		}
		if (s !== 0) peaks[peaks.length - 1] = Math.max(peaks.at(-1), Math.abs(f.col));
	}
	assert.ok(peaks.length >= 4, `a tip, an overshoot and smaller swings: ${peaks}`);
	for (let i = 1; i < peaks.length; i++)
		assert.ok(peaks[i] <= peaks[i - 1], `swings shrink: ${peaks}`);
	assert.ok(peaks[0] > peaks[1], 'the overshoot is smaller than the tip');
	const css = compile(readFileSync(GRAPHIC, 'utf8'), {
		filename: 'OjGlassGraphic.svelte',
		generate: 'client'
	}).css.code;
	const kf = keyframeBodies(css);
	const name = (n) => [...kf.keys()].find((k) => k.endsWith(n));
	const deg = [...kf.get(name('oj-spring-tilt')).matchAll(/([\d.]+)%\s*\{[^}]*\*\s*(-?\d+)deg/g)];
	assert.deepEqual(
		deg.map((m) => [Number(m[1]), Number(m[2])]),
		frames.map((f) => [f.pct, f.deg])
	);
	assert.ok(slosh.OJ_SLOSH_MS >= 1_000, 'the clear timer stays at or above OJ_MIN_TIMER_MS');
});

test('OJ-16183: if a reply in progress or a still policy allows a slosh then broken', () => {
	assert.equal(slosh.ojSloshAllowed('idle', false, FULL), true);
	assert.equal(slosh.ojSloshAllowed('smile', false, FULL), true);
	assert.equal(slosh.ojSloshAllowed('think', false, FULL), false, 'OJ is thinking');
	assert.equal(slosh.ojSloshAllowed('idle', true, FULL), false, 'a reply is pouring');
	assert.equal(
		slosh.ojSloshAllowed('idle', false, STILL),
		false,
		'Reduce Motion or a playing deck'
	);
});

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

const tick = () => new Promise((r) => setTimeout(r, 0));

test('OJ-16183: if opening the sidebar does not slosh the header glass, against the travel, then broken', async (t) => {
	const host = mountGlass(t, { state: 'idle', policy: FULL, size: 48, sloshTarget: 'panel' });
	const icon = mountGlass(t, { state: 'idle', policy: FULL, size: 48, sloshTarget: 'icon' });
	const svg = () => host.querySelector('svg');
	assert.equal(svg().getAttribute('data-oj-sloshing'), null, 'level before any move');
	// The sidebar mount kicks the panel glasses when OJ slides in from the right (travel left).
	client.kickOjSlosh('panel', -1, slosh.OJ_SLIDE_SPEED);
	client.flushSync();
	await tick();
	client.flushSync();
	assert.match(svg().getAttribute('class'), /\bsloshing\b/);
	assert.equal(svg().getAttribute('data-oj-sloshing'), '-1');
	assert.equal(
		icon.querySelector('svg').getAttribute('data-oj-sloshing'),
		null,
		'only the moved glass'
	);
	// A drop moving right restarts the spring from the other side.
	client.kickOjSlosh('icon', 12, 0.5);
	client.flushSync();
	await tick();
	client.flushSync();
	assert.equal(icon.querySelector('svg').getAttribute('data-oj-sloshing'), '1');
});

test('OJ-16183: if Reduce Motion or a reply in progress lets the juice slosh then broken', async (t) => {
	const still = mountGlass(t, { state: 'idle', policy: STILL, size: 48, sloshTarget: 'panel' });
	const busy = mountGlass(t, {
		state: 'think',
		bubbles: true,
		policy: FULL,
		size: 48,
		sloshTarget: 'panel'
	});
	client.kickOjSlosh('panel', -1, slosh.OJ_SLIDE_SPEED);
	client.flushSync();
	await tick();
	client.flushSync();
	for (const host of [still, busy]) {
		const svg = host.querySelector('svg');
		assert.equal(svg.getAttribute('data-oj-sloshing'), null);
		assert.doesNotMatch(svg.getAttribute('class'), /\bsloshing\b/);
	}
	assert.match(still.querySelector('svg').getAttribute('class'), /\bstill\b/, 'CSS also stops it');
	const css = compile(readFileSync(GRAPHIC, 'utf8'), {
		filename: 'OjGlassGraphic.svelte',
		generate: 'client'
	}).css.code;
	assert.match(css, /prefers-reduced-motion:\s*reduce[\s\S]*animation:\s*none\s*!important/);
});
