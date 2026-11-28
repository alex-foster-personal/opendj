// requirement: FXTRANS-9847
// [if] echo_out is sent with an unknown key, a bad deck, beats 3, division 0.3 or at 0 / 1.5 [then] the validator throws naming the field
// [if] press + beats lands mid-bar [then] the exit downbeat E is the next bar line, and exactly on a bar line it is that bar line
// [if] at names a bar [then] E is that downbeat; a past bar refuses ECHO_OUT_AT_PAST and a bar beyond the grid ECHO_OUT_AT_RANGE
// [if] the deck plays at ratio 1.05 [then] context time to E is track time / 1.05
// [if] 124 BPM division 1/2 [then] the echo line is 242 ms +- 1 ms
// [if] the deck has no BPM [then] ECHO_OUT_NO_TEMPO names the deck; paused, looping and gridless decks refuse too
// [if] a slow tempo would ring past E + 12 s [then] a guard fades the loop over [E + 11, E + 12] s
// [if] the plan is scheduled [then] the send ramps 0 -> 0.7 ending at E and dry gate and echo input close over 3 ms at E, no fader / EQ / filter event
// [if] a second echo_out arrives on a sending deck [then] it refuses ECHO_OUT_ACTIVE and the first schedule is untouched
// [if] the close passes [then] the deck pauses once and the state is tail; past the tail it is idle and the effect and knob are restored
// [if] the deck plays again during the tail [then] the dry reopens on a ramp and the channel is released at once
// [if] Rust engine mode is on [then] echo_out is refused by name
import assert from 'node:assert/strict';
import { after, before, beforeEach, describe, test } from 'node:test';

import { fakeContext } from './fixtures/color-fx-schedule-fakes.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let pure;
let graph;
let live;
let channel;
let player;
let ipc;
let rust;
let echoOutPure;
let echoOut;

function channelState() {
	return {
		trim: 0.5,
		eq_low: 0.5,
		eq_mid: 0.5,
		eq_high: 0.5,
		filter: 0.5,
		fader: 1,
		cue_enabled: false,
		assign: 'thru'
	};
}

function buildChannels(ctx) {
	const byDeck = {};
	const channels = { 1: channelState(), 2: channelState(), 3: channelState(), 4: channelState() };
	channel.buildDeckChannelGraph({
		eqVoicing: 'current',
		ctx,
		mixerState: { channels, crossfader: 0.5 },
		masterGain: ctx.createGain(),
		externalMerger: null,
		routing: null,
		cueSum: ctx.createGain(),
		xfGainFor: () => 1,
		onDeck: (deck, nodes) => {
			byDeck[deck] = nodes;
		}
	});
	return byDeck;
}

const BPM = 124;
const BEAT = 60 / BPM;

/** A 4/4 grid at `bpm` from t = 0, `bars` bars long. */
function grid(bpm = BPM, bars = 64) {
	const beat = 60 / bpm;
	return Array.from({ length: bars * 4 }, (_, i) => ({ n: (i % 4) + 1, bpm, t: i * beat }));
}

function input(overrides = {}) {
	return {
		deck: 1,
		playing: true,
		loopEngaged: false,
		beats: grid(),
		positionSec: 4 * BEAT * 3 + BEAT * 1.5, // bar 4, beat 2.5
		tempoRatio: 1,
		bpm: BPM,
		nowCtxSec: 100,
		...overrides
	};
}

const near = (a, b, eps = 1e-9) => Math.abs(a - b) <= eps;

before(async () => {
	({ pure, graph, live, channel, player, ipc, rust, echoOutPure, echoOut } =
		await loadTypeScriptModule('tests/unit/fixtures/color-fx-entry.ts', {
			viteApiBase: 'http://127.0.0.1:9'
		}));
});

after(() => {
	echoOut._resetEchoOutForTests();
	live._resetColorFxForTests();
});

describe('echo_out pure half', () => {
	test('the validator takes the exact keys and fills no defaults', () => {
		assert.deepEqual(echoOutPure.parseEchoOutCommand({ type: 'echo_out', deck: 2 }), {
			type: 'echo_out',
			deck: 2
		});
		assert.deepEqual(
			echoOutPure.parseEchoOutCommand({
				type: 'echo_out',
				deck: 3,
				beats: 8,
				division: 0.75,
				at: 9
			}),
			{ type: 'echo_out', deck: 3, beats: 8, division: 0.75, at: 9 }
		);
		const bad = [
			[{ type: 'echo_out', deck: 1, level: 1 }, /level/],
			[{ type: 'echo_out', deck: 5 }, /deck/],
			[{ type: 'echo_out', deck: 1, beats: 3 }, /beats/],
			[{ type: 'echo_out', deck: 1, division: 0.3 }, /division/],
			[{ type: 'echo_out', deck: 1, at: 0 }, /at/],
			[{ type: 'echo_out', deck: 1, at: 1.5 }, /at/]
		];
		for (const [record, field] of bad)
			assert.throws(() => echoOutPure.parseEchoOutCommand(record), field, JSON.stringify(record));
	});

	test('E is the first bar line at or after press + beats; the send window ends there', () => {
		const plan = echoOutPure.planEchoOut({ type: 'echo_out', deck: 1 }, input());
		// press at bar 4 beat 2.5 (track beat 13.5), + 2 beats = 15.5 -> next downbeat is beat 16 = bar 5
		assert.equal(plan.exitBar, 5);
		assert.ok(near(plan.exitPositionSec, 16 * BEAT));
		assert.ok(near(plan.exitCtxSec, 100 + 2.5 * BEAT));
		assert.ok(
			near(plan.sendStartCtxSec, plan.exitCtxSec - 2 * BEAT),
			'send opens 2 beats before E'
		);
		assert.equal(plan.division, 0.5, 'default division 1/2');
		assert.equal(plan.sendPeak, 0.7);
		assert.ok(near(plan.closeEndCtxSec, plan.exitCtxSec + 0.003));
		// exactly on a bar line: press on beat 14, + 2 = 16, which is itself a downbeat
		const exact = echoOutPure.planEchoOut(
			{ type: 'echo_out', deck: 1 },
			input({ positionSec: 14 * BEAT })
		);
		assert.equal(exact.exitBar, 5, 'a bar line exactly at press + beats is E');
		// beats 1 from beat 13.5 -> 14.5 -> bar 5 too; beats 4 -> 17.5 -> bar 6
		assert.equal(
			echoOutPure.planEchoOut({ type: 'echo_out', deck: 1, beats: 4 }, input()).exitBar,
			6
		);
	});

	test('at names the exit bar; a past bar or a bar beyond the grid refuses', () => {
		const plan = echoOutPure.planEchoOut({ type: 'echo_out', deck: 1, at: 9 }, input());
		assert.equal(plan.exitBar, 9);
		assert.ok(near(plan.exitPositionSec, 32 * BEAT));
		assert.throws(
			() => echoOutPure.planEchoOut({ type: 'echo_out', deck: 1, at: 2 }, input()),
			/ECHO_OUT_AT_PAST: deck 1/
		);
		assert.throws(
			() => echoOutPure.planEchoOut({ type: 'echo_out', deck: 1, at: 65 }, input()),
			/ECHO_OUT_AT_RANGE: deck 1/
		);
	});

	test('a pitched deck maps track seconds to context seconds by the ratio', () => {
		const plan = echoOutPure.planEchoOut(
			{ type: 'echo_out', deck: 1 },
			input({ tempoRatio: 1.05, bpm: BPM * 1.05 })
		);
		assert.ok(near(plan.exitCtxSec, 100 + (16 * BEAT - 13.5 * BEAT) / 1.05, 1e-9));
	});

	test('the echo line at 124 BPM 1/2 is 242 ms +- 1 ms', () => {
		const plan = echoOutPure.planEchoOut({ type: 'echo_out', deck: 1 }, input());
		assert.ok(Math.abs(plan.echoSeconds * 1000 - 242) <= 1, `${plan.echoSeconds * 1000} ms`);
	});

	test('refusals are coded and name the deck', () => {
		const cmd = { type: 'echo_out', deck: 3 };
		const refuse = (over, code) =>
			assert.throws(
				() => echoOutPure.planEchoOut(cmd, input({ deck: 3, ...over })),
				(e) =>
					e instanceof echoOutPure.EchoOutRefused && e.code === code && /deck 3/.test(e.message),
				code
			);
		refuse({ bpm: null }, 'ECHO_OUT_NO_TEMPO');
		refuse({ playing: false }, 'ECHO_OUT_NOT_PLAYING');
		refuse({ loopEngaged: true }, 'ECHO_OUT_LOOP');
		refuse({ beats: null }, 'ECHO_OUT_NO_GRID');
		refuse({ beats: grid().map((b) => ({ ...b, bar_phase_untrusted: true })) }, 'ECHO_OUT_NO_GRID');
		refuse({ positionSec: 63.9 * 4 * BEAT }, 'ECHO_OUT_NO_GRID');
	});

	test('the tail is below the floor by E + 12 s: natural at 124 BPM, guarded at 40 BPM division 1', () => {
		const fast = echoOutPure.planEchoOut({ type: 'echo_out', deck: 1 }, input());
		assert.equal(fast.guard, null);
		assert.ok(fast.restoreCtxSec <= fast.exitCtxSec + 12);
		assert.equal(echoOutPure.echoOutTailRepeats(), 18);
		const slowBeat = 60 / 40;
		const slow = echoOutPure.planEchoOut(
			{ type: 'echo_out', deck: 1, division: 1 },
			input({ bpm: 40, beats: grid(40), positionSec: 13.5 * slowBeat })
		);
		assert.ok(slow.guard !== null, 'slow tails get the guard');
		assert.ok(
			near(slow.guard.fadeStartCtxSec, slow.exitCtxSec + 11) &&
				near(slow.guard.fadeEndCtxSec, slow.exitCtxSec + 12)
		);
	});
});

describe('echo_out graph', () => {
	test('the dry gate sits after the send taps; the returns bypass it', () => {
		const ctx = fakeContext();
		const nodes = buildChannels(ctx)[1];
		const g = graph.buildColorFxGraph(ctx, nodes.colorBus, [nodes.cue, nodes.fader]);
		assert.ok(nodes.colorBus.outputs.has(g.toneDark) && nodes.colorBus.outputs.has(nodes.dryGate));
		assert.ok(g.echoReturn.outputs.has(nodes.fader) && !g.echoReturn.outputs.has(nodes.dryGate));
	});

	test('the schedule ramps the send to E and closes dry and echo input over 3 ms at E; nothing else moves', () => {
		const ctx = fakeContext();
		const nodes = buildChannels(ctx)[1];
		const g = graph.buildColorFxGraph(ctx, nodes.colorBus, [nodes.cue, nodes.fader]);
		const plan = echoOutPure.planEchoOut({ type: 'echo_out', deck: 1 }, input());
		const untouched = [
			nodes.fader.gain,
			nodes.cue.gain,
			nodes.low.gain,
			nodes.mid.gain,
			nodes.high.gain,
			nodes.filterDry.gain,
			nodes.filterLp.frequency
		];
		graph.scheduleEchoOutGraph(nodes, g, plan);
		assert.deepEqual(g.darkSend.gain.events, [
			['set', 0, plan.sendStartCtxSec],
			['linear', 0.7, plan.exitCtxSec]
		]);
		for (const param of [nodes.dryGate.gain, g.echoIn.gain]) {
			assert.deepEqual(param.events, [
				['set', 1, plan.exitCtxSec],
				['linear', 0, plan.exitCtxSec + 0.003]
			]);
		}
		assert.deepEqual(g.brightSend.gain.events, [], 'the bright send stays shut');
		for (const param of untouched)
			assert.deepEqual(param.events, [], 'fader, cue, EQ and filter untouched');
		assert.deepEqual(g.echoReturn.gain.events, [], 'no guard at 124 BPM');
	});
});

describe('echo_out live', () => {
	let ctx;
	let nodes;
	let waits;
	let transport;
	let pauses;

	function port() {
		return {
			now: () => ctx.currentTime,
			input: (deck) => input({ deck, nowCtxSec: ctx.currentTime }),
			transport: () => ({ ...transport }),
			pause: (deck) => {
				pauses.push(deck);
				transport.playing = false;
			},
			waitUntilContextSec: (sec) =>
				new Promise((resolve) => {
					if (ctx.currentTime >= sec) resolve();
					else waits.push({ sec, resolve });
				}),
			holdChannel: live.holdColorChannelForEchoOut,
			releaseChannel: live.releaseColorChannel,
			channelHeld: live.colorChannelHeld,
			reportError: (error) => {
				throw error;
			}
		};
	}

	/** Move the fake audio clock to `sec`, waking every wait due by then (repeatedly, as the watcher re-arms). */
	async function advanceTo(sec) {
		const flush = () => new Promise((resolve) => setImmediate(resolve));
		for (;;) {
			await flush();
			const due = waits.filter((w) => w.sec <= sec);
			if (due.length === 0) break;
			ctx.currentTime = Math.max(ctx.currentTime, Math.min(...due.map((w) => w.sec)));
			const fire = waits.filter((w) => w.sec <= ctx.currentTime);
			waits = waits.filter((w) => w.sec > ctx.currentTime);
			for (const w of fire) w.resolve();
		}
		ctx.currentTime = Math.max(ctx.currentTime, sec);
		await flush();
	}

	beforeEach(() => {
		echoOut._resetEchoOutForTests();
		live._resetColorFxForTests();
		const st = player.deckStates[1];
		st.bpm = BPM;
		st.pitch = 1;
		st.anlz = null;
		st.stable_id = 'track-1';
		ctx = fakeContext();
		nodes = buildChannels(ctx)[1];
		waits = [];
		pauses = [];
		transport = { playing: true, stable_id: 'track-1' };
		live.applyColorFxSettings({ deck: 1, effect: 'space' });
		live.applyColorKnob(1, nodes, 0.3);
		echoOut._setEchoOutPortForTests(port());
	});

	test('dispatch -> sending -> tail -> idle, restoring the effect and knob; a second press refuses', async () => {
		const hadWindow = 'window' in globalThis;
		if (!hadWindow) globalThis.window = {};
		const hadLocation = 'location' in globalThis;
		if (!hadLocation) globalThis.location = new URL('http://127.0.0.1/performance');
		const uninstall = ipc.installPerformanceBrowserIpc();
		const dispatch = (command) => globalThis.window.musicDjToolsPerformance.dispatch(command);
		const mixerBefore = JSON.stringify(ipc.queryPerformanceState().mixer.channels[1]);
		try {
			await dispatch({ type: 'echo_out', deck: 1 });
			assert.deepEqual(ipc.queryPerformanceState().echo_out[1], {
				state: 'sending',
				exit_bar: 5,
				division: 0.5
			});
			assert.deepEqual(ipc.queryPerformanceState().echo_out[2], {
				state: 'idle',
				exit_bar: null,
				division: null
			});
			assert.equal(live.colorFx[1].effect, 'echo', 'the release FX takes the color channel');
			const g = live._colorFxGraphForTests(1);
			const sendEvents = JSON.stringify(g.darkSend.gain.events);
			await assert.rejects(
				dispatch({ type: 'echo_out', deck: 1, beats: 8 }),
				/ECHO_OUT_ACTIVE: deck 1/
			);
			assert.equal(
				JSON.stringify(g.darkSend.gain.events),
				sendEvents,
				'the first schedule is untouched'
			);
			// A knob turn during the run is what the restore plays; it does not re-drive now.
			live.applyColorKnob(1, nodes, 0.2);
			assert.equal(
				JSON.stringify(g.darkSend.gain.events),
				sendEvents,
				'the knob did not cancel the ramp'
			);
			const plan = echoOutPure.planEchoOut({ type: 'echo_out', deck: 1 }, input({ nowCtxSec: 10 }));
			await advanceTo(plan.closeEndCtxSec);
			assert.deepEqual(pauses, [1], 'paused once, after the dry closed');
			assert.equal(ipc.queryPerformanceState().echo_out[1].state, 'tail');
			await advanceTo(plan.restoreCtxSec + 0.1);
			await echoOut._echoOutDoneForTests(1);
			assert.equal(ipc.queryPerformanceState().echo_out[1].state, 'idle');
			assert.equal(live.colorFx[1].effect, 'space', 'effect restored');
			assert.equal(nodes.dryGate.gain.landing(), 1, 'dry gate back at unity');
			assert.equal(
				g.darkSend.gain.landing() > 0,
				true,
				'the knob turned during the tail (0.2) drives SPACE again'
			);
			assert.equal(
				JSON.stringify(ipc.queryPerformanceState().mixer.channels[1]),
				mixerBefore,
				'fader, EQ and filter unchanged'
			);
		} finally {
			uninstall();
			if (!hadWindow) delete globalThis.window;
			if (!hadLocation) delete globalThis.location;
		}
	});

	test('the deck playing again during the tail restores at once with a ramped dry reopen', async () => {
		echoOut.startEchoOut({ type: 'echo_out', deck: 1 });
		const plan = echoOutPure.planEchoOut({ type: 'echo_out', deck: 1 }, input({ nowCtxSec: 10 }));
		await advanceTo(plan.closeEndCtxSec + 0.05);
		assert.equal(echoOut.echoOut[1].state, 'tail');
		transport.playing = true;
		await advanceTo(plan.closeEndCtxSec + 0.2);
		await echoOut._echoOutDoneForTests(1);
		assert.equal(echoOut.echoOut[1].state, 'idle');
		const events = nodes.dryGate.gain.events;
		assert.deepEqual(events.at(-1)[0], 'linear', 'reopened on a ramp, not a step');
		assert.equal(events.at(-1)[1], 1);
		assert.equal(live.colorFx[1].effect, 'space');
	});

	test('a deck that never left FILTER can echo out, and returns to FILTER', async () => {
		live._resetColorFxForTests();
		nodes = buildChannels(ctx)[1];
		echoOut.startEchoOut({ type: 'echo_out', deck: 1, beats: 1 });
		assert.equal(live.colorFx[1].effect, 'echo');
		const plan = echoOutPure.planEchoOut(
			{ type: 'echo_out', deck: 1, beats: 1 },
			input({ nowCtxSec: 10 })
		);
		await advanceTo(plan.restoreCtxSec + 0.1);
		await echoOut._echoOutDoneForTests(1);
		assert.equal(live.colorFx[1].effect, 'filter');
		assert.equal(echoOut.echoOut[1].state, 'idle');
	});

	test('no BPM refuses with ECHO_OUT_NO_TEMPO and leaves the channel alone', () => {
		echoOut._setEchoOutPortForTests({ ...port(), input: (deck) => input({ deck, bpm: null }) });
		assert.throws(
			() => echoOut.startEchoOut({ type: 'echo_out', deck: 1 }),
			/ECHO_OUT_NO_TEMPO: deck 1/
		);
		assert.equal(live.colorFx[1].effect, 'space');
		assert.equal(echoOut.echoOut[1].state, 'idle');
	});

	test('Rust engine mode refuses echo_out by name', async () => {
		rust.rustMode.enabled = true;
		try {
			await assert.rejects(
				rust.executeInRustEngine({ type: 'echo_out', deck: 1 }),
				/RUST_ENGINE_UNAVAILABLE: echo_out/
			);
		} finally {
			rust.rustMode.enabled = false;
		}
	});
});

void pure;
