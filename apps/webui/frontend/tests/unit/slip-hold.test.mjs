// requirement: DECKUX-16938 (issue #9970, epic #9963)
// [if] SLIP is armed [then] a held hot cue returns to the hidden head on release and a pause keeps it advancing, [else stop].
/**
 * SLIP on a held hot cue and on pause (rekordbox manual p. 161, mimicked).
 *
 * Regression lines:
 * - if a held hot cue press with SLIP armed does not anchor the hidden head then broken
 * - if a held hot cue release does not return to the hidden head then broken
 * - if a release after a track load is applied to the new track then broken
 * - if a pause with SLIP armed stops the hidden head then broken
 * - if play after a slip pause does not resume from the hidden head then broken
 * - if the Rust engine accepts held or slip pause then broken
 * - if a plain hot_cue_trigger (no held) changes behaviour then broken
 * - if a seek on a slip-paused deck is overridden by the next play then broken
 * - if leaving a loop on a slip-paused deck throws then broken
 * - if a slip pause inside a slip loop resumes wrapped into that loop then broken
 * - if a slip pause past the end of the track resumes at the end, silent, then broken
 */
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { afterEach, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';
import {
	installLoadedDeckAudioGlobals,
	lastLoadedDeckAudioContext,
	stubLoadedDeckFetch
} from './fixtures/loaded-deck-harness.mjs';

globalThis.location ??= { search: '' };

const API_BASE = 'https://slip-hold.example.test';
const SID = 'd'.repeat(40);
const STUB_AUDIO_BYTES = 48_000 * 4 * 20;
const STRETCH_STUB = fileURLToPath(
	new URL('./fixtures/stretch-deck-processor-load-stub.ts', import.meta.url)
);

let hold;
let anchors;
let ipc;
let transition;
let originalFetch;

before(async () => {
	[hold, anchors, ipc, transition] = await Promise.all([
		loadTypeScriptModule('src/lib/rb/deck-slip-hold.ts'),
		loadTypeScriptModule('src/lib/player/transport/slip-anchor.ts'),
		loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts'),
		loadTypeScriptModule('tests/unit/fixtures/auto-play-next-transition-entry.ts', {
			viteApiBase: API_BASE,
			alias: { '$lib/rb/stretch-adapter': STRETCH_STUB }
		})
	]);
	originalFetch = globalThis.fetch;
});

// ------------------------------------------------------------- pure hold (fake port)

function fakePort(overrides = {}) {
	const st = {
		slip_enabled: true,
		slip_active: false,
		playing: true,
		load_generation: 1,
		...overrides
	};
	const calls = [];
	const logs = [];
	return {
		st,
		calls,
		logs,
		port: {
			deckState: () => st,
			anchorSlipAtNextSchedule: (deck) => {
				calls.push(['anchor', deck]);
				st.slip_active = true;
			},
			resumeSlip: async (deck) => {
				calls.push(['resume', deck]);
				st.slip_active = false;
			},
			log: (message) => logs.push(message)
		}
	};
}

afterEach(() => {
	for (const deck of [1, 2, 3, 4]) hold.clearDeckSlipHold(deck);
});

test('held hot cue with SLIP armed anchors once and release returns to the hidden head', async () => {
	const { port, calls } = fakePort();
	assert.equal(
		hold.pressSlipHotCue(port, 1, 'A'),
		true,
		'if an armed playing press takes no hold then broken'
	);
	assert.deepEqual(hold.deckSlipHoldQueryFields(1), { slip_hold: 'hot_cue' });
	assert.equal(await hold.releaseSlipHotCue(port, 1, 'A'), 'returned');
	assert.deepEqual(
		calls,
		[
			['anchor', 1],
			['resume', 1]
		],
		'if release does not return to the hidden head then broken'
	);
	assert.deepEqual(hold.deckSlipHoldQueryFields(1), { slip_hold: null });
});

test('without SLIP a held press is a plain trigger and its release is a logged ignore', async () => {
	const { port, calls, logs } = fakePort({ slip_enabled: false });
	assert.equal(hold.pressSlipHotCue(port, 1, 'A'), false);
	assert.equal(await hold.releaseSlipHotCue(port, 1, 'A'), 'ignored');
	assert.deepEqual(calls, [], 'if a release without SLIP seeks then broken');
	assert.match(logs[0], /release ignored: no held hot cue/);
});

test('an active anchor (loop or roll) is kept: a held press does not re-anchor', async () => {
	const { port, calls } = fakePort({ slip_active: true });
	assert.equal(hold.pressSlipHotCue(port, 2, 'B'), true);
	assert.deepEqual(calls, [], 'if an existing hidden head is replaced then broken');
});

test('a release after a track load is ignored with both generations named', async () => {
	const { port, st, calls, logs } = fakePort();
	hold.pressSlipHotCue(port, 1, 'A');
	st.load_generation = 2;
	assert.equal(await hold.releaseSlipHotCue(port, 1, 'A'), 'ignored');
	assert.deepEqual(
		calls,
		[['anchor', 1]],
		'if a stale release is applied to the new track then broken'
	);
	assert.match(logs[0], /track reloaded since press \(generation 1 -> 2\)/);
});

test('clearDeckSlipHold (track load) makes a later release a logged ignore', async () => {
	const { port, logs } = fakePort();
	hold.pressSlipHotCue(port, 1, 'A');
	hold.clearDeckSlipHold(1);
	assert.equal(await hold.releaseSlipHotCue(port, 1, 'A'), 'ignored');
	assert.match(logs[0], /no held hot cue/);
});

test('releasing another pad than the one holding is ignored', async () => {
	const { port, calls } = fakePort();
	hold.pressSlipHotCue(port, 1, 'A');
	assert.equal(await hold.releaseSlipHotCue(port, 1, 'C'), 'ignored');
	assert.equal(await hold.releaseSlipHotCue(port, 1, 'A'), 'returned');
	assert.deepEqual(calls, [
		['anchor', 1],
		['resume', 1]
	]);
});

test('a pause hold resumes once on the same track and is refused after a reload', () => {
	const { port, st, logs } = fakePort();
	hold.notePauseHold(port, 3);
	assert.deepEqual(hold.deckSlipHoldQueryFields(3), { slip_hold: 'pause' });
	assert.equal(hold.takePauseHold(port, 3), true);
	assert.equal(hold.takePauseHold(port, 3), false, 'if a pause hold resumes twice then broken');
	hold.notePauseHold(port, 3);
	st.load_generation = 5;
	assert.equal(hold.takePauseHold(port, 3), false);
	assert.match(logs[0], /resume ignored: track reloaded since pause \(generation 1 -> 5\)/);
});

test('slipAnchorAtProjection advances linearly through the shared algebra and clamps at EOF', () => {
	const anchor = anchors.slipAnchorAtProjection(10, 30, 1, 60);
	assert.equal(anchors.slipHiddenPositionWithTempoBoundaries(anchor, [], 14), 34);
	assert.equal(anchors.slipHiddenPositionWithTempoBoundaries(anchor, [], 100), 60);
	assert.equal(anchors.slipAnchorAtProjection(0, 61, 1, 60).startPositionSec, 60);
});

test('the Rust engine refuses held and slip pause by name, and nothing else', () => {
	for (const held of [true, false]) {
		assert.match(
			hold.slipRustRefusal({ type: 'hot_cue_trigger', deck: 1, slot: 'A', held }, false),
			/RUST_ENGINE_UNAVAILABLE: hot_cue_trigger held \(SLIP hot cue\)/
		);
	}
	assert.match(hold.slipRustRefusal({ type: 'play', deck: 1, playing: false }, true), /slip pause/);
	assert.equal(hold.slipRustRefusal({ type: 'play', deck: 1, playing: false }, false), null);
	assert.equal(hold.slipRustRefusal({ type: 'play', deck: 1, playing: true }, true), null);
	assert.equal(hold.slipRustRefusal({ type: 'hot_cue_trigger', deck: 1, slot: 'A' }, true), null);
});

// ------------------------------------------------------------- IPC (agent parity)

test('hot_cue_trigger parses held true / false and refuses a non-boolean', () => {
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({ type: 'hot_cue_trigger', deck: 1, slot: 'A', held: true }),
		{
			type: 'hot_cue_trigger',
			deck: 1,
			slot: 'A',
			held: true
		}
	);
	assert.deepEqual(
		ipc.parsePerformanceCommandForTest({ type: 'hot_cue_trigger', deck: 1, slot: 'A' }),
		{
			type: 'hot_cue_trigger',
			deck: 1,
			slot: 'A'
		},
		'if a plain trigger gains a held key then broken'
	);
	assert.throws(
		() =>
			ipc.parsePerformanceCommandForTest({
				type: 'hot_cue_trigger',
				deck: 1,
				slot: 'A',
				held: 'yes'
			}),
		/held must be boolean/
	);
});

const POINT_CUE = {
	slot: 'A',
	in_ms: 4000,
	out_ms: null,
	is_loop: false,
	beat_loop_size: null,
	color_table_index: null,
	comment: null
};

function slipDriver() {
	const calls = [];
	return {
		calls,
		driver: {
			stableId: () => 'loaded-track',
			refresh: async () => {},
			triggerState: () => ({
				cue: POINT_CUE,
				playing: true,
				loopEngaged: false,
				positionSec: 1.8,
				beats: []
			}),
			jump: async (deck, positionMs) => {
				calls.push(['jump', deck, positionMs]);
			},
			arm: async () => 11,
			engageLoop: async () => {},
			contextTimeNowSec: () => 10,
			slipHold: (deck, slot) => {
				calls.push(['slipHold', deck, slot]);
				return true;
			},
			slipRelease: async (deck, slot) => {
				calls.push(['slipRelease', deck, slot]);
				return 'returned';
			}
		}
	};
}

test('held press anchors before the jump, release never jumps, plain trigger is unchanged', async () => {
	globalThis.window = {};
	const originalBeatSyncMax = ipc.uiPrefs.beat_sync_max;
	ipc.uiPrefs.beat_sync_max = false;
	const { calls, driver } = slipDriver();
	const resetDriver = ipc.installPerformanceHotCueDriverForTest(driver);
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await window.musicDjToolsPerformance.dispatch({
			type: 'hot_cue_trigger',
			deck: 1,
			slot: 'A',
			held: true
		});
		await window.musicDjToolsPerformance.dispatch({
			type: 'hot_cue_trigger',
			deck: 1,
			slot: 'A',
			held: false
		});
		await window.musicDjToolsPerformance.dispatch({ type: 'hot_cue_trigger', deck: 1, slot: 'A' });
		assert.deepEqual(calls, [
			['slipHold', 1, 'A'],
			['jump', 1, 4000],
			['slipRelease', 1, 'A'],
			['jump', 1, 4000]
		]);
		const state = await window.musicDjToolsPerformance.dispatch({
			type: 'slip',
			deck: 1,
			enabled: false
		});
		assert.ok(
			'slip_hold' in state.decks[1],
			'if the snapshot hides slip_hold from agents then broken'
		);
	} finally {
		uninstall();
		resetDriver();
		delete globalThis.window;
		ipc.uiPrefs.beat_sync_max = originalBeatSyncMax;
	}
});

// ------------------------------------------------------------- engine (loaded-deck harness)

async function withLoadedDeck(run) {
	installLoadedDeckAudioGlobals(API_BASE, 'slip-hold-test');
	const beats = [];
	for (let i = 0; i < 32; i++) beats.push({ n: (i % 4) + 1, bpm: 128, t: i * 0.469 });
	stubLoadedDeckFetch(SID, beats, STUB_AUDIO_BYTES);
	const uninstall = transition.installPerformanceBrowserIpc();
	try {
		await transition.engine.load(1, SID);
		const ctx = lastLoadedDeckAudioContext();
		ctx.getOutputTimestamp = () => ({
			contextTime: ctx.currentTime,
			performanceTime: performance.now()
		}); // a presented clock that ages with the context
		await run(transition.deckStates[1], ctx);
	} finally {
		uninstall();
		globalThis.fetch = originalFetch;
		installLoadedDeckAudioGlobals(API_BASE, 'slip-hold-test');
		await transition.engine.dispose();
	}
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 30));

/** The harness clock is frozen: age it past the play's schedule so the start commits. */
async function playAndCommit(ctx) {
	await transition.engine.play(1);
	ctx.currentTime += 1;
	await tick();
}

test('engine: pause with SLIP armed keeps the hidden head advancing and play resumes there', async () => {
	await withLoadedDeck(async (st, ctx) => {
		await transition.engine.setSlip(1, true);
		await playAndCommit(ctx);
		await transition.engine.pause(1);
		assert.equal(st.playing, false);
		assert.equal(st.slip_active, true, 'if a slip pause clears the hidden head then broken');
		assert.equal(transition.deckSlipHoldQuery(1).slip_hold, 'pause');
		const pausedAtMs = st.slip_position_ms;
		assert.equal(typeof pausedAtMs, 'number');
		ctx.currentTime += 3;
		await tick();
		assert.ok(
			st.slip_position_ms > pausedAtMs + 2900,
			`if the hidden head stops while paused then broken (${pausedAtMs} -> ${st.slip_position_ms})`
		);
		const hiddenMs = st.slip_position_ms;
		const audiblePausedMs = st.position_ms;
		assert.ok(
			audiblePausedMs < hiddenMs - 2900,
			`the audible head must have stayed paused (${audiblePausedMs} vs ${hiddenMs})`
		);
		await transition.engine.play(1);
		assert.ok(
			Math.abs(st.position_ms - hiddenMs) < 100,
			`if play does not resume from the hidden head then broken (${st.position_ms} vs ${hiddenMs})`
		);
		assert.equal(st.slip_active, false, 'if play does not consume the slip pause then broken');
		assert.equal(transition.deckSlipHoldQuery(1).slip_hold, null);
	});
});

test('engine: pause without SLIP is a plain pause', async () => {
	await withLoadedDeck(async (st, ctx) => {
		await playAndCommit(ctx);
		await transition.engine.pause(1);
		assert.equal(st.slip_active, false);
		assert.equal(transition.deckSlipHoldQuery(1).slip_hold, null);
	});
});

test('engine: held hot cue anchors at the pre-jump head and release clears it; a reload drops the hold', async () => {
	await withLoadedDeck(async (st, ctx) => {
		await transition.engine.setSlip(1, true);
		await playAndCommit(ctx);
		const preJumpMs = st.position_ms;
		assert.equal(transition.engine.holdHotCueSlip(1, 'A'), true);
		assert.equal(st.slip_active, true);
		assert.ok(
			Math.abs(st.slip_position_ms - preJumpMs) < 200,
			`if the anchor is not the pre-jump head then broken (${st.slip_position_ms} vs ${preJumpMs})`
		);
		await transition.engine.quantizedSeek(1, 8000, true);
		assert.equal(st.slip_active, true, 'if the hot cue jump drops the hidden head then broken');
		assert.equal(await transition.engine.releaseHotCueSlip(1, 'A'), 'returned');
		assert.equal(st.slip_active, false);
		assert.equal(transition.engine.holdHotCueSlip(1, 'B'), true);
		await transition.engine.pause(1);
		ctx.currentTime += 1;
		await tick();
		await transition.engine.load(1, SID);
		assert.equal(
			await transition.engine.releaseHotCueSlip(1, 'B'),
			'ignored',
			'if a release after a load reaches the new track then broken'
		);
	});
});

test('engine: an explicit seek on a slip-paused deck wins over the hidden head', async () => {
	await withLoadedDeck(async (st, ctx) => {
		await transition.engine.setSlip(1, true);
		await playAndCommit(ctx);
		await transition.engine.pause(1);
		ctx.currentTime += 1;
		await tick();
		await transition.engine.quantizedSeek(1, 5000, true);
		assert.equal(st.slip_active, false, 'if a seek leaves the hidden head in charge then broken');
		ctx.currentTime += 3;
		await tick();
		await transition.engine.play(1);
		assert.ok(
			Math.abs(st.position_ms - 5000) < 100,
			`if play overrides the seek then broken (${st.position_ms})`
		);
	});
});

test('engine: leaving a loop on a slip-paused deck drops the loop and never throws', async () => {
	await withLoadedDeck(async (st, ctx) => {
		await transition.engine.setSlip(1, true);
		await playAndCommit(ctx);
		await transition.engine.setLoop(1, { in_ms: 500, out_ms: 2500 }, false);
		assert.equal(st.slip_active, true, 'control: the loop anchored SLIP');
		ctx.currentTime += 1;
		await tick();
		await transition.engine.pause(1);
		ctx.currentTime += 1;
		await tick();
		await transition.engine.setLoop(1, null);
		assert.equal(st.loop, null);
		assert.equal(transition.deckSlipHoldQuery(1).slip_hold, 'pause', 'the hidden head still runs');
	});
});

test('engine: a slip pause inside a slip loop resumes at the hidden head, out of the loop', async () => {
	await withLoadedDeck(async (st, ctx) => {
		await transition.engine.setSlip(1, true);
		await playAndCommit(ctx);
		await transition.engine.setLoop(1, { in_ms: 500, out_ms: 1500 }, false);
		ctx.currentTime += 1;
		await tick();
		await transition.engine.pause(1);
		ctx.currentTime += 6;
		await tick();
		const hiddenMs = st.slip_position_ms;
		assert.ok(hiddenMs > 5000, `control: the hidden head left the loop (${hiddenMs})`);
		await transition.engine.play(1);
		assert.equal(st.loop, null, 'if the slip loop survives the return then broken');
		assert.ok(
			Math.abs(st.position_ms - hiddenMs) < 100,
			`if the return wraps into the loop then broken (${st.position_ms} vs ${hiddenMs})`
		);
	});
});

test('engine: a slip pause that outlasts the track restarts it, as a finished track does', async () => {
	await withLoadedDeck(async (st, ctx) => {
		await transition.engine.setSlip(1, true);
		await playAndCommit(ctx);
		await transition.engine.pause(1);
		ctx.currentTime += 600;
		await tick();
		await transition.engine.play(1);
		assert.ok(
			st.position_ms < 15_000,
			`if play starts at the end of the track then broken (${st.position_ms})`
		);
	});
});
