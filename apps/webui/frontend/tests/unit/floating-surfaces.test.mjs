// requirement: UX-FLOAT-01
import assert from 'node:assert/strict';
import { afterEach, before, beforeEach, mock, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const SETTLE_TICK_MS = 25;
const QUIET_TICKS = 4;

let floating;
let clamp;
const activeDestroyables = new Set();

before(async () => {
	floating = await loadTypeScriptModule('src/lib/rb/floating-surfaces.ts');
	clamp = await loadTypeScriptModule('src/lib/ui/clamp-to-viewport.ts');
});

function trackDestroyable(destroyable) {
	activeDestroyables.add(destroyable);
	return destroyable;
}

function tick(count = 1) {
	for (let index = 0; index < count; index += 1) {
		mock.timers.tick(SETTLE_TICK_MS);
	}
}

test('settles only the final geometry after changing viewport samples go quiet', () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	let viewport = { width: 1280, height: 720 };
	let reads = 0;
	const settled = [];
	const controller = trackDestroyable(
		floating.createFloatingViewportSettler(
			() => {
				reads += 1;
				return viewport;
			},
			(next) => settled.push(next)
		)
	);

	controller.schedule();
	assert.equal(reads, 1, 'schedule snapshots the first viewport');

	viewport = { width: 1280, height: 700 };
	tick();
	assert.deepEqual(settled, [], 'a height change cannot settle immediately');
	viewport = { width: 1200, height: 700 };
	tick();
	assert.deepEqual(settled, [], 'a width change resets the quiet window');

	viewport = { width: 960, height: 540 };
	tick();
	assert.deepEqual(settled, [], 'the final changing sample is not applied yet');
	tick(3);
	assert.deepEqual(settled, [], 'three unchanged samples are still below the threshold');
	tick();
	assert.deepEqual(settled, [{ width: 960, height: 540 }]);

	const readsAfterSettle = reads;
	tick(8);
	assert.equal(
		reads,
		readsAfterSettle,
		'settling stops polling instead of becoming an idle interval'
	);
	assert.deepEqual(settled, [{ width: 960, height: 540 }]);
	controller.destroy();
});

test('a short plateau is not mistaken for a settled viewport', () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	let viewport = { width: 1280, height: 720 };
	const settled = [];
	const controller = trackDestroyable(
		floating.createFloatingViewportSettler(
			() => viewport,
			(next) => settled.push(next)
		)
	);

	controller.schedule();
	viewport = { width: 1180, height: 720 };
	tick();
	tick();
	assert.deepEqual(settled, [], 'a two-tick plateau is shorter than the quiet window');

	viewport = { width: 1180, height: 640 };
	tick();
	assert.deepEqual(settled, [], 'a height-only change replaces the candidate');
	viewport = { width: 960, height: 540 };
	tick();
	tick(QUIET_TICKS);
	assert.deepEqual(settled, [{ width: 960, height: 540 }]);
	controller.destroy();
});

test('destroy stops reads and callbacks and makes later scheduling inert', () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	let reads = 0;
	const settled = [];
	const controller = trackDestroyable(
		floating.createFloatingViewportSettler(
			() => {
				reads += 1;
				return { width: 1280, height: 720 };
			},
			(next) => settled.push(next)
		)
	);

	controller.schedule();
	tick();
	const readsAtDestroy = reads;
	controller.destroy();
	controller.destroy();
	controller.schedule();
	tick(12);

	assert.equal(reads, readsAtDestroy, 'close cancels future geometry reads');
	assert.deepEqual(settled, [], 'close cancels the pending placement callback');
});

test('rescheduling replaces an old cycle and a later cycle can settle once', () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	let viewport = { width: 1280, height: 720 };
	const settled = [];
	const controller = trackDestroyable(
		floating.createFloatingViewportSettler(
			() => viewport,
			(next) => settled.push(next)
		)
	);

	controller.schedule();
	viewport = { width: 1100, height: 650 };
	tick(2);
	viewport = { width: 960, height: 540 };
	controller.schedule();
	tick(QUIET_TICKS);
	assert.deepEqual(settled, [{ width: 960, height: 540 }]);

	viewport = { width: 800, height: 480 };
	controller.schedule();
	tick(QUIET_TICKS);
	assert.deepEqual(settled, [
		{ width: 960, height: 540 },
		{ width: 800, height: 480 }
	]);
	controller.destroy();
});

let observers;
let windowListeners;
let animationFrames;
let savedWindow;
let savedResizeObserver;
let savedRequestAnimationFrame;

beforeEach(() => {
	observers = [];
	windowListeners = new Map();
	animationFrames = [];
	savedWindow = globalThis.window;
	savedResizeObserver = globalThis.ResizeObserver;
	savedRequestAnimationFrame = globalThis.requestAnimationFrame;
	globalThis.window = {
		innerWidth: 1280,
		innerHeight: 720,
		addEventListener(type, listener) {
			if (!windowListeners.has(type)) windowListeners.set(type, new Set());
			windowListeners.get(type).add(listener);
		},
		removeEventListener(type, listener) {
			windowListeners.get(type)?.delete(listener);
		}
	};
	globalThis.ResizeObserver = class {
		constructor(callback) {
			this.callback = callback;
			this.targets = new Set();
			this.disconnected = false;
			observers.push(this);
		}

		observe(target) {
			this.targets.add(target);
		}

		disconnect() {
			this.disconnected = true;
			this.targets.clear();
		}
	};
	globalThis.requestAnimationFrame = (callback) => {
		animationFrames.push(callback);
		return animationFrames.length;
	};
});

afterEach(() => {
	for (const destroyable of activeDestroyables) destroyable.destroy();
	activeDestroyables.clear();
	mock.timers.reset();
	globalThis.window = savedWindow;
	globalThis.ResizeObserver = savedResizeObserver;
	globalThis.requestAnimationFrame = savedRequestAnimationFrame;
});

function makeNode(width, height) {
	return { offsetWidth: width, offsetHeight: height, style: {} };
}

function emit(type) {
	for (const listener of windowListeners.get(type) ?? []) listener();
}

function runQueuedAnimationFrames() {
	for (const callback of animationFrames.splice(0)) callback();
}

function stylePosition(node) {
	return { left: Number.parseFloat(node.style.left), top: Number.parseFloat(node.style.top) };
}

test('pointFloatingAction applies the final viewport after resize settling', () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	const node = makeNode(240, 180);
	const action = trackDestroyable(clamp.pointFloatingAction(node, { x: 1000, y: 600 }));
	emit('resize');
	globalThis.window.innerWidth = 820;
	globalThis.window.innerHeight = 500;
	tick();
	globalThis.window.innerWidth = 760;
	globalThis.window.innerHeight = 460;
	tick();
	globalThis.window.innerWidth = 700;
	globalThis.window.innerHeight = 420;
	tick();
	tick(3);
	tick();
	assert.deepEqual(stylePosition(node), { left: 452, top: 232 });
	tick();
	assert.deepEqual(stylePosition(node), { left: 452, top: 232 });
	action.destroy();
});

test('triggerFloatingAction remeasures at the final settled viewport', () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	const node = makeNode(240, 180);
	const trigger = {
		getBoundingClientRect: () => ({ left: 600, top: 300, width: 24, height: 24 })
	};
	const action = trackDestroyable(
		clamp.triggerFloatingAction(node, {
			getTrigger: () => trigger,
			preferred: 'below'
		})
	);
	runQueuedAnimationFrames();
	emit('resize');
	globalThis.window.innerWidth = 820;
	globalThis.window.innerHeight = 500;
	tick();
	globalThis.window.innerWidth = 760;
	globalThis.window.innerHeight = 460;
	tick();
	globalThis.window.innerWidth = 700;
	globalThis.window.innerHeight = 420;
	tick();
	tick(3);
	tick();
	assert.deepEqual(stylePosition(node), { left: 452, top: 116 });
	action.destroy();
});

test('triggerFloatingAction keeps scroll placement immediate-only', () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	const counters = installViewportCounters();
	const counted = makeWriteCountingNode();
	const { node } = counted;
	const trigger = {
		getBoundingClientRect: () => ({ left: 600, top: 300, width: 24, height: 24 })
	};
	const action = trackDestroyable(
		clamp.triggerFloatingAction(node, {
			getTrigger: () => trigger,
			preferred: 'below'
		})
	);
	runQueuedAnimationFrames();
	emit('scroll');
	const readsAfterScroll = counters.reads;
	const writesAfterScroll = counted.writes;
	counters.setViewport(700, 420);
	tick(12);
	assert.equal(counters.reads, readsAfterScroll);
	assert.equal(counted.writes, writesAfterScroll);
	action.destroy();
});

function installViewportCounters() {
	let width = 1280;
	let height = 720;
	let viewportReads = 0;
	Object.defineProperties(globalThis.window, {
		innerWidth: {
			get() {
				viewportReads += 1;
				return width;
			},
			set(value) {
				width = value;
			}
		},
		innerHeight: {
			get() {
				viewportReads += 1;
				return height;
			},
			set(value) {
				height = value;
			}
		}
	});
	return {
		get reads() {
			return viewportReads;
		},
		setViewport(nextWidth, nextHeight) {
			width = nextWidth;
			height = nextHeight;
		}
	};
}

function makeWriteCountingNode() {
	let styleWrites = 0;
	const node = makeNode(240, 180);
	node.style = new Proxy(node.style, {
		set(target, property, value) {
			styleWrites += 1;
			Reflect.set(target, property, value);
			return true;
		}
	});
	return {
		node,
		get writes() {
			return styleWrites;
		}
	};
}

test('destroying pointFloatingAction stops a second pending settle cycle', () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	const counters = installViewportCounters();
	const counted = makeWriteCountingNode();
	const { node } = counted;
	const action = trackDestroyable(clamp.pointFloatingAction(node, { x: 1000, y: 600 }));
	emit('resize');
	tick(QUIET_TICKS);
	counters.setViewport(700, 420);
	emit('resize');
	const readsAtDestroy = counters.reads;
	const writesAtDestroy = counted.writes;
	action.destroy();
	tick(12);
	assert.equal(counters.reads, readsAtDestroy);
	assert.equal(counted.writes, writesAtDestroy);
});

test('destroying triggerFloatingAction stops a second pending settle cycle', () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	const counters = installViewportCounters();
	const counted = makeWriteCountingNode();
	const { node } = counted;
	const trigger = {
		getBoundingClientRect: () => ({ left: 600, top: 300, width: 24, height: 24 })
	};
	const action = trackDestroyable(
		clamp.triggerFloatingAction(node, {
			getTrigger: () => trigger,
			preferred: 'below'
		})
	);
	runQueuedAnimationFrames();
	emit('resize');
	tick(QUIET_TICKS);
	counters.setViewport(700, 420);
	emit('resize');
	const readsAtDestroy = counters.reads;
	const writesAtDestroy = counted.writes;
	action.destroy();
	tick(12);
	assert.equal(counters.reads, readsAtDestroy);
	assert.equal(counted.writes, writesAtDestroy);
});
