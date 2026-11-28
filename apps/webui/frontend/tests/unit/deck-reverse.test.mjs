// requirement: DECKUX-16907
// [if] REV runs for 2 s at tempo 1.08 from 30 s [then] the playhead reads 27.84 s, [else stop].
// [if] REV turns off with SLIP active [then] forward play resumes at the SLIP hidden position, [else stop].
// [if] the `reverse` command is malformed [then] the IPC guard throws, [else stop].
/**
 * DECKUX-16907: deck REV (rekordbox REVERSE). The pure reverse math, the IPC
 * guard's `reverse` branch, and the controller's decisions over recording ports.
 * The real engine path is covered in deck-reverse-engine.test.mjs.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let rev;
let guards;

before(async () => {
	rev = await loadTypeScriptModule('src/lib/rb/deck-reverse.ts');
	guards = await loadTypeScriptModule('src/lib/rb/performance-ipc-guards.ts');
});

const near = (actual, expected, what) =>
	assert.ok(Math.abs(actual - expected) < 1e-9, `${what}: ${actual} != ${expected}`);
const anchor = (overrides = {}) =>
	rev.createReverseAnchor({
		startContextTime: 10,
		startPositionSec: 30,
		tempoRatio: 1.08,
		durationSec: 180,
		...overrides
	});

//----- pure math

test('reverse playhead moves backwards at the deck tempo', () => {
	near(rev.reversePositionSecAt(anchor(), 12), 27.84, 'after 2 s at 1.08');
	near(rev.reversePositionSecAt(anchor(), 9), 30, 'before the start the playhead holds');
});

test('reverse playhead never goes below 0 and reaches it at start + pos / tempo', () => {
	const a = anchor({ startPositionSec: 3, tempoRatio: 1.5 });
	near(rev.reverseReachesStartAt(a), 12, 'reaches start');
	assert.equal(rev.reversePositionSecAt(a, 100), 0);
});

test('resume position is the SLIP hidden playhead when SLIP ran, else the reverse playhead', () => {
	assert.equal(
		rev.reverseResumePositionSec({ reversePositionSec: 20, slipHiddenPositionSec: 40 }),
		40
	);
	assert.equal(
		rev.reverseResumePositionSec({ reversePositionSec: 20, slipHiddenPositionSec: null }),
		20
	);
});

test('createReverseAnchor refuses tempo 0, NaN and a position past the duration', () => {
	assert.throws(() => anchor({ tempoRatio: 0 }), /tempoRatio/);
	assert.throws(() => anchor({ startPositionSec: Number.NaN }), /finite/);
	assert.throws(() => anchor({ startPositionSec: 181 }), /outside/);
});

test('reversed buffer offset for a track position', () => {
	assert.equal(rev.reverseSourceOffsetSec(180, 30), 150);
	assert.throws(() => rev.reverseSourceOffsetSec(180, 200), RangeError);
});

test('reverseAudioBuffer reverses every channel', () => {
	const channels = [Float32Array.from([1, 2, 3]), Float32Array.from([4, 5, 6])];
	const source = {
		numberOfChannels: 2,
		length: 3,
		sampleRate: 48000,
		getChannelData: (c) => channels[c]
	};
	const written = [new Float32Array(3), new Float32Array(3)];
	const ctx = { createBuffer: () => ({ getChannelData: (c) => written[c] }) };
	rev.reverseAudioBuffer(ctx, source);
	assert.deepEqual([...written[0]], [3, 2, 1]);
	assert.deepEqual([...written[1]], [6, 5, 4]);
});

//----- IPC guard

test('the IPC guard parses reverse {deck, enabled} and refuses a malformed one', () => {
	assert.deepEqual(guards._parseCommand({ type: 'reverse', deck: 1, enabled: true }), {
		type: 'reverse',
		deck: 1,
		enabled: true
	});
	assert.throws(() => guards._parseCommand({ type: 'reverse', deck: 1 }));
	assert.throws(() => guards._parseCommand({ type: 'reverse', deck: 1, enabled: true, rate: 2 }));
	assert.throws(() => guards._parseCommand({ type: 'reverse', deck: 1, enabled: 'yes' }));
});

//----- controller over recording ports

function rig({ playing = true, positionSec = 30, tempoRatio = 1, slipEnabled = false } = {}) {
	const calls = [];
	let now = 10;
	const st = {
		playing,
		audible: playing,
		position_ms: positionSec * 1000,
		reverse_enabled: false,
		slip_enabled: slipEnabled,
		slip_active: false,
		slip_position_ms: null,
		stems: { playback: 'original' },
		loop: null
	};
	let slipAnchor = null;
	const sources = [];
	const ctx = {
		get currentTime() {
			return now;
		},
		createBuffer: (_c, length) => ({ getChannelData: () => new Float32Array(length) }),
		createBufferSource() {
			const source = {
				buffer: null,
				playbackRate: { value: 1, setValueAtTime: (v, t) => calls.push(['rate', v, t]) },
				connect: () => {},
				disconnect: () => {},
				start: (t, offset) => calls.push(['start', t, offset]),
				stop: (t) => calls.push(['stop', t]),
				onended: null
			};
			sources.push(source);
			return source;
		}
	};
	const audioBuffer = {
		numberOfChannels: 1,
		length: 4,
		sampleRate: 48000,
		getChannelData: () => new Float32Array(4)
	};
	const controller = rev.createDeckReverseController({
		deckState: () => st,
		context: () => ctx,
		media: () => ({ audioBuffer, durationSec: 180, tempoRatio, output: {} }),
		scheduleTime: () => now,
		projectPositionAt: () => positionSec,
		scheduleForward: async (_deck, at, pos, active) => {
			calls.push(['forward', at, pos, active]);
			controller.assertScheduleAllowed(1); // the engine's _scheduleDeck runs this first
			st.playing = active;
			return pos;
		},
		parkAt: (_deck, ms) => {
			calls.push(['park', ms]);
			st.position_ms = ms;
		},
		notePosition: () => {},
		ensureFrames: () => {},
		slip: {
			activate: (_deck, a) => {
				slipAnchor = a;
				st.slip_active = true;
			},
			hiddenPositionAt: (_deck, t) =>
				slipAnchor.startPositionSec + (t - slipAnchor.startContextTime) * slipAnchor.tempoRatio,
			recordTempo: () => {},
			clear: () => {
				slipAnchor = null;
				st.slip_active = false;
				st.slip_position_ms = null;
			}
		}
	});
	return { controller, st, calls, sources, advance: (sec) => (now += sec), now: () => now };
}

test('REV on a playing deck parks the forward processor, plays the reversed voice and keeps PLAY lit', async () => {
	const r = rig();
	await r.controller.set(1, true);
	assert.deepEqual(r.calls, [
		['start', 10, 150],
		['forward', 10, 30, false]
	]);
	assert.equal(r.st.reverse_enabled, true);
	assert.equal(r.st.playing, true);
	r.advance(1);
	assert.equal(r.controller.tick(1, r.now()), true);
	near(r.st.position_ms, 29000, 'one second back at tempo 1');
});

test('a forward schedule from anywhere else while REV plays is refused by name', async () => {
	const r = rig();
	await r.controller.set(1, true);
	assert.throws(() => r.controller.assertScheduleAllowed(1), /REVERSE_UNSUPPORTED/);
});

test('REV reaching the track start stops the deck at 0 and stays lit', async () => {
	const r = rig({ positionSec: 2 });
	await r.controller.set(1, true);
	r.advance(2.5);
	r.controller.tick(1, r.now());
	assert.equal(r.st.playing, false);
	assert.equal(r.st.position_ms, 0);
	assert.equal(r.st.reverse_enabled, true);
	assert.equal(r.controller.isReversing(1), false);
	assert.deepEqual(r.calls.at(-1), ['park', 0]);
});

test('REV off without SLIP resumes forward from the reverse playhead', async () => {
	const r = rig();
	await r.controller.set(1, true);
	r.advance(2);
	await r.controller.set(1, false);
	assert.deepEqual(r.calls.at(-1), ['forward', 12, 28, true]);
	assert.equal(r.st.reverse_enabled, false);
	assert.equal(r.st.playing, true);
});

test('REV off with SLIP on resumes at the position forward play would have reached', async () => {
	const r = rig({ slipEnabled: true });
	await r.controller.set(1, true);
	assert.equal(r.st.slip_active, true);
	r.advance(2);
	r.controller.tick(1, r.now());
	near(r.st.slip_position_ms, 32000, 'hidden playhead advances during REV');
	await r.controller.set(1, false);
	assert.deepEqual(r.calls.at(-1), ['forward', 12, 32, true]);
	assert.equal(r.st.slip_active, false);
});

test('REV on a paused deck arms it; PLAY then starts the reverse voice and PAUSE parks at the reverse playhead', async () => {
	const r = rig({ playing: false });
	await r.controller.set(1, true);
	assert.deepEqual(r.calls, []);
	assert.equal(r.controller.play(1), true);
	assert.equal(r.st.playing, true);
	r.advance(1.5);
	assert.equal(r.controller.pause(1), true);
	assert.equal(r.st.playing, false);
	assert.deepEqual(r.calls.at(-1), ['park', 28500]);
});

test('a tempo move while reversing re-anchors the voice at the new rate', async () => {
	const r = rig();
	await r.controller.set(1, true);
	r.advance(1);
	assert.equal(r.controller.retime(1, 2), true);
	assert.deepEqual(r.calls.at(-1), ['rate', 2, 11]);
	r.advance(1);
	r.controller.tick(1, r.now());
	near(r.st.position_ms, 27000, '1 s at 1 then 1 s at 2');
});

test('REV refuses stem playback and an engaged loop with REVERSE_UNSUPPORTED', async () => {
	const stems = rig();
	stems.st.stems.playback = 'stems';
	await assert.rejects(stems.controller.set(1, true), /REVERSE_UNSUPPORTED: REV on stem playback/);
	const loop = rig();
	loop.st.loop = { engaged: true, in_ms: 0, out_ms: 1000 };
	await assert.rejects(
		loop.controller.set(1, true),
		/REVERSE_UNSUPPORTED: REV inside an engaged loop/
	);
	assert.equal(loop.st.reverse_enabled, false);
});

test('setReverse refuses a non-boolean', async () => {
	await assert.rejects(rig().controller.set(1, 'on'), TypeError);
});
