// requirement: TRACKIFY-13653
// [if] Trackify mounts [then] autoplay is on by default
// requirement: PERFMODE-16543
// [if] Player view mounts [then] it starts no performance command session and never touches the
//   Gig engine: its deck is the shared light player [else stop]
// [if] Player view unmounts [then] the light player stops and the engine is never disposed by it
//   (Gig's own teardown owns that) [else stop]
// [if] Gig handed its track over and the light player already plays it [then] Player adopts it
//   and does not load it again; with no handover it plays the carry from its position [else stop]
/**
 * Tests for `trackify-session.svelte.ts` over the shared light player.
 * Only the light player's transport and the engine's transport are spied;
 * the session, autoplay, feed and IPC are the real modules.
 */
import assert from 'node:assert/strict';
import { afterEach, before, beforeEach, describe, it } from 'node:test';

import { importBundledSource } from './import-bundled-source.mjs';
import { bundleTypeScriptModule } from './load-typescript.mjs';

/** @type {string} */
let bundleText;
/** @type {Record<string, any>} */
let entry;

const CARRY = { deck: 2, stable_id: 'sid-carry', position_ms: 60_000, duration_ms: 240_000, playing: true };

/** Every engine transport call fails the test: Player must not use the engine. */
function spyEngine() {
	const calls = [];
	for (const name of ['load', 'unload', 'play', 'pause', 'dispose']) {
		entry.engine[name] = async (...args) => {
			calls.push([name, ...args]);
		};
	}
	return calls;
}

/** Light player spy: records play/stop and publishes like the real one. */
function spyLight() {
	const calls = [];
	entry.lightPlayer.play = async (stable_id, ratio) => {
		calls.push(['play', stable_id, ratio]);
		Object.assign(entry.libraryPreview, { stable_id, status: 'playing', duration_ms: 240_000 });
	};
	entry.lightPlayer.stop = () => {
		calls.push(['stop']);
		Object.assign(entry.libraryPreview, { stable_id: null, status: 'idle', position_ms: 0, duration_ms: 0 });
	};
	entry.lightPlayer.pause = () => {
		calls.push(['pause']);
		entry.libraryPreview.status = 'paused';
	};
	entry.lightPlayer.snapshot = () => ({ ...entry.libraryPreview });
	return calls;
}

function carryToPlayer() {
	entry.leaveGig('/music-player', {
		teardown: () => {},
		readCarry: () => CARRY,
		pauseDecks: () => {},
		graceMs: 30_000
	});
}

describe('Player view session on the light player (PERFMODE-16543)', { concurrency: false }, () => {
	before(async () => {
		bundleText = await bundleTypeScriptModule('tests/unit/fixtures/trackify-session-entry.ts', {
			dev: true
		});
		globalThis.__musicDjToolsTestState = (value) => value;
		globalThis.__musicDjToolsTestState.snapshot = (value) =>
			value === undefined ? undefined : JSON.parse(JSON.stringify(value));
	});

	beforeEach(async () => {
		entry = await importBundledSource(bundleText, 'trackify-session-entry');
		globalThis.window = {};
		globalThis.fetch = async (input) =>
			new Response(
				JSON.stringify(
					String(input?.url ?? input).includes('/tracks/sid-carry')
						? { stable_id: 'sid-carry', title: 'T', artist: 'A', bpm: 124, key: '8A' }
						: { items: [], next_cursor: null }
				),
				{ status: 200, headers: { 'content-type': 'application/json' } }
			);
		entry.e2ePrimeTrackifyFeed([]);
		entry.resetGigEngineParkForTest();
	});

	afterEach(() => {
		delete globalThis.window;
	});

	it('starts no performance command session and never touches the engine', async () => {
		const engineCalls = spyEngine();
		const lightCalls = spyLight();
		const uninstall = entry.installTrackifySession();
		try {
			assert.equal(globalThis.window.musicDjToolsPerformance, undefined);
			assert.equal(globalThis.window.musicDjToolsTrackify?.version, 1);
		} finally {
			await uninstall();
		}
		assert.deepEqual(engineCalls, [], 'Player view must not load, play, pause or dispose a Gig deck');
		assert.deepEqual(lightCalls, [['stop']], 'leaving Player stops the light player');
		assert.equal(globalThis.window.musicDjToolsTrackify, undefined);
	});

	it('arms autoplay on by default and stamps app_mode music-player', async () => {
		spyEngine();
		spyLight();
		const priorAutoPlay = entry.uiPrefs.auto_play_enabled;
		const priorMode = entry.uiPrefs.app_mode;
		const uninstall = entry.installTrackifySession();
		try {
			assert.equal(entry.uiPrefs.auto_play_enabled, true);
			assert.equal(entry.uiPrefs.app_mode, 'music-player');
		} finally {
			await uninstall();
			entry.uiPrefs.auto_play_enabled = priorAutoPlay;
			entry.uiPrefs.app_mode = priorMode;
		}
	});

	it('adopts a track the Gig handover already plays instead of loading it again', async () => {
		const engineCalls = spyEngine();
		const lightCalls = spyLight();
		Object.assign(entry.libraryPreview, { stable_id: 'sid-carry', status: 'loading', position_ms: 0, duration_ms: 240_000 });
		carryToPlayer();
		const uninstall = entry.installTrackifySession();
		try {
			await new Promise((resolve) => setTimeout(resolve, 20));
			assert.deepEqual(lightCalls, [], 'no second play: it would jump back to the carry position');
			const deck = entry.trackifyLightDeckPort.read();
			assert.equal(deck.stable_id, 'sid-carry');
			assert.equal(deck.playing, true, 'a track being adopted counts as playing');
		} finally {
			await uninstall();
		}
		assert.deepEqual(engineCalls, []);
	});

	it('control: with no handover it plays the carry from where the room was', async () => {
		spyEngine();
		const lightCalls = spyLight();
		carryToPlayer();
		const uninstall = entry.installTrackifySession();
		try {
			await new Promise((resolve) => setTimeout(resolve, 20));
			assert.deepEqual(lightCalls[0], ['play', 'sid-carry', 0.25]);
		} finally {
			await uninstall();
		}
	});

	it('the light deck port reads the end of a track as its end, so AutoPlay advances', () => {
		spyLight();
		Object.assign(entry.libraryPreview, { stable_id: 'sid-carry', status: 'idle', position_ms: 240_000, duration_ms: 240_000 });
		const deck = entry.trackifyLightDeckPort.read();
		assert.equal(deck.playing, false);
		assert.equal(deck.position_ms, deck.duration_ms);
	});

	it('#16213: a loading track reads as loading, still playing for AutoPlay, then follows the playhead', () => {
		spyLight();
		Object.assign(entry.libraryPreview, { stable_id: 'sid-carry', status: 'loading', position_ms: 0, duration_ms: 240_000 });
		const loading = entry.readPlayerDeck();
		assert.equal(loading.loading, true, 'Player shows Loading, not Pause at 0:00');
		assert.equal(loading.playing, true);
		assert.equal(entry.trackifyLightDeckPort.read().playing, true, 'AutoPlay keeps the loading track');
		Object.assign(entry.libraryPreview, { status: 'playing', position_ms: 60_000 });
		assert.equal(entry.readPlayerDeck().loading, false);
		assert.equal(entry.trackifyLightDeckPort.read().position_ms, 60_000);
	});
});
