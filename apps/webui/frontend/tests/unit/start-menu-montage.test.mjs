// requirement: PERFMODE-16004
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const montage = await loadTypeScriptModule('src/lib/launch/start-menu-montage.ts');

/** A minimal stand-in for the few HTMLVideoElement members the mount uses. */
function fakeVideo({ playable = ['video/mp4', 'video/webm'] } = {}) {
	const listeners = {};
	const attrs = {};
	return {
		style: {},
		attrs,
		listeners,
		paused: true,
		removed: false,
		loads: 0,
		muted: false,
		loop: false,
		playsInline: false,
		preload: 'auto',
		src: '',
		setAttribute(name, value) {
			attrs[name] = value;
		},
		removeAttribute(name) {
			delete attrs[name];
			if (name === 'src') this.src = '';
		},
		canPlayType(type) {
			return playable.includes(type) ? 'probably' : '';
		},
		addEventListener(type, fn) {
			(listeners[type] ??= []).push(fn);
		},
		removeEventListener(type, fn) {
			listeners[type] = (listeners[type] ?? []).filter((f) => f !== fn);
		},
		fire(type) {
			for (const fn of listeners[type] ?? []) fn({ type });
		},
		play() {
			this.paused = false;
			return Promise.resolve();
		},
		pause() {
			this.paused = true;
		},
		load() {
			this.loads += 1;
		},
		remove() {
			this.removed = true;
		}
	};
}

function fakeEnv({ reducedMotion = false, video = fakeVideo() } = {}) {
	const docListeners = {};
	const env = {
		video,
		painted: [],
		logs: [],
		created: 0,
		document: {
			hidden: false,
			addEventListener(type, fn) {
				(docListeners[type] ??= []).push(fn);
			},
			removeEventListener(type, fn) {
				docListeners[type] = (docListeners[type] ?? []).filter((f) => f !== fn);
			},
			fire(type) {
				for (const fn of docListeners[type] ?? []) fn({ type });
			},
			listenerCount(type) {
				return (docListeners[type] ?? []).length;
			}
		},
		reducedMotion: () => reducedMotion,
		afterPaint(run) {
			env.painted.push(run);
			return () => {
				env.painted = env.painted.filter((r) => r !== run);
			};
		},
		createVideo() {
			env.created += 1;
			return video;
		},
		log(message) {
			env.logs.push(message);
		}
	};
	env.paint = () => env.painted.splice(0).forEach((run) => run());
	return env;
}

function fakeSlot() {
	return {
		children: [],
		appendChild(child) {
			this.children.push(child);
			return child;
		}
	};
}

test('if the video is created before the menu has painted, then broken', () => {
	const env = fakeEnv();
	const slot = fakeSlot();
	montage.mountStartMenuMontage(slot, env);
	assert.equal(env.created, 0, 'no video until the menu has painted');
	assert.equal(slot.children.length, 0);
	env.paint();
	assert.equal(env.created, 1);
	assert.deepEqual(slot.children, [env.video]);
});

test('if the video preloads or takes pointer input, then broken', () => {
	const env = fakeEnv();
	montage.mountStartMenuMontage(fakeSlot(), env);
	env.paint();
	assert.equal(env.video.preload, 'none');
	assert.equal(env.video.style.pointerEvents, 'none');
	assert.equal(env.video.muted, true);
	assert.equal(env.video.loop, true);
	assert.equal(env.video.playsInline, true);
	assert.equal(env.video.attrs['aria-hidden'], 'true');
});

test('if the video shows before canplay or does not fade in on canplay, then broken', () => {
	const env = fakeEnv();
	montage.mountStartMenuMontage(fakeSlot(), env);
	env.paint();
	assert.equal(env.video.style.opacity, '0', 'hidden until it can play');
	assert.match(env.video.style.transition, /opacity/);
	env.video.fire('canplay');
	assert.equal(env.video.style.opacity, String(montage.MONTAGE_OPACITY));
	assert.equal(env.video.paused, false);
});

test('if H.264 is not picked first when both play, or WebM is not the fallback, then broken', () => {
	const both = fakeEnv();
	montage.mountStartMenuMontage(fakeSlot(), both);
	both.paint();
	assert.equal(both.video.src, montage.MONTAGE_SOURCES[0].src);
	assert.match(both.video.src, /\.mp4$/);
	const webmOnly = fakeEnv({ video: fakeVideo({ playable: ['video/webm'] }) });
	montage.mountStartMenuMontage(fakeSlot(), webmOnly);
	webmOnly.paint();
	assert.match(webmOnly.video.src, /\.webm$/);
});

test('if a load error shows anything or logs more than one line, then broken', () => {
	const env = fakeEnv();
	const slot = fakeSlot();
	montage.mountStartMenuMontage(slot, env);
	env.paint();
	env.video.fire('error');
	env.video.fire('error');
	assert.equal(env.video.removed, true, 'the slot is left empty');
	assert.equal(env.video.style.opacity, '0');
	assert.equal(env.logs.length, 1);
	assert.match(env.logs[0], /start menu montage/);
});

test('if no source can play, then nothing is created and one line is logged', () => {
	const env = fakeEnv({ video: fakeVideo({ playable: [] }) });
	montage.mountStartMenuMontage(fakeSlot(), env);
	env.paint();
	assert.equal(env.video.removed, true);
	assert.equal(env.logs.length, 1);
});

test('if reduced motion still creates a video, then broken', () => {
	const env = fakeEnv({ reducedMotion: true });
	const slot = fakeSlot();
	const cleanup = montage.mountStartMenuMontage(slot, env);
	env.paint();
	assert.equal(env.created, 0);
	assert.equal(slot.children.length, 0);
	assert.equal(env.logs.length, 0);
	cleanup();
});

test('if a hidden window keeps the video playing, then broken', () => {
	const env = fakeEnv();
	montage.mountStartMenuMontage(fakeSlot(), env);
	env.paint();
	env.video.fire('canplay');
	env.document.hidden = true;
	env.document.fire('visibilitychange');
	assert.equal(env.video.paused, true);
	env.document.hidden = false;
	env.document.fire('visibilitychange');
	assert.equal(env.video.paused, false);
});

test('if closing the menu leaves the video, its decoder or a listener behind, then broken', () => {
	const env = fakeEnv();
	const cleanup = montage.mountStartMenuMontage(fakeSlot(), env);
	env.paint();
	env.video.fire('canplay');
	cleanup();
	assert.equal(env.video.removed, true);
	assert.equal(env.video.paused, true);
	assert.equal(env.video.src, '', 'src dropped so the decoder is released');
	assert.equal(env.video.loads, 1);
	assert.equal(env.document.listenerCount('visibilitychange'), 0);
});

test('if the menu closes before it paints, then no video is ever created', () => {
	const env = fakeEnv();
	const cleanup = montage.mountStartMenuMontage(fakeSlot(), env);
	cleanup();
	env.paint();
	assert.equal(env.created, 0);
});

test('if the montage is imported into a JS chunk instead of served as a static file, then broken', () => {
	for (const source of montage.MONTAGE_SOURCES) {
		assert.match(source.src, /^\/start-menu-montage\/montage\.(mp4|webm)$/);
	}
	const ignore = readFileSync('.gitignore', 'utf8');
	assert.match(
		ignore,
		/^\/static\/start-menu-montage\/$/m,
		'the file itself never enters the repo'
	);
});
