// requirement: MIXUX-15847g
// requirement: MIXUX-15847e
// Issue #10111: the MIC channel, summed into the master bus ahead of the master volume and never
// into the cue bus or the practice blend, with echo cancellation, noise suppression and AGC off.
// [if] MIC switches on [then] the input joins the master input through the level gain only, and switching off ramps to 0 over 10 ms, then stops the tracks and disconnects
// [if] the input is refused or absent [then] mixer.mic.state names it and nothing plays
// [if] a second ON lands while an open is pending, or OFF or teardown lands during it [then] no second input opens and the late stream is stopped, never connected
// [if] the MIC EQ knobs move [then] each shelf's gain follows -12..+12 dB linearly, and the chain is input, LOW, HI, level, master
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mic, guards, rust, mixerState;
const near = (a, b) => Math.abs(a - b) < 1e-9;

before(async () => {
	({ mic, guards, rust, mixerState } = await loadTypeScriptModule(
		'tests/unit/fixtures/mic-channel-entry.ts',
		{
			viteApiBase: 'http://127.0.0.1:9'
		}
	));
});

function stubGraph() {
	const ctx = { currentTime: 4, sampleRate: 48000 };
	const param = (value = 1) => {
		const p = {
			value,
			events: [],
			cancelScheduledValues: () => undefined,
			setValueAtTime: (v, t) => void p.events.push(['set', v, t]),
			setTargetAtTime: (v, t, tau) => void p.events.push(['target', v, t, tau]),
			linearRampToValueAtTime: (v, t) => void p.events.push(['linear', v, t])
		};
		return p;
	};
	const node = (kind) => {
		const n = { kind, context: ctx, gain: param(), outputs: new Set(), disconnected: false };
		n.connect = (to) => (n.outputs.add(to), to);
		n.disconnect = () => {
			n.outputs.clear();
			n.disconnected = true;
		};
		return n;
	};
	ctx.createGain = () => node('gain');
	ctx.createBiquadFilter = () =>
		Object.assign(node('biquad'), { type: '', frequency: param(350), Q: param(1) });
	ctx.createMediaStreamSource = (stream) => Object.assign(node('source'), { stream });
	const master = node('master');
	const cueSum = node('cueSum');
	return { ctx, master, cueSum };
}

function fakeStream() {
	const tracks = [
		{
			stopped: false,
			stop() {
				this.stopped = true;
			}
		}
	];
	return { tracks, getTracks: () => tracks };
}

test('the level law: linear in gain below centre, linear in dB above, +12 dB at full', () => {
	assert.equal(mic.micLevelGain(0), 0);
	assert.equal(mic.micLevelGain(0.25), 0.5);
	assert.equal(mic.micLevelGain(0.5), 1);
	assert.ok(near(mic.micLevelGain(0.75), 10 ** (6 / 20)));
	assert.ok(near(mic.micLevelGain(1), 10 ** (12 / 20)));
	assert.throws(() => mic.micLevelGain(1.1), /0\.\.1/);
});

test('ON connects the input through the level gain into the master only; OFF ramps, then releases', async () => {
	const { ctx, master, cueSum } = stubGraph();
	const state = {
		enabled: false,
		level: 0.75,
		state: 'off',
		eq_high: 0.5,
		eq_low: 0.5,
		talkover: { enabled: false, mode: 'normal', level_db: -18, engaged: false }
	};
	const stream = fakeStream();
	const waits = [];
	const port = {
		context: () => ctx,
		masterInput: () => master,
		openInput: async () => stream,
		wait: async (ms) => void waits.push(ms)
	};
	await mic.applyMic(state, { enabled: true }, port);
	assert.equal(state.state, 'live');
	const live = mic.liveMicNodes();
	// Issue #10116: the MIC EQ shelves sit between the input and the level gain.
	assert.ok(
		live.source.outputs.has(live.low) &&
			live.low.outputs.has(live.high) &&
			live.high.outputs.has(live.gain)
	);
	assert.deepEqual(
		[...live.gain.outputs],
		[master],
		'the mic gain feeds the master input and nothing else'
	);
	assert.equal(cueSum.outputs.size, 0);
	assert.ok(near(live.gain.gain.value, 10 ** (6 / 20)));
	await mic.applyMic(state, { level: 0.5 }, port);
	assert.deepEqual(live.gain.gain.events.at(-1), ['target', 1, 4, mic.MIC_RELEASE_RAMP_SEC]);
	await mic.applyMic(state, { enabled: false }, port);
	assert.equal(state.state, 'off');
	assert.deepEqual(
		live.gain.gain.events.at(-1),
		['linear', 0, 4 + mic.MIC_RELEASE_RAMP_SEC],
		'0 over 10 ms'
	);
	assert.equal(waits.length, 1, 'the release waits for the ramp');
	assert.equal(stream.tracks[0].stopped, true, 'the input is released');
	assert.equal(live.gain.disconnected, true);
	assert.equal(mic.liveMicNodes(), null);
});

test('a refused or absent input is a named state and nothing is connected', async () => {
	const { ctx, master } = stubGraph();
	for (const [name, expected] of [
		['NotAllowedError', 'permission_denied'],
		['NotFoundError', 'no_input']
	]) {
		const state = {
			enabled: false,
			level: 0.5,
			state: 'off',
			eq_high: 0.5,
			eq_low: 0.5,
			talkover: { enabled: false, mode: 'normal', level_db: -18, engaged: false }
		};
		const error = Object.assign(new Error(name), { name });
		await mic.applyMic(
			state,
			{ enabled: true },
			{
				context: () => ctx,
				masterInput: () => master,
				openInput: async () => Promise.reject(error),
				wait: async () => undefined
			}
		);
		assert.equal(state.state, expected);
		assert.equal(state.enabled, false);
		assert.equal(mic.liveMicNodes(), null);
	}
	assert.equal(master.outputs.size, 0);
});

test('the wire takes enabled and or level, the default is off, and Rust mode refuses mic by name', () => {
	assert.deepEqual(guards._parseCommand({ type: 'mic', enabled: true }), {
		type: 'mic',
		enabled: true
	});
	assert.deepEqual(guards._parseCommand({ type: 'mic', level: 0.3 }), { type: 'mic', level: 0.3 });
	assert.throws(
		() => guards._parseCommand({ type: 'mic' }),
		/mic needs enabled, level, eq_high or eq_low/
	);
	assert.throws(() => guards._parseCommand({ type: 'mic', level: 2 }), /level/);
	assert.deepEqual(JSON.parse(JSON.stringify(mixerState.mic)), {
		enabled: false,
		level: 0.5,
		state: 'off',
		eq_high: 0.5,
		eq_low: 0.5,
		talkover: { enabled: false, mode: 'normal', level_db: -18, engaged: false }
	});
	assert.ok(rust.WEB_AUDIO_ONLY.has('mic'));
});

// Issue #10116: MIC EQ HI and LOW shelves.
test('the MIC EQ knob law is linear -12..+12 dB with 0.5 flat', () => {
	assert.equal(mic.micEqDbFromKnob(0), -12);
	assert.equal(mic.micEqDbFromKnob(0.25), -6);
	assert.equal(mic.micEqDbFromKnob(0.5), 0);
	assert.equal(mic.micEqDbFromKnob(1), 12);
	assert.throws(() => mic.micEqDbFromKnob(-0.1), /0\.\.1/);
});

test('the chain is input, LOW, HI, level, master, and a knob moves only its own shelf', async () => {
	const { ctx, master } = stubGraph();
	const state = {
		enabled: false,
		level: 0.5,
		state: 'off',
		eq_high: 0.75,
		eq_low: 0.5,
		talkover: { enabled: false, mode: 'normal', level_db: -18, engaged: false }
	};
	const port = {
		context: () => ctx,
		masterInput: () => master,
		openInput: async () => fakeStream(),
		wait: async () => undefined
	};
	await mic.applyMic(state, { enabled: true }, port);
	const live = mic.liveMicNodes();
	assert.equal(live.low.type, 'lowshelf');
	assert.equal(live.high.type, 'highshelf');
	assert.equal(live.low.frequency.value, 250);
	assert.equal(live.high.frequency.value, 5000);
	assert.deepEqual([...live.source.outputs], [live.low]);
	assert.deepEqual([...live.low.outputs], [live.high]);
	assert.deepEqual([...live.high.outputs], [live.gain]);
	assert.deepEqual([...live.gain.outputs], [master]);
	assert.equal(live.high.gain.value, 6, 'built at its knob');
	const lowEvents = live.low.gain.events.length;
	await mic.applyMic(state, { eq_high: 0 }, port);
	assert.deepEqual(
		live.high.gain.events.at(-1),
		['target', -12, 4, mic.MIC_RELEASE_RAMP_SEC],
		'smoothed'
	);
	assert.equal(live.low.gain.events.length, lowEvents, 'the LOW shelf did not move');
	assert.equal(state.eq_high, 0);
	await mic.applyMic(state, { enabled: false }, port);
});

// Issue #16037: overlapping opens are retired, never orphaned.
function deferredPort(ctx, master) {
	const opens = [];
	const port = {
		context: () => ctx,
		masterInput: () => master,
		openInput: () =>
			new Promise((resolve) => {
				const stream = fakeStream();
				opens.push({ stream, resolve: () => resolve(stream) });
			}),
		wait: async () => undefined
	};
	return { port, opens };
}

const offMic = () => ({
	enabled: false,
	level: 0.5,
	state: 'off',
	eq_high: 0.5,
	eq_low: 0.5,
	talkover: { enabled: false, mode: 'normal', level_db: -18, engaged: false }
});

test('ON, ON, OFF opens one input and leaves no running track and nothing on master', async () => {
	const { ctx, master } = stubGraph();
	const { port, opens } = deferredPort(ctx, master);
	const state = offMic();
	const first = mic.applyMic(state, { enabled: true }, port);
	const second = mic.applyMic(state, { enabled: true }, port);
	await second;
	assert.equal(opens.length, 1, 'the second ON while one is pending opens nothing');
	opens[0].resolve();
	await first;
	assert.equal(state.state, 'live');
	await mic.applyMic(state, { enabled: false }, port);
	assert.equal(state.state, 'off');
	assert.ok(opens.every((o) => o.stream.tracks.every((t) => t.stopped)));
	assert.equal(mic.liveMicNodes(), null);
});

test('OFF during a pending ON stops the stream when it arrives and never connects it', async () => {
	const { ctx, master } = stubGraph();
	const { port, opens } = deferredPort(ctx, master);
	const state = offMic();
	const on = mic.applyMic(state, { enabled: true }, port);
	await mic.applyMic(state, { enabled: false }, port);
	opens[0].resolve();
	await on;
	assert.equal(opens[0].stream.tracks[0].stopped, true);
	assert.equal(mic.liveMicNodes(), null);
	assert.equal(state.enabled, false);
	assert.equal(state.state, 'off');
	// Positive control: a later ON still goes live.
	const again = mic.applyMic(state, { enabled: true }, port);
	opens[1].resolve();
	await again;
	assert.equal(state.state, 'live');
	assert.equal(opens[1].stream.tracks[0].stopped, false);
	await mic.applyMic(state, { enabled: false }, port);
});

test('teardown during a pending ON stops the late stream', async () => {
	const { ctx, master } = stubGraph();
	const { port, opens } = deferredPort(ctx, master);
	const state = offMic();
	const on = mic.applyMic(state, { enabled: true }, port);
	mic.dropMicForTeardown();
	opens[0].resolve();
	await on;
	assert.equal(opens[0].stream.tracks[0].stopped, true);
	assert.equal(mic.liveMicNodes(), null);
	assert.equal(state.enabled, false);
});
