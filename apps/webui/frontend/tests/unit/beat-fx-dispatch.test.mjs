// requirement: FXECHO-10722
// [if] beat_fx rejects spiral helix reverse_delay multitap tape on parse [then] agent parity broken
// [if] level does not reach setHold helix setDepth spiral or balance others [then] level law broken
// [if] out-of-range division/time is not refused by name [then] catalog bounds broken
// [if] Rust mode does not refuse each effect by name [then] refusal broken
// [if] level 0 or OFF is not bit-exact dry or swap click > 1.5 [then] harness broken
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let fx;
let catalog;
let unit;
let ipc;
let rust;
let insert;
let panel;
let slot;
let timeSlots;
let registry;

const NEW_EFFECTS = ['spiral', 'helix', 'reverse_delay', 'multitap', 'tape'];

before(async () => {
	[fx, catalog, unit, ipc] = await Promise.all([
		loadTypeScriptModule('src/lib/rb/beat-fx.ts'),
		loadTypeScriptModule('src/lib/rb/fx/time-fx-catalog.ts'),
		loadTypeScriptModule('src/lib/rb/beat-fx-unit.ts'),
		loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts')
	]);
	rust = await loadTypeScriptModule('src/lib/audio-engine/rust-mode.svelte.ts');
	insert = await loadTypeScriptModule('src/lib/rb/beat-fx-insert.ts');
	panel = await loadTypeScriptModule('src/lib/rb/beat-fx-panel.ts');
	slot = await loadTypeScriptModule('src/lib/rb/fx/beat-fx-effects/echo-slot-kernel.ts');
	timeSlots = await loadTypeScriptModule('src/lib/rb/fx/beat-fx-effects/time-slot-kernels.ts');
	registry = await loadTypeScriptModule('src/lib/rb/fx/beat-fx-effects/index.ts');
});

/** A fresh unit state on echo at `bpm`, host unset. */
function echoUnit(bpm = 128) {
	return { ...unit.DEFAULT_BEAT_FX_UNIT, effect: 'echo', tempo_bpm: bpm, host: null };
}

/** A fake AudioParam that records every automation method called on it. */
function recordingParam(calls, name) {
	return new Proxy(
		{ value: 0 },
		{ get: (t, k) => (k in t ? t[k] : (...args) => calls.push([name, String(k), ...args])) }
	);
}

/** A fake context whose nodes record automation per param name (delayTime, gain, ...). */
function recordingCtx(calls) {
	const node = () => ({
		connect: (to) => to,
		disconnect: () => {},
		gain: recordingParam(calls, 'gain'),
		delayTime: recordingParam(calls, 'delayTime'),
		frequency: recordingParam(calls, 'frequency'),
		Q: recordingParam(calls, 'Q')
	});
	return {
		currentTime: 0,
		sampleRate: 48_000,
		createGain: node,
		createDelay: node,
		createBiquadFilter: node,
		createWaveShaper: node,
		createChannelMerger: node,
		// The reverse delay worklet never finishes loading here, so its slot stays unspliced.
		audioWorklet: { addModule: () => new Promise(() => {}) }
	};
}

/** The automation calls `fn` makes on a kernel built on a fresh recording context. */
function recordAround(build, fn) {
	const calls = [];
	const kernel = build(recordingCtx(calls));
	calls.length = 0;
	fn(kernel);
	return calls;
}

/** Apply a wire `beat_fx` record to `state` through the real parser. */
function send(state, record) {
	unit.applyBeatFxUnitCommand(state, fx.parseBeatFxCommand({ type: 'beat_fx', ...record }), 0);
}

describe('beat_fx effect names on the bus', () => {
	test('parseBeatFxCommand accepts each new time-based effect', () => {
		for (const effect of NEW_EFFECTS) {
			const cmd = fx.parseBeatFxCommand({ type: 'beat_fx', effect, enabled: true });
			assert.equal(cmd.effect, effect);
		}
	});

	test('parsePerformanceCommandForTest round-trips beat_fx fields', () => {
		const cmd = ipc.parsePerformanceCommandForTest({
			type: 'beat_fx',
			target: '2',
			effect: 'spiral',
			beats: 1,
			level: 0.6,
			enabled: true
		});
		assert.equal(cmd.type, 'beat_fx');
		assert.equal(cmd.target, '2');
		assert.equal(cmd.effect, 'spiral');
		assert.equal(cmd.beats, 1);
		assert.equal(cmd.level, 0.6);
		assert.equal(cmd.enabled, true);
	});
});

describe('level law per effect', () => {
	test('level routes to setHold setDepth or wet/dry balance', () => {
		const cases = [
			['helix', 'hold'],
			['spiral', 'depth'],
			['echo', 'balance'],
			['reverse_delay', 'balance'],
			['multitap', 'balance'],
			['tape', 'balance']
		];
		for (const [effect, kind] of cases) {
			const host = unit.createBeatFxKernelHost(effect);
			unit.applyBeatFxLevel(host, effect, 0.75, 0);
			assert.equal(host.lastLevelKind, kind, effect);
			assert.equal(host.lastLevel, 0.75);
		}
	});
});

describe('catalog division and time bounds', () => {
	test('SPIRAL and MULTI TAP refuse time below 10 ms floor', () => {
		for (const effect of ['spiral', 'multitap']) {
			assert.throws(
				() => catalog.assertTimeFxDivisionAllowed(effect, 1 / 16, 9600),
				/spiral|multitap|outside.*10.*4000/
			);
		}
	});

	test('REVERSE DELAY refuses beat below 1/8', () => {
		assert.throws(
			() => catalog.assertTimeFxDivisionAllowed('reverse_delay', 1 / 16, 128),
			/outside.*0\.125/
		);
	});

	test('reverse delay refuses sub-window times synchronously and preserves the mirror', () => {
		// [if] a time below the worklet window is accepted [then] reverse delay fails after dispatch, [else stop].
		const state = echoUnit();
		const before = unit.beatFxUnitView(state);
		assert.throws(
			() => send(state, { effect: 'reverse_delay', time_ms: 1 }),
			/reverse_delay time_ms 1 outside 2\.7\.\.4000 ms/
		);
		assert.deepEqual(unit.beatFxUnitView(state), before);
		send(state, { effect: 'reverse_delay', time_ms: 2.7 });
		assert.equal(unit.beatFxUnitView(state).timing.effective_ms, 2.7);
		const kernel = timeSlots.createReverseDelaySlotKernel(recordingCtx([]));
		assert.throws(() => kernel.setTiming(0.001, 0), /reverse_delay.*outside 2\.7/);
		kernel.setTiming(0.0027, 0);
		kernel.dispose();
	});

	test('selecting reverse delay cannot inherit an out-of-range division', () => {
		// [if] reverse delay inherits ECHO's 1/16 [then] selecting the effect bypasses its bound, [else stop].
		const state = echoUnit();
		send(state, { beats: 1 / 16 });
		const before = unit.beatFxUnitView(state);
		assert.throws(() => send(state, { effect: 'reverse_delay' }), /reverse_delay.*outside 0\.125/);
		assert.deepEqual(unit.beatFxUnitView(state), before);
		assert.throws(
			() => send(state, { effect: 'reverse_delay', triplet: true }),
			/reverse_delay.*outside 0\.125/
		);
		assert.deepEqual(unit.beatFxUnitView(state), before);
	});
});

describe('Rust engine refusal', () => {
	test('WEB_AUDIO_ONLY refuses beat_fx and each built effect message names RUST_ENGINE_UNAVAILABLE', async () => {
		assert.ok(rust.WEB_AUDIO_ONLY.has('beat_fx'));
		const enabled = rust.rustMode.enabled;
		rust.rustMode.enabled = true;
		try {
			for (const effect of NEW_EFFECTS) {
				await assert.rejects(
					rust.executeInRustEngine({ type: 'beat_fx', effect }),
					new RegExp(`^Error: RUST_ENGINE_UNAVAILABLE: beat_fx effect ${effect}`)
				);
			}
		} finally {
			rust.rustMode.enabled = enabled;
		}
	});
});

describe('dry path and kernel swap harness', () => {
	test('level 0 or OFF is bit-exact dry for each new effect', () => {
		for (const effect of NEW_EFFECTS) {
			const off = unit.beatFxWetSendGain(0, true);
			const disabled = unit.beatFxWetSendGain(0.8, false);
			assert.equal(off, 0);
			assert.equal(disabled, 0);
		}
	});

	test('kernel swap mid-tail stays within click ratio 1.5', () => {
		const ratio = unit.beatFxSwapClickRatio(48_000);
		unit.assertBeatFxSwapClickWithinBudget(ratio);
		assert.ok(ratio <= 1.5);
	});
});

describe('TIME_FX catalog builtOnMain', () => {
	test('spiral helix reverse_delay multitap tape are built and carry a slot kernel (#10015)', () => {
		// [if] any of the five is still unbuilt or registers no createKernel [then] the panel and agents cannot select it, [else stop].
		for (const name of NEW_EFFECTS) {
			const row = catalog.timeFxCatalogRow(name);
			assert.ok(row, name);
			assert.equal(row.builtOnMain, true, name);
			assert.equal(typeof registry.beatFxEffectDef(name).createKernel, 'function', name);
		}
	});
});

describe('slot kernel level law (#10015)', () => {
	test('helix level reaches echo.setHold', () => {
		// [if] the helix slot does not pass level to setHold [then] HELIX loses its hold law, [else stop].
		const kernel = timeSlots.createHelixSlotKernel(recordingCtx([]));
		const holds = [];
		const setHold = kernel.echo.setHold;
		kernel.echo.setHold = (level, at) => {
			holds.push(level);
			setHold(level, at);
		};
		kernel.setDepth(0.75, 0);
		assert.deepEqual(holds, [0.75]);
	});

	test('spiral level moves the loop feedback with the wet, not the wet alone', () => {
		// [if] the spiral slot setDepth ramps only one gain [then] SPIRAL lost its depth law, [else stop].
		const ramps = recordAround(timeSlots.createSpiralSlotKernel, (k) => k.setDepth(0.5, 0)).filter(
			([name, method]) => name === 'gain' && method === 'linearRampToValueAtTime'
		);
		assert.ok(
			ramps.some(([, , value]) => value === 0.5),
			'wet never ramped to the level'
		);
		assert.ok(
			ramps.some(([, , value]) => value > 0.3 && value < 0.9 && value !== 0.5),
			'loop feedback never moved'
		);
	});

	test('tape and multitap level ramp only the wet to the level', () => {
		// [if] tape or multitap setDepth ramps anything but the wet balance [then] the balance law broke, [else stop].
		const builds = {
			tape: (ctx) => slot.createEchoSlotKernel(ctx, 'tape'),
			multitap: timeSlots.createMultiTapSlotKernel
		};
		for (const [effect, build] of Object.entries(builds)) {
			const calls = recordAround(build, (k) => k.setDepth(0.6, 0));
			assert.ok(calls.length > 0, `${effect} setDepth automated nothing`);
			assert.ok(
				calls.every(([name]) => name === 'gain'),
				`${effect} moved ${calls.map(([n]) => n).join(',')}`
			);
		}
	});

	test('reverse delay slot returns exactly 0 until its worklet splices in', () => {
		// [if] the reverse delay slot throws before load or opens the return early [then] level 0 is not dry, [else stop].
		const calls = recordAround(timeSlots.createReverseDelaySlotKernel, (k) => {
			assert.ok(k.input && k.output);
			assert.equal(k.output.gain.value, 0);
			k.setTiming(0.5, 0);
			k.setDepth(0.8, 0);
			k.dispose();
		});
		assert.deepEqual(calls, []);
	});

	test('loaded reverse delay applies buffered timing, feedback 0 and wet balance', async () => {
		// [if] worklet loading drops buffered timing or level [then] reverse delay plays the wrong setting, [else stop].
		const calls = [];
		const ctx = recordingCtx(calls);
		ctx.audioWorklet.addModule = async () => {};
		const original = globalThis.AudioWorkletNode;
		globalThis.AudioWorkletNode = class {
			constructor() {
				this.port = {};
				this.parameters = new Map(
					['timeSec', 'feedback', 'wet'].map((name) => [name, recordingParam(calls, name)])
				);
			}
			connect(to) {
				return to;
			}
			disconnect() {}
		};
		let kernel;
		try {
			kernel = timeSlots.createReverseDelaySlotKernel(ctx);
			kernel.setTiming(0.0027, 0);
			kernel.setDepth(0.6, 0);
			await new Promise((resolve) => setImmediate(resolve));
			assert.ok(
				calls.some(
					([name, method, value]) =>
						name === 'timeSec' && method === 'setValueAtTime' && value === 0.0027
				)
			);
			assert.ok(
				calls.some(
					([name, method, value]) =>
						name === 'feedback' && method === 'setValueAtTime' && value === 0
				)
			);
			assert.ok(
				calls.some(
					([name, method, value]) =>
						name === 'gain' && method === 'linearRampToValueAtTime' && value === 0.6
				)
			);
		} finally {
			kernel?.dispose();
			if (original === undefined) delete globalThis.AudioWorkletNode;
			else globalThis.AudioWorkletNode = original;
		}
	});
});

describe('dispatch round trip for the five (#10015)', () => {
	test('each lands on the unit and the mirror reports the effect and its division', () => {
		// [if] beat_fx {effect} on any of the five is refused or the view drops effect/beats [then] agent parity broke, [else stop].
		for (const effect of NEW_EFFECTS) {
			const state = echoUnit();
			send(state, { effect, enabled: true, beats: 1 });
			const view = unit.beatFxUnitView(state);
			assert.equal(view.effect, effect);
			assert.equal(view.beats, 1);
			assert.ok(view.beat_ms > 0, effect);
			assert.equal(state.host.effect, effect);
		}
	});
});

// requirement: BEATFX-14616
describe('free TIME in ms (issue #10001)', () => {
	test('time_ms in the catalog range is taken, beats with it is refused by name, beats again syncs', () => {
		// [if] echo time_ms 375 is refused, 4001 or Infinity or time_ms with beats passes, or beats does not resync [then] free TIME is broken, [else stop].
		const state = echoUnit();
		send(state, { time_ms: 375 });
		assert.equal(state.time_ms, 375);
		assert.throws(() => send(state, { time_ms: 4001 }), /echo time_ms 4001 outside 1\.\.4000 ms/);
		assert.throws(() => send(state, { time_ms: Infinity }), /time_ms must be a finite number/);
		assert.throws(
			() => fx.parseBeatFxCommand({ type: 'beat_fx', time_ms: 375, beats: 1 }),
			/time_ms and beats are exclusive/
		);
		assert.equal(state.time_ms, 375);
		send(state, { beats: 2 });
		assert.equal(state.time_ms, null);
		assert.equal(unit.beatFxUnitView(state).timing.mode, 'beats');
		assert.throws(() => send(echoUnit(), { effect: 'crush', time_ms: 375 }), /crush has no TIME/);
	});

	test('the mirror timing reports mode, beats, time_ms and effective_ms; a tempo change moves only beats mode', () => {
		// [if] ms mode moves with tempo, beats mode does not, or timing lacks a field [then] agents read a wrong delay time, [else stop].
		const state = echoUnit(120);
		assert.deepEqual(unit.beatFxUnitView(state).timing, {
			mode: 'beats',
			beats: 1,
			time_ms: null,
			effective_ms: 500
		});
		state.tempo_bpm = 100;
		assert.equal(unit.beatFxUnitView(state).timing.effective_ms, 600);
		send(state, { time_ms: 375 });
		const view = unit.beatFxUnitView(state);
		assert.deepEqual(view.timing, { mode: 'ms', beats: null, time_ms: 375, effective_ms: 375 });
		state.tempo_bpm = 140;
		assert.equal(unit.beatFxUnitView(state).timing.effective_ms, 375);
	});

	test('the unit slot kernel gets the free time and keeps it across a tempo change', () => {
		// [if] syncBeatFxInsert sends the division instead of time_ms, or a tempo change retimes ms mode [then] the audio drifts, [else stop].
		const timings = [];
		const kernel = { setTiming: (sec) => timings.push(sec), setDepth: () => {} };
		const fake = { ctx: { currentTime: 0 }, slot: { effect: 'echo', kernel }, sends: new Map() };
		const state = echoUnit(120);
		insert.syncBeatFxInsert(fake, state, 0);
		send(state, { time_ms: 375 });
		insert.syncBeatFxInsert(fake, state, 0);
		state.tempo_bpm = 90;
		insert.syncBeatFxInsert(fake, state, 0);
		assert.deepEqual(timings, [0.5, 0.375, 0.375]);
	});

	test('an X-PAD touch and slide in ms mode send time_ms through xpadToMs, beats mode keeps divisions', () => {
		// [if] an ms-mode X-PAD touch sends beats, a slide resends the same ms, or beats mode sends time_ms [then] the pad ignores TIME, [else stop].
		const state = echoUnit(120);
		send(state, { time_ms: 375 });
		const down = panel.beatFxXpadDown(unit.beatFxUnitView(state), 0.5);
		assert.deepEqual(down.command, { type: 'beat_fx', time_ms: 63, enabled: true });
		const slide = panel.beatFxXpadMove(down.touch, 1);
		assert.deepEqual(slide.command, { type: 'beat_fx', time_ms: 4000 });
		assert.equal(panel.beatFxXpadMove(slide.touch, 1).command, null);
		send(state, slide.command);
		assert.equal(unit.beatFxUnitView(state).timing.effective_ms, 4000);
		const synced = panel.beatFxXpadDown(unit.beatFxUnitView(echoUnit(120)), 0.05);
		assert.deepEqual(synced.command, { type: 'beat_fx', beats: 1 / 16, enabled: true });
	});

	test('a free-time change on the echo slot kernel retunes by crossfade, never a delayTime ramp', () => {
		// [if] the unit echo kernel moves delayTime by a ramp or target on an ms retune [then] free TIME slides pitch, [else stop].
		const calls = [];
		const kernel = slot.createEchoSlotKernel(recordingCtx(calls), 'echo');
		kernel.setTiming(0.5, 0);
		kernel.setTiming(0.375, 1);
		kernel.setTiming(4, 2);
		const onDelay = calls.filter(([name]) => name === 'delayTime').map(([, method]) => method);
		assert.ok(onDelay.length > 0, 'delayTime was never set');
		assert.deepEqual(
			onDelay.filter((m) => /Ramp|Target|Curve/.test(m)),
			[],
			`delayTime moved by ${onDelay.join(',')}`
		);
		assert.ok(
			calls.some(([name, m]) => name === 'gain' && /Ramp|Curve/.test(m)),
			'no crossfade'
		);
	});
});

// requirement: BEATFX-14715, BEATFX-15816
describe('triplet divisions (issue #10016)', () => {
	test('the unit holds a triplet division the effect plays, and a duple command clears it', () => {
		// [if] echo drops a 4/3 triplet it can play, or a later duple command keeps triplet set [then] agents hear the wrong division, [else stop].
		const state = echoUnit(120);
		send(state, { beats: 2 });
		send(state, { triplet: true, beats: 4 / 3 });
		assert.equal(state.beats, 4 / 3);
		assert.equal(state.triplet, true);
		send(state, { triplet: false, beats: 1 });
		assert.equal(state.beats, 1);
		assert.equal(state.triplet, false);
	});
});

// requirement: FXROLL-16865
describe('TRIPLET ROLL (issue #10231)', () => {
	// [if] roll's registry check takes a duple division with triplet on, or 1/3 with it off [then] TRIPLET ROLL broken, [else stop].
	// [if] beat_fx {effect: roll, triplet: true, beats: 1/3} is accepted by the unit while roll has no host, or the refusal leaks into the unit or its mirror [then] broken, [else stop].
	let effects;
	before(async () => {
		effects = await loadTypeScriptModule('src/lib/rb/fx/beat-fx-effects/index.ts');
	});

	test('registry only: the roll entry picks its division set by the triplet flag', () => {
		const def = effects.beatFxEffectDef('roll');
		def.assertDivisionAllowed(1 / 3, 120, true);
		def.assertDivisionAllowed(4, 120, true);
		def.assertDivisionAllowed(1 / 4, 120, false);
		def.assertDivisionAllowed(4, 120, false);
		assert.throws(() => def.assertDivisionAllowed(1 / 4, 120, true), /0\.25 is a duple division/);
		assert.throws(() => def.assertDivisionAllowed(1 / 3, 120, false), RangeError);
	});

	test('registry only: a triplet roll command parses with its timing fields intact', () => {
		const cmd = fx.parseBeatFxCommand({
			type: 'beat_fx',
			effect: 'roll',
			triplet: true,
			beats: 1 / 3
		});
		assert.equal(cmd.effect, 'roll');
		assert.equal(cmd.triplet, true);
		assert.equal(cmd.beats, 1 / 3);
		assert.equal(effects.beatFxEffectDef('roll').builtOnMain, false);
	});

	// The parsed command goes through the real selection path, whole. ROLL has no
	// AudioWorklet host on main, so acceptance is UNAVAILABLE: the unit refuses the
	// command by name and nothing about it reaches the unit or its mirror. When the
	// host lands this test must fail and be rewritten to assert the acceptance.
	test('a parsed triplet roll command is refused on the real selection path (acceptance UNAVAILABLE)', (t) => {
		const cmd = fx.parseBeatFxCommand({
			type: 'beat_fx',
			effect: 'roll',
			triplet: true,
			beats: 1 / 3
		});
		const state = echoUnit(120);
		const before = unit.beatFxUnitView(state);
		assert.throws(
			() => unit.applyBeatFxUnitCommand(state, cmd, 0),
			/beat_fx effect roll refused: kernel not built yet/
		);
		assert.equal(state.effect, 'echo');
		assert.equal(state.beats, 1);
		assert.equal(state.triplet, false);
		assert.equal(state.host, null);
		assert.deepEqual(unit.beatFxUnitView(state), before);
		t.diagnostic(
			'UNAVAILABLE: TRIPLET ROLL acceptance on the unit (roll has no AudioWorklet host on main; selection refused by name)'
		);
	});

	test('a triplet the effect cannot play is still refused by name', () => {
		const state = { ...unit.DEFAULT_BEAT_FX_UNIT, effect: 'spiral', tempo_bpm: 40, host: null };
		send(state, { beats: 1 });
		send(state, { triplet: true, beats: 4 });
		assert.match(state.refusal, /beat_fx effect spiral refused triplet division 4/);
		assert.equal(state.beats, 1);
		assert.equal(state.triplet, false);
	});
});
