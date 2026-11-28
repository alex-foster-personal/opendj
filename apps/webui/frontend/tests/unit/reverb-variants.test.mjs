// requirement: VARIANT-16985
// [if] the three SPACE reverb rows sit at their defaults [then] the SPACE voicing is today's (RT60 2.6 s, return 0.8, convolver), [else stop]
// [if] a 10 ms pink burst runs through each RT60 variant on either engine [then] its 500 Hz octave T30 is within 10% of 1.2, 2.6 or 4.0 s, and FDN T30 is within 15% of convolver T30, [else stop]
// [if] each full-wet variant is picked [then] the SPACE wet re dry at full send moves -3, 0 or +3 dB within 1 dB, and every RT60 variant keeps the reference level within 1 dB, [else stop]
// [if] the RT60 changes while SPACE is engaged [then] a new voice fades in over the 10 ms ramp and the old one fades out and rings out until its tail is gone, never a buffer swap, [else stop]
// [if] the full wet changes while SPACE is engaged [then] the SPACE return ramps over the 10 ms ramp and no node is built, [else stop]
// [if] the engine changes while SPACE is attached [then] engine_switch_pending holds until the send has been closed for min(RT60 + 60 dB of ramp, 1.5 x RT60), then the voice swaps, [else stop]
// [if] the FDN kernel cannot load [then] the pick is refused naming mdt-reverb-fdn and #9817, the row returns to convolver and SPACE stays on the convolver, [else stop]
import assert from 'node:assert/strict';
import { after, before, beforeEach, describe, test } from 'node:test';

import { deckOneNodes, fakeContext, FakeParam } from './color-fx-variant-fakes.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let pure;
let graph;
let reverbVariants;
let live;
let channel;
let prefs;
let impulse;
let fdn;
let spaceFdn;
let Processor;

const RT60 = 'variant_reverb_rt60_mid';
const WET = 'variant_reverb_full_wet';
const ENGINE = 'variant_reverb_engine';
const SR = 48000;
const BLOCK = 128;
const LADDER = [
	['short', 1.2],
	['reference', 2.6],
	['long', 4.0]
];

before(async () => {
	({ pure, graph, reverbVariants, live, channel, prefs, impulse, fdn, spaceFdn } =
		await loadTypeScriptModule('tests/unit/fixtures/reverb-variants-entry.ts', {
			viteApiBase: 'http://127.0.0.1:9'
		}));
	globalThis.AudioWorkletProcessor = class {};
	globalThis.registerProcessor = (name, cls) =>
		name === fdn.REVERB_FDN_PROCESSOR_NAME && (Processor = cls);
	await import('../../src/lib/rb/reverb-fdn-processor.js');
	assert.ok(Processor, 'FDN processor registered');
});

after(() => {
	prefs.setVariant(RT60, 'reference');
	prefs.setVariant(WET, 'reference');
	prefs.setVariant(ENGINE, 'convolver');
	live._resetColorFxForTests();
});

//--------------------------------------------------------------------- signals and measures

function xorshift(seed) {
	let s = seed >>> 0 || 1;
	return () => {
		s ^= s << 13;
		s ^= s >>> 17;
		s ^= s << 5;
		return ((s >>> 0) / 4294967296) * 2 - 1;
	};
}

/** Paul Kellet's pink filter (refined), applied to `x`. */
function pink(x) {
	let [b0, b1, b2, b3, b4, b5, b6] = [0, 0, 0, 0, 0, 0, 0];
	const y = new Float64Array(x.length);
	for (let i = 0; i < x.length; i++) {
		const w = x[i];
		b0 = 0.99886 * b0 + w * 0.0555179;
		b1 = 0.99332 * b1 + w * 0.0750759;
		b2 = 0.969 * b2 + w * 0.153852;
		b3 = 0.8665 * b3 + w * 0.3104856;
		b4 = 0.55 * b4 + w * 0.5329522;
		b5 = -0.7616 * b5 - w * 0.016898;
		y[i] = b0 + b1 + b2 + b3 + b4 + b5 + b6 + w * 0.5362;
		b6 = w * 0.115926;
	}
	return y;
}

/** A seeded 10 ms pink-noise burst at SR. */
function pinkBurst() {
	const next = xorshift(0x5eed);
	return pink(Float64Array.from({ length: Math.round(0.01 * SR) }, next));
}

function convolve(x, h) {
	const y = new Float64Array(x.length + h.length - 1);
	for (let i = 0; i < x.length; i++) {
		const xi = x[i];
		for (let j = 0; j < h.length; j++) y[i + j] += xi * h[j];
	}
	return y;
}

/** The 500 Hz octave (354..707 Hz): two cascaded RBJ constant-peak band-pass sections at Q sqrt(2). */
function octave500(x) {
	const w = (2 * Math.PI * 500) / SR;
	const alpha = Math.sin(w) / (2 * Math.SQRT2);
	const a0 = 1 + alpha;
	const [b0, b2, a1, a2] = [alpha / a0, -alpha / a0, (-2 * Math.cos(w)) / a0, (1 - alpha) / a0];
	let y = x;
	for (let pass = 0; pass < 2; pass++) {
		const input = y;
		y = new Float64Array(input.length);
		let [x1, x2, y1, y2] = [0, 0, 0, 0];
		for (let i = 0; i < input.length; i++) {
			y[i] = b0 * input[i] + b2 * x2 - a1 * y1 - a2 * y2;
			[x2, x1, y2, y1] = [x1, input[i], y1, y[i]];
		}
	}
	return y;
}

/** T30 by Schroeder backward integration, a least-squares line over -5..-35 dB, extrapolated to 60 dB. */
function t30(h) {
	const energy = new Float64Array(h.length + 1);
	for (let i = h.length - 1; i >= 0; i--) energy[i] = energy[i + 1] + h[i] * h[i];
	let [n, sx, sy, sxx, sxy] = [0, 0, 0, 0, 0];
	for (let i = 0; i < h.length; i += 16) {
		const db = 10 * Math.log10(energy[i] / energy[0]);
		if (db > -5 || db < -35) continue;
		const t = i / SR;
		n++;
		sx += t;
		sy += db;
		sxx += t * t;
		sxy += t * db;
	}
	return -60 / ((n * sxy - sx * sy) / (n * sxx - sx * sx));
}

const energyOf = (x) => x.reduce((s, v) => s + v * v, 0);
const db = (power) => 10 * Math.log10(power);

/** Left output of the FDN processor at SPACE's params for RT60 `seconds`, fed `source` on both channels. */
function renderFdn(seconds, source, frames) {
	globalThis.sampleRate = SR;
	const proc = new Processor({ processorOptions: fdn.reverbFdnProcessorOptions(SR) });
	const params = {};
	for (const [name, value] of Object.entries(spaceFdn.spaceFdnParams(seconds)))
		params[name] = Float32Array.of(value);
	const out = new Float64Array(frames);
	const input = new Float32Array(BLOCK);
	const outL = new Float32Array(BLOCK);
	const outR = new Float32Array(BLOCK);
	for (let start = 0; start < frames; start += BLOCK) {
		for (let i = 0; i < BLOCK; i++) input[i] = source[start + i] ?? 0;
		proc.process([[input, input]], [[outL, outR]], params);
		out.set(outL.subarray(0, Math.min(BLOCK, frames - start)), start);
	}
	return out;
}

/** The SPACE impulse a graph attaches at RT60 `seconds` (left channel, level included), at SR. */
function attachedImpulse(seconds) {
	const ctx = fakeContext();
	ctx.sampleRate = SR;
	const g = graph.buildColorFxGraph(ctx, ctx.createGain(), [ctx.createGain()]);
	graph.attachSpace(ctx, g, { spaceSeconds: seconds });
	return g.space.buffer.data[0];
}

//--------------------------------------------------------------------- live fakes

/** A stand-in AudioWorkletNode for the fake context: records its params, connects like FakeNode. */
class FakeWorkletNode {
	constructor(ctx, name, options) {
		this.kind = 'worklet';
		this.name = name;
		this.options = options;
		Object.defineProperty(this, 'context', { value: ctx, enumerable: false });
		this.outputs = new Set();
		this.parameters = new Map(
			['rt60', 'size', 'predelay', 'damping', 'wet', 'freeze'].map((p) => [p, new FakeParam(0)])
		);
		ctx.created.push(this);
	}
	connect(node) {
		this.outputs.add(node);
		return node;
	}
	disconnect(node) {
		if (node === undefined) this.outputs.clear();
		else this.outputs.delete(node);
	}
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

//--------------------------------------------------------------------- tests

describe('SPACE reverb variant defs', () => {
	test("three dev-only rows whose defaults are today's SPACE", () => {
		const rows = [
			[reverbVariants.REVERB_RT60_MID_VARIANT, RT60, ['short', 'reference', 'long'], 'reference'],
			[reverbVariants.REVERB_FULL_WET_VARIANT, WET, ['lower', 'reference', 'higher'], 'reference'],
			[reverbVariants.REVERB_ENGINE_VARIANT, ENGINE, ['convolver', 'fdn'], 'convolver']
		];
		for (const [def, id, values, defaultValue] of rows) {
			assert.equal(def.id, id);
			assert.equal(def.devOnly, true, id);
			assert.deepEqual(
				def.variants.map((v) => v.value),
				values,
				id
			);
			assert.equal(def.defaultValue, defaultValue, id);
		}
		assert.deepEqual(Object.keys(reverbVariants.REVERB_RT60_MID_SEC), [
			'short',
			'reference',
			'long'
		]);
		assert.deepEqual(Object.keys(reverbVariants.REVERB_FULL_WET_OFFSET_DB), [
			'lower',
			'reference',
			'higher'
		]);
		assert.equal(reverbVariants.REVERB_RT60_MID_SEC.reference, graph.SPACE_RT60_SEC);
		const v = graph.colorFxVoicing(prefs.readVariant);
		assert.equal(v.spaceSeconds, graph.SPACE_RT60_SEC);
		assert.equal(v.spaceFullWetDb, 0);
		assert.equal(v.spaceEngine, 'convolver');
		assert.equal(graph.spaceReturnGain(v), graph.SPACE_WET_GAIN, 'return gain exactly 0.8');
	});

	test("at 2.6 s the attached impulse is today's, bit for bit", () => {
		const today = impulse.spaceImpulse(SR, graph.SPACE_RT60_SEC, impulse.SPACE_IMPULSE_SEED)[0];
		assert.deepEqual(attachedImpulse(graph.SPACE_RT60_SEC), today);
	});
});

describe('SPACE measured decay and level', () => {
	const burst = pinkBurst();
	const convolverT30 = {};

	test('convolver T30 of a 10 ms pink burst is within 10% of each RT60 variant', () => {
		for (const [value, seconds] of LADDER) {
			const measured = t30(octave500(convolve(burst, attachedImpulse(seconds))));
			convolverT30[value] = measured;
			assert.ok(
				Math.abs(measured / seconds - 1) <= 0.1,
				`${value}: T30 ${measured.toFixed(3)} s vs ${seconds} s`
			);
		}
	});

	test('FDN T30 is within 10% of each RT60 variant and within 15% of the convolver', () => {
		for (const [value, seconds] of LADDER) {
			const measured = t30(
				octave500(renderFdn(seconds, burst, Math.ceil((1.5 * seconds + 0.1) * SR)))
			);
			assert.ok(
				Math.abs(measured / seconds - 1) <= 0.1,
				`${value}: FDN T30 ${measured.toFixed(3)} s vs ${seconds} s`
			);
			assert.ok(
				Math.abs(measured / convolverT30[value] - 1) <= 0.15,
				`${value}: FDN ${measured.toFixed(3)} s vs convolver ${convolverT30[value].toFixed(3)} s`
			);
		}
	});

	test('each full-wet variant moves the wet re dry at full send by its step, and every RT60 keeps the level', () => {
		const full = pure.colorFxTargets('space', 0, false);
		const send = (full.darkSend * full.spaceIn) ** 2;
		const wetReDry = (wet, seconds) => {
			const v = graph.colorFxVoicing((id) =>
				id === WET ? wet : id === ENGINE ? 'convolver' : 'reference'
			);
			return db(graph.spaceReturnGain(v) ** 2 * send * energyOf(attachedImpulse(seconds)));
		};
		const reference = wetReDry('reference', 2.6);
		// Today's SPACE at full send, white-noise power: impulse energy 0.179 (-7.5 dB), return 0.8 (-1.9 dB).
		assert.ok(Math.abs(reference - -9.4) <= 1, `reference wet re dry ${reference.toFixed(2)} dB`);
		for (const [wet, step] of [
			['lower', -3],
			['reference', 0],
			['higher', 3]
		]) {
			const delta = wetReDry(wet, 2.6) - reference;
			assert.ok(Math.abs(delta - step) <= 1, `${wet}: ${delta.toFixed(2)} dB vs ${step}`);
		}
		for (const [value, seconds] of LADDER) {
			const delta = wetReDry('reference', seconds) - reference;
			assert.ok(Math.abs(delta) <= 1, `${value}: ${delta.toFixed(2)} dB off the reference level`);
		}
	});

	test('the FDN level match puts its pink wet energy on the convolver at 2.6 s within 1 dB, the ladder within 1.5', () => {
		for (const [value, seconds] of LADDER) {
			const unit = new Float64Array(Math.ceil(2 * seconds * SR));
			unit[0] = 1;
			const fdnPower =
				energyOf(pink(renderFdn(seconds, unit, unit.length))) * spaceFdn.SPACE_FDN_LEVEL_MATCH ** 2;
			const convolverPower = energyOf(pink(attachedImpulse(seconds)));
			const delta = db(fdnPower) - db(convolverPower);
			assert.ok(
				Math.abs(delta) <= (seconds === 2.6 ? 1 : 1.5),
				`${value}: FDN ${delta.toFixed(2)} dB re convolver`
			);
		}
	});
});

describe('live SPACE variant changes', () => {
	let ctx;
	let nodes;

	beforeEach(() => {
		prefs.setVariant(RT60, 'reference');
		prefs.setVariant(WET, 'reference');
		prefs.setVariant(ENGINE, 'convolver');
		live._resetColorFxForTests();
		ctx = fakeContext();
		nodes = deckOneNodes(channel, ctx);
		live.applyColorFxSettings({ type: 'color_fx', deck: 1, effect: 'space' });
		live.applyColorKnob(1, nodes, 1);
	});

	test('an RT60 change while engaged swaps voices on the 10 ms ramp and lets the old tail ring out', () => {
		const g = live._colorFxGraphForTests(1);
		const old = g.space;
		const oldBuffer = old.buffer;
		prefs.setVariant(RT60, 'long');
		assert.ok(g.space !== old && g.space.kind === 'convolver', 'a new convolver');
		assert.equal(g.space.buffer.length, Math.round(4.0 * ctx.sampleRate));
		assert.ok(old.buffer === oldBuffer, 'the old buffer is never reassigned');
		assert.ok(old.outputs.has(g.spaceReturn), 'the old voice still rings into the return');
		assert.equal(g.spaceRetired.length, 1);
		const [retired] = g.spaceRetired;
		assert.deepEqual(retired.gate.gain.last(), [
			'target',
			0,
			ctx.currentTime,
			graph.COLOR_FX_RAMP_SEC
		]);
		assert.deepEqual(g.spaceVoice.gate.gain.last(), [
			'target',
			1,
			ctx.currentTime,
			graph.COLOR_FX_RAMP_SEC
		]);
		assert.equal(g.spaceVoice.gate.gain.value, 0, 'the new voice starts closed');
		assert.ok(g.spaceIn.outputs.has(retired.gate) && g.spaceIn.outputs.has(g.spaceVoice.gate));
		assert.ok(
			Math.abs(
				retired.releaseAt - (ctx.currentTime + 2.6 + graph.COLOR_FX_RAMP_SEC * Math.log(10 ** 4.5))
			) < 1e-9
		);

		// Send closed later, back on the short tail: the old 4.0 s voice outlasts the new idle detach.
		ctx.currentTime = 11;
		live.applyColorKnob(1, nodes, pure.COLOR_FX_CENTER);
		ctx.currentTime = 12;
		prefs.setVariant(RT60, 'short');
		assert.equal(g.spaceRetired.length, 2);
		ctx.currentTime = 14;
		live._spaceHousekeepingForTests(1);
		assert.equal(g.spaceRetired.length, 1, 'the 2.6 s tail is released once it is gone');
		ctx.currentTime = 15.5;
		assert.equal(live._detachIdleSpaceForTests(1), false, 'the 4.0 s tail still rings');
		assert.ok(g.space !== null);
		ctx.currentTime = 16.3;
		assert.equal(live._detachIdleSpaceForTests(1), true, 'released once every tail is gone');
		assert.ok(g.space === null && g.spaceRetired.length === 0);
		assert.ok(!g.nodes.includes(old), 'disposed nodes leave the graph');
	});

	test('a full-wet change ramps the SPACE return on the 10 ms ramp and builds nothing', () => {
		const g = live._colorFxGraphForTests(1);
		const built = ctx.created.length;
		const echoBefore = g.echoReturn.gain.landing();
		prefs.setVariant(WET, 'higher');
		const last = g.spaceReturn.gain.last();
		assert.equal(last[0], 'target');
		assert.ok(Math.abs(last[1] - 0.8 * 10 ** (3 / 20)) < 1e-9, `return ${last[1]}`);
		assert.deepEqual(last.slice(2), [ctx.currentTime, graph.COLOR_FX_RAMP_SEC]);
		assert.equal(ctx.created.length, built, 'no node built');
		assert.equal(g.echoReturn.gain.landing(), echoBefore, 'ECHO return unchanged');
	});

	test('an engine switch waits for the tail, then the next turn attaches the FDN', async () => {
		ctx.audioWorklet = { addModule: async () => {} };
		const saved = globalThis.AudioWorkletNode;
		globalThis.AudioWorkletNode = FakeWorkletNode;
		try {
			const g = live._colorFxGraphForTests(1);
			const convolver = g.space;
			prefs.setVariant(ENGINE, 'fdn');
			assert.equal(live.colorFxView()[1].engine_switch_pending, true);
			await settle();
			assert.ok(g.space === convolver, 'the convolver stays while the send is open');
			assert.equal(live.colorFxView()[1].engine_switch_pending, true);

			live.applyColorKnob(1, nodes, pure.COLOR_FX_CENTER);
			const closedAt = ctx.currentTime;
			const wait = Math.min(2.6 + graph.COLOR_FX_RAMP_SEC * Math.log(1000), 1.5 * 2.6);
			assert.equal(graph.spaceEngineSwitchWaitSec(2.6), wait);
			ctx.currentTime = closedAt + wait - 0.01;
			live._spaceHousekeepingForTests(1);
			assert.ok(g.space === convolver, 'still ringing');
			assert.equal(live.colorFxView()[1].engine_switch_pending, true);
			ctx.currentTime = closedAt + wait + 0.01;
			live._spaceHousekeepingForTests(1);
			assert.ok(g.space === null, 'the convolver detached once its tail is under -60 dB');
			assert.equal(live.colorFxView()[1].engine_switch_pending, false);
			assert.equal(live.colorFxView()[1].space_engine, 'fdn');

			live.applyColorKnob(1, nodes, 1);
			assert.ok(
				g.space instanceof FakeWorkletNode && g.space.name === fdn.REVERB_FDN_PROCESSOR_NAME
			);
			assert.equal(g.space.parameters.get('rt60').value, 2.6);
			assert.equal(g.space.parameters.get('predelay').value, 0);
			assert.equal(g.spaceVoice.nodes[1].gain.value, spaceFdn.SPACE_FDN_LEVEL_MATCH);
			assert.ok(g.spaceVoice.nodes[1].outputs.has(g.spaceReturn));
			assert.equal(live.colorFxView()[1].engine_switch_pending, false);
		} finally {
			globalThis.AudioWorkletNode = saved;
		}
	});

	test('with no FDN kernel the pick is refused naming it and the row returns to the convolver', async () => {
		const g = live._colorFxGraphForTests(1);
		const convolver = g.space;
		const errors = [];
		const savedError = console.error;
		console.error = (msg) => errors.push(msg);
		try {
			prefs.setVariant(ENGINE, 'fdn');
			await settle();
		} finally {
			console.error = savedError;
		}
		const view = live.colorFxView()[1];
		assert.match(view.space_engine_refusal, /mdt-reverb-fdn/);
		assert.match(view.space_engine_refusal, /#9817/);
		assert.ok(
			errors.some((msg) => msg.includes(spaceFdn.REVERB_FDN_UNAVAILABLE)),
			'logged'
		);
		assert.equal(prefs.readVariant(ENGINE), 'convolver');
		assert.equal(view.engine_switch_pending, false);
		assert.ok(g.space === convolver, 'SPACE stays on the convolver');
	});
});
