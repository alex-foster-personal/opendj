// requirement: TRACKIFY-16472
// [if] a person picks or queues a track in Play [then] autoplay plays it through the real dispatcher, [else stop].
import assert from 'node:assert/strict';
import { afterEach, before, beforeEach, describe, it, mock } from 'node:test';

import { importBundledSource } from './import-bundled-source.mjs';
import { bundleTrackifyControllerEntry } from './trackify-controller-harness.mjs';

const settle = () => new Promise((resolve) => setImmediate(resolve));
const DURATION_MS = 200_000;
const row = (stable_id, key = '8A', bpm = 124) => ({
	stable_id,
	key,
	bpm,
	file_exists: true,
	title: `T ${stable_id}`,
	artist: null
});

/** @type {string} */
let bundleText;
/** @type {Record<string, any>} */
let entry;
let uninstalls = [];

/** The audio transport boundary only; every command still runs the real dispatcher. */
function installFakeTransport() {
	const log = [];
	entry.engine.load = async (deckId, stableId) => {
		log.push(`load ${stableId}`);
		Object.assign(entry.deckStates[deckId], {
			stable_id: stableId,
			duration_ms: DURATION_MS,
			position_ms: 0,
			playing: false
		});
	};
	entry.engine.unload = async (deckId) => {
		log.push(`unload ${entry.deckStates[deckId].stable_id}`);
		Object.assign(entry.deckStates[deckId], {
			stable_id: null,
			duration_ms: null,
			position_ms: 0,
			playing: false
		});
	};
	entry.engine.play = async (deckId) => {
		log.push(`play ${entry.deckStates[deckId].stable_id}`);
		entry.deckStates[deckId].playing = true;
	};
	entry.engine.pause = async (deckId) => {
		entry.deckStates[deckId].playing = false;
	};
	entry.engine.quantizedSeek = async (deckId, positionMs) => {
		log.push(`seek ${positionMs}`);
		entry.deckStates[deckId].position_ms = positionMs;
	};
	return log;
}

async function tick() {
	mock.timers.tick(250);
	await settle();
	await settle();
}

function endTrack() {
	const deck = entry.deckStates[entry.TRACKIFY_DECK_ID];
	deck.position_ms = DURATION_MS;
	deck.playing = false;
}

describe(
	'trackify queue, shuffle and play-now (PLAY-16457, real dispatcher)',
	{ concurrency: false },
	() => {
		before(async () => {
			bundleText = await bundleTrackifyControllerEntry();
		});

		beforeEach(async () => {
			entry = await importBundledSource(bundleText, 'trackify-autoplay-entry');
			globalThis.window = {};
			uninstalls = [entry.installPerformanceBrowserIpc()];
			entry.uiPrefs.auto_play_enabled = true;
			entry.uiPrefs.auto_play_enforce_order = true;
			mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
		});

		afterEach(() => {
			for (const off of uninstalls.reverse()) off();
			mock.timers.reset();
			delete globalThis.window;
		});

		it('a queued track plays next at track end, ahead of the playlist, and leaves the queue', async () => {
			const log = installFakeTransport();
			entry.e2ePrimeTrackifyFeed([row('a'), row('b'), row('c')]);
			uninstalls.push(entry.installTrackifyAutoplay());
			await tick();
			assert.equal(entry.readTrackifyAutoplayState().deck.stable_id, 'a');
			entry.enqueueTrackify('c');
			assert.deepEqual(entry.readTrackifyAutoplayState().queue, ['c']);
			assert.deepEqual(entry.readTrackifyAutoplayState().up_next, ['c', 'b']);
			endTrack();
			await tick();
			const state = entry.readTrackifyAutoplayState();
			assert.equal(state.deck.stable_id, 'c');
			assert.equal(state.deck.playing, true);
			assert.deepEqual(state.queue, []);
			assert.ok(log.includes('play c'));
		});

		it('play-now replaces the playing track, even with AutoPlay off, and skip back returns to it', async () => {
			const log = installFakeTransport();
			entry.e2ePrimeTrackifyFeed([row('a'), row('b'), row('c')]);
			uninstalls.push(entry.installTrackifyAutoplay());
			await tick();
			entry.uiPrefs.auto_play_enabled = false;
			entry.requestTrackifyPlayNow('c');
			await tick();
			assert.equal(entry.readTrackifyAutoplayState().deck.stable_id, 'c');
			assert.equal(entry.readTrackifyAutoplayState().deck.playing, true);
			// Under 3 s in: back goes to the previous track, not a restart.
			assert.equal(await entry.requestTrackifyPrevious(), 'previous');
			await tick();
			assert.equal(entry.readTrackifyAutoplayState().deck.stable_id, 'a');
			// Past 3 s: back restarts the track instead (seek to 0, no load).
			entry.deckStates[entry.TRACKIFY_DECK_ID].position_ms = 60_000;
			const loadsBefore = log.filter((l) => l.startsWith('load')).length;
			assert.equal(await entry.requestTrackifyPrevious(), 'restart');
			assert.equal(log.filter((l) => l.startsWith('load')).length, loadsBefore);
		});

		it('play-now and queue_add refuse a track that is not in the feed, loud', () => {
			entry.e2ePrimeTrackifyFeed([row('a')]);
			assert.throws(() => entry.requestTrackifyPlayNow('zz'), /not in the current feed/);
			assert.throws(() => entry.enqueueTrackify('zz'), /not in the current feed/);
			assert.throws(
				() => entry.enqueueTrackifyRow({ ...row('m'), file_exists: false }),
				/no audio file/
			);
		});

		it('the browser IPC sets the shuffle mode, edits the queue, and rejects an unknown mode', async () => {
			installFakeTransport();
			entry.e2ePrimeTrackifyFeed([row('a'), row('b'), row('c')]);
			uninstalls.push(entry.installTrackifyAutoplay());
			uninstalls.push(entry.installTrackifyBrowserIpc());
			await tick();
			const ipc = globalThis.window.musicDjToolsTrackify;
			assert.equal(ipc.query().shuffle_mode, 'off');
			assert.equal(ipc.set_shuffle('smart').shuffle_mode, 'smart');
			assert.throws(() => ipc.set_shuffle('repeat'), /off, shuffle, smart/);
			assert.deepEqual(ipc.queue_add('b').queue, ['b']);
			assert.deepEqual(ipc.queue_remove('b').queue, []);
			ipc.queue_add('c');
			assert.deepEqual(ipc.queue_clear().queue, []);
			assert.equal(typeof ipc.select_playlist, 'function');
			await assert.rejects(ipc.select_playlist(''), /playlist id/);
		});
	}
);
