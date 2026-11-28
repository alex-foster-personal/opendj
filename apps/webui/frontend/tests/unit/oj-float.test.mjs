/**
 * OJ-15648: OJ's three sizes. Icon (his glass, minimised, draggable), popover (a small floating
 * chat, the default) and panel; one conversation; places kept inside the window, clear of the
 * transports, crossfader and master meter by default, remembered; agents drive it all.
 *
 * - if the default icon or popover covers a transport, the crossfader or the master meter (MORE or LESS) then broken
 * - if a place can land outside the window, or a drop near an edge does not snap to it, then broken
 * - if opening OJ shows the panel instead of the popover, or closing hides OJ instead of minimising to his icon, then broken
 * - if oj_view / oj_place accept a malformed command, queue behind a deck, or cannot be read back, then broken
 * - if a stored place is not remembered, or a damaged one breaks OJ, then broken
 * - if the icon hides a held action or an unseen answer, then broken
 * - if the panel forces OJ's glass to icon size again, then broken
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

globalThis.location ??= { search: '' };

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));

let place;
let drag;
let guards;
let ipc;
let perf;
let ssr;

before(async () => {
	place = await loadTypeScriptModule('src/lib/assistant/oj-place.ts');
	drag = await loadTypeScriptModule('src/lib/assistant/oj-drag.ts');
	guards = await loadTypeScriptModule('src/lib/rb/performance-ipc-guards.ts');
	ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');
	perf = await loadTypeScriptModule('tests/unit/fixtures/oj-float-entry.ts', {
		viteApiBase: 'https://oj.example.test'
	});
	ssr = await loadSvelteSsrModule(
		[
			"export { default as OjFloatingIcon } from '$lib/components/assistant/OjFloatingIcon.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

/** Measured on the performance view at 1280 x 800 (megamac rig, Mon 16 Nov 2026). */
const VIEWPORT = { w: 1280, h: 800, top: 28 };
const box = (x, y, w, h) => ({ x, y, w, h });
const DOCK = [box(1180, 728, 36, 36), box(1224, 730, 36, 32)];
const SAMPLER_TOGGLE = box(1171, 30, 40, 22);
const FIXED_MORE = [box(930, 19, 80, 4), SAMPLER_TOGGLE, ...DOCK];
const FIXED_LESS = [box(924, 19, 80, 4), SAMPLER_TOGGLE, ...DOCK];
const LAYOUT_MORE = [
	...[427, 676, 363, 612].flatMap((y) => [box(273, y, 38, 38), box(1038, y, 38, 38)]),
	box(659, 719, 61, 22)
];
const LAYOUT_LESS = [
	...[315, 560, 251, 496].flatMap((y) => [box(273, y, 38, 38), box(1038, y, 38, 38)]),
	box(659, 359, 61, 22)
];
const MORE = [...LAYOUT_MORE, ...FIXED_MORE];
const LESS = [...LAYOUT_LESS, ...FIXED_LESS];

const clearOf = (rect, obstacles) => obstacles.every((o) => !place.rectsOverlap(rect, o));
const inside = (rect, vp) =>
	rect.x >= 0 && rect.y >= vp.top && rect.x + rect.w <= vp.w && rect.y + rect.h <= vp.h;

test('OJ-15648: default icon and popover, measured in MORE or in LESS, are clear of the transports, crossfader and master meter in BOTH', () => {
	for (const [mode, fixed, layout] of [
		['MORE', FIXED_MORE, LAYOUT_MORE],
		['LESS', FIXED_LESS, LAYOUT_LESS]
	]) {
		// As measureOjObstacles reads the page: fixed chrome as drawn, layout controls as columns.
		const obstacles = [...fixed, ...place.asColumns(layout, VIEWPORT)];
		const icon = { ...place.defaultIconPlace(obstacles, VIEWPORT), ...place.OJ_ICON_SIZE };
		const popover = place.defaultPopoverRect(obstacles, VIEWPORT, icon);
		for (const [other, otherRects] of [
			['MORE', MORE],
			['LESS', LESS]
		]) {
			assert.ok(
				clearOf(icon, otherRects),
				`measured in ${mode}: icon ${JSON.stringify(icon)} clear in ${other}`
			);
			assert.ok(
				clearOf(popover, otherRects),
				`measured in ${mode}: popover ${JSON.stringify(popover)} clear in ${other}`
			);
		}
		assert.ok(inside(icon, VIEWPORT) && inside(popover, VIEWPORT), `${mode}: inside the window`);
		assert.ok(icon.x > VIEWPORT.w / 2 && icon.y < 120, `${mode}: icon starts top right`);
		assert.ok(popover.w >= place.OJ_POPOVER_MIN.w && popover.h >= place.OJ_POPOVER_MIN.h);
	}
});

test('OJ-15648: places stay inside the window and a drop near an edge snaps to it', () => {
	const size = place.OJ_ICON_SIZE;
	assert.deepEqual(place.clampIntoViewport({ x: 5000, y: -50 }, size, VIEWPORT), {
		x: 1280 - 64 - 12,
		y: 28 + 12
	});
	assert.deepEqual(place.clampIntoViewport({ x: -10, y: 5000 }, size, VIEWPORT), {
		x: 12,
		y: 800 - 64 - 12
	});
	// A window shrunk after the drop: the kept place is pulled back in.
	const small = { w: 600, h: 400, top: 28 };
	const kept = place.clampIntoViewport({ x: 1100, y: 600 }, size, small);
	assert.ok(inside({ ...kept, ...size }, small));
	assert.deepEqual(place.snapToEdges({ x: 30, y: 300 }, size, VIEWPORT), { x: 12, y: 300 });
	assert.deepEqual(place.snapToEdges({ x: 600, y: 300 }, size, VIEWPORT), { x: 600, y: 300 });
	assert.deepEqual(place.snapToEdges({ x: 1190, y: 715 }, size, VIEWPORT), {
		x: 1280 - 64 - 12,
		y: 800 - 64 - 12
	});
	// A popover bigger than a tiny window is shrunk to fit.
	const tiny = { w: 300, h: 300, top: 28 };
	const fits = place.fitSize(place.OJ_POPOVER_SIZE, tiny);
	assert.ok(fits.w <= 300 - 24 && fits.h <= 300 - 28 - 24);
	assert.throws(() => place.parsePoint({ x: 'a', y: 1 }, 'p'), /finite numbers/);
	assert.throws(() => place.parsePoint(null, 'p'), /finite numbers/);
});

test('OJ-15648: a press that stays within the slop is a click, a move past it is a drag', () => {
	assert.equal(drag.movedPastSlop({ x: 0, y: 0 }, { x: 3, y: 2 }), false);
	assert.equal(drag.movedPastSlop({ x: 0, y: 0 }, { x: 5, y: 0 }), true);
	assert.deepEqual(drag.dragPlace({ x: 100, y: 50 }, { x: 10, y: 10 }, { x: 40, y: -5 }), {
		x: 130,
		y: 35
	});
});

test('OJ-15648: oj_view and oj_place parse strictly and never queue behind a deck', () => {
	for (const view of ['closed', 'icon', 'popover', 'panel'])
		assert.deepEqual(guards._parseCommand({ type: 'oj_view', view }), { type: 'oj_view', view });
	assert.throws(() => guards._parseCommand({ type: 'oj_view', view: 'big' }), /oj_view view/);
	assert.throws(() => guards._parseCommand({ type: 'oj_view' }));
	assert.deepEqual(guards._parseCommand({ type: 'oj_place', target: 'icon', x: 10, y: 20 }), {
		type: 'oj_place',
		target: 'icon',
		x: 10,
		y: 20
	});
	assert.throws(() => guards._parseCommand({ type: 'oj_place', target: 'panel', x: 1, y: 1 }));
	assert.throws(() => guards._parseCommand({ type: 'oj_place', target: 'icon', x: NaN, y: 1 }));
	assert.throws(() => guards._parseCommand({ type: 'oj_place', target: 'icon', x: 1 }));
	for (const cmd of [
		{ type: 'oj_view', view: 'icon' },
		{ type: 'oj_place', target: 'icon', x: 1, y: 1 }
	])
		assert.equal(ipc.performanceCommandQueueScopes(cmd), null);
});

test('OJ-15648: opening shows the popover, closing minimises to the icon, expand and agents reach every view', async () => {
	const store = new Map();
	globalThis.localStorage = {
		getItem: (k) => (store.has(k) ? store.get(k) : null),
		setItem: (k, v) => store.set(k, String(v)),
		removeItem: (k) => store.delete(k)
	};
	globalThis.window = {};
	const uninstall = perf.installPerformanceBrowserIpc();
	try {
		perf.setOjView('closed');
		perf.toggleOjSidebar();
		assert.equal(perf.ojSidebar.view, 'popover', 'the openers open the popover by default');
		perf.setOjSidebarOpen(false);
		assert.equal(perf.ojSidebar.view, 'icon', 'closing minimises to the icon');
		let back = await perf.dispatchPerformanceCommand({ type: 'oj_view', view: 'panel' });
		assert.equal(back.oj.view, 'panel');
		assert.equal(back.oj.open, true);
		perf.setOjSidebarOpen(false);
		perf.toggleOjSidebar();
		assert.equal(perf.ojSidebar.view, 'panel', 'reopening returns to the view the DJ expanded to');
		back = await perf.dispatchPerformanceCommand({ type: 'oj_view', view: 'popover' });
		assert.equal(back.oj.view, 'popover');
		back = await perf.dispatchPerformanceCommand({
			type: 'oj_place',
			target: 'popover',
			x: 320.4,
			y: 60
		});
		assert.deepEqual(perf.ojSidebar.popover, { x: 320, y: 60 });
		await perf.dispatchPerformanceCommand({ type: 'oj_place', target: 'icon', x: 40, y: 500 });
		const saved = JSON.parse(store.get(perf.OJ_PLACES_STORAGE_KEY));
		assert.deepEqual(saved, {
			icon: { x: 40, y: 500 },
			popover: { x: 320, y: 60 },
			chatView: 'popover',
			docked: false,
			panelWidth: null
		});
		// A fresh start reads the remembered places; a damaged value falls back to defaults.
		perf.ojSidebar.icon = null;
		perf.loadOjPlaces();
		assert.deepEqual(perf.ojSidebar.icon, { x: 40, y: 500 });
		store.set(perf.OJ_PLACES_STORAGE_KEY, '{"icon": {"x": "left"}}');
		const errors = [];
		const original = console.error;
		console.error = (...args) => errors.push(args);
		try {
			perf.loadOjPlaces();
		} finally {
			console.error = original;
		}
		assert.equal(errors.length, 1, 'a damaged place is reported');
		assert.equal(store.has(perf.OJ_PLACES_STORAGE_KEY), false, 'and dropped');
		back = await perf.dispatchPerformanceCommand({ type: 'oj_view', view: 'closed' });
		assert.equal(back.oj.view, 'closed');
		assert.doesNotThrow(() => structuredClone(perf.queryPerformanceState().oj));
	} finally {
		perf.setOjView('closed');
		uninstall();
		delete globalThis.window;
		delete globalThis.localStorage;
	}
});

test('OJ-15648: answers that land while OJ is minimised are unread until a chat view opens', () => {
	perf.setOjView('icon');
	perf.reportOjActivity(false, 0, 0);
	perf.reportOjActivity(true, 0, 1);
	assert.deepEqual(perf.ojSidebar.activity, { busy: true, held: 0, unread: 1 });
	perf.reportOjActivity(false, 1, 1);
	assert.deepEqual(perf.ojSidebar.activity, { busy: false, held: 1, unread: 1 });
	perf.setOjView('popover');
	assert.equal(perf.ojSidebar.activity.unread, 0, 'opening clears unread');
	perf.reportOjActivity(false, 0, 2);
	assert.equal(
		perf.ojSidebar.activity.unread,
		0,
		'an answer seen in the open popover is not unread'
	);
	perf.setOjView('closed');
});

test('OJ-15648: the icon draws OJ at icon size and badges held actions and unseen answers', () => {
	const props = (extra) => ({
		rect: { x: 1204, y: 40, w: 64, h: 64 },
		busy: false,
		held: 0,
		unread: 0,
		motion: { idleGestures: true, bubbles: true, fillMode: 'animated' },
		onopen: () => {},
		onmove: () => {},
		ondrop: () => {},
		...extra
	});
	const idle = ssr.render(ssr.OjFloatingIcon, { props: props({}) }).body;
	assert.match(idle, /aria-label="Open OJ"/);
	assert.equal(idle.match(/aria-label="Open OJ"/g)?.length, 1, 'one idle icon opener');
	assert.match(idle, /height="60"/, 'the glass fills the 64 px icon top to bottom');
	assert.match(idle, /class="mouth/, 'his smile is drawn');
	assert.match(idle, /translate3d\(1204px, 40px, 0\)/, 'placed by transform, no layout');
	assert.doesNotMatch(idle, /class="badge/);
	const held = ssr.render(ssr.OjFloatingIcon, { props: props({ held: 1, unread: 2 }) }).body;
	assert.match(held, /class="badge[^"]*\bheld\b[^"]*"[^>]*>!</);
	assert.match(held, /1 action waiting for your answer/);
	assert.doesNotMatch(held, /aria-label="Open OJ"/);
	const unread = ssr.render(ssr.OjFloatingIcon, { props: props({ unread: 2 }) }).body;
	assert.match(unread, />2</);
	assert.match(unread, /2 new answers/);
	assert.doesNotMatch(unread, /aria-label="Open OJ"/);
	const thinking = ssr.render(ssr.OjFloatingIcon, { props: props({ busy: true }) }).body;
	assert.match(thinking, /class="oj-glass think/);
});

test("OJ-15648: the panel never forces OJ's glass to icon size, and OJ moves by transform only", () => {
	const view = readFileSync(
		`${FRONTEND_ROOT}/src/lib/components/assistant/AgentSidebarView.svelte`,
		'utf8'
	);
	assert.doesNotMatch(view, /\.agent-sidebar :global\(svg\)\s*\{/, 'a bare svg rule shrinks OJ');
	assert.match(view, /:global\(svg:not\(\.oj-glass\)\)/);
	for (const file of ['AgentSidebarMount.svelte', 'OjFloatingIcon.svelte']) {
		const source = readFileSync(`${FRONTEND_ROOT}/src/lib/components/assistant/${file}`, 'utf8');
		assert.doesNotMatch(source, /style:(left|top|right|bottom)=/, `${file} moves OJ by transform`);
	}
});
