// requirement: VARIANT-16988
// [if] the variant ids, values or defaults (Equal power, 1 ms) drift [then] broken
// [if] the 50 percent knob wet or dry level of a law misses its formula by more than 0.5 dB [then] broken
// [if] a level law change moves the level before the next knob move, or skips the 128-frame ramp [then] broken
// [if] a seam edge change alters the repeat already playing [then] broken
// [if] the seam click ratio is not Hard > 1 ms > 3 ms for 1/16 and 1/32 rolls, or 3 ms is above 1.5 [then] broken
// [if] any variant clips, leaves NaN or subnormal samples, or is not bit-exact dry at knob 0 and off [then] broken
// [if] any variant leaves a slip release residual above -60 dBFS RMS [then] broken
// [if] render allocates per quantum in variant mode, a seam switch included [then] broken
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const SR = 48000;
const Q = 128;
const PEAK = 0.5;
const FLT_MIN = 1.1754943508222875e-38;
const CLICK_MAX = 1.5;
const LAWS = ['equal-power', 'equal-gain', 'dry-held'];
const EDGES = ['hard', 'edge-1ms', 'edge-3ms'];
const LAW_ID = 'variant_roll_level_law';
const EDGE_ID = 'variant_roll_seam_edge';

let mod;
let variantPrefs;
let variantSetting;
let variants;
const live = [];

function mulberry32(seed) {
	let s = seed >>> 0;
	return () => {
		s = (s + 0x6d2b79f5) >>> 0;
		let t = Math.imul(s ^ (s >>> 15), s | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}

function bytesEqual(a, b) {
	return (
		a.length === b.length &&
		Buffer.from(a.buffer, a.byteOffset, a.byteLength).equals(
			Buffer.from(b.buffer, b.byteOffset, b.byteLength)
		)
	);
}

function renderBlocks(kernel, inL, inR, events = []) {
	const total = inL.length;
	const outL = new Float32Array(total);
	const outR = new Float32Array(total);
	const scratchL = new Float32Array(Q);
	const scratchR = new Float32Array(Q);
	let ev = 0;
	for (let base = 0; base < total; base += Q) {
		while (ev < events.length && events[ev].atFrame <= base + Q - 1) {
			events[ev].fn(kernel);
			ev += 1;
		}
		const end = Math.min(base + Q, total);
		const n = end - base;
		kernel.render(
			inL.subarray(base, end),
			inR.subarray(base, end),
			scratchL.subarray(0, n),
			scratchR.subarray(0, n)
		);
		outL.set(scratchL.subarray(0, n), base);
		outR.set(scratchR.subarray(0, n), base);
	}
	return [outL, outR];
}

/** A variant-mode kernel with its own pick state; disposed after the suite so listeners never leak. */
function makeKernel({ bpm = 128, depth = 1, division = 1 / 4, law, edge } = {}) {
	const state = { variants: {} };
	if (law !== undefined) state.variants[LAW_ID] = law;
	if (edge !== undefined) state.variants[EDGE_ID] = edge;
	const { readVariant, setVariant } = variantPrefs.makeVariantPrefAccessors(state, () => {});
	const kernel = mod.createRollFxKernel({
		sampleRate: SR,
		deck: 'A',
		beatSeconds: () => 60 / bpm,
		depth,
		division,
		readVariant
	});
	live.push(kernel);
	return { kernel, setVariant };
}

function dispose(kernel) {
	kernel.dispose();
	const i = live.indexOf(kernel);
	if (i >= 0) live.splice(i, 1);
}

function sineFixture(frames, freq = 440, amp = PEAK) {
	const l = new Float32Array(frames);
	const r = new Float32Array(frames);
	for (let i = 0; i < frames; i += 1) {
		const s = amp * Math.sin((2 * Math.PI * freq * i) / SR);
		l[i] = s;
		r[i] = s * 0.97;
	}
	return [l, r];
}

function noiseFixture(frames, seed = 42) {
	const rnd = mulberry32(seed);
	const l = new Float32Array(frames);
	const r = new Float32Array(frames);
	for (let i = 0; i < frames; i += 1) {
		l[i] = (rnd() * 2 - 1) * PEAK;
		r[i] = (rnd() * 2 - 1) * PEAK;
	}
	return [l, r];
}

function musicFixture(frames, bpm = 128) {
	const beatF = (60 / bpm) * SR;
	const l = new Float32Array(frames);
	const r = new Float32Array(frames);
	const rnd = mulberry32(7);
	for (let i = 0; i < frames; i += 1) {
		const beat = Math.floor(i / beatF);
		const pos = i - beat * beatF;
		let v = 0;
		if (pos < beatF * 0.1) {
			const t = pos / (beatF * 0.1);
			v = PEAK * 0.8 * Math.sin(2 * Math.PI * (120 + t * 70) * (pos / SR));
		}
		v += PEAK * 0.15 * Math.sin((2 * Math.PI * 55 * i) / SR);
		l[i] = v;
		r[i] = v + (rnd() - 0.5) * 0.02;
	}
	return [l, r];
}

/** Click fixture: a 2 kHz Hann-windowed 2 ms burst at -6 dBFS on every beat over a 110 Hz bed at -12 dBFS. */
function clickFixture(frames, bpm) {
	const beatF = (60 / bpm) * SR;
	const burst = Math.round(0.002 * SR);
	const l = new Float32Array(frames);
	for (let i = 0; i < frames; i += 1) {
		const pos = i - Math.floor(i / beatF) * beatF;
		let v = 0.25 * Math.sin((2 * Math.PI * 110 * i) / SR);
		if (pos < burst) {
			const w = 0.5 - 0.5 * Math.cos((2 * Math.PI * pos) / burst);
			v += 0.5 * w * Math.sin((2 * Math.PI * 2000 * pos) / SR);
		}
		l[i] = v;
	}
	return [l, l.slice()];
}

function maxSlope(y, a, b) {
	let mx = 0;
	for (let i = Math.max(1, a); i < b && i < y.length; i += 1) {
		mx = Math.max(mx, Math.abs(y[i] - y[i - 1]));
	}
	return mx;
}

/** Same form as roll-fx-kernel.test.mjs: slope at the edge over the larger of the pre-edge and dry slopes. */
function edgeClickRatio(out, ref, at, X) {
	const a = Math.max(0, at - X);
	const b = Math.min(out.length, at + 2 * X);
	const mid = maxSlope(out, a, b);
	const pre = maxSlope(out, Math.max(0, at - 4 * X), Math.max(0, at - X));
	const dry = maxSlope(ref, Math.max(0, at - X), b);
	return mid / Math.max(pre, dry, 1e-12);
}

function rms(y, a, b) {
	let s = 0;
	for (let i = a; i < b; i += 1) s += y[i] * y[i];
	return Math.sqrt(s / (b - a));
}

const dB = (x) => 20 * Math.log10(x);

before(async () => {
	const entry = await loadTypeScriptModule('tests/unit/roll-variants-entry.mjs');
	mod = entry.kernel;
	variantPrefs = entry.variantPrefs;
	variantSetting = entry.variantSetting;
	variants = entry.variants;
});

after(() => {
	for (const k of [...live]) dispose(k);
});

describe('roll variants (issue #10087)', () => {
	test('1 defs, defaults and refusals', () => {
		const law = variantSetting.variantSetting(LAW_ID);
		const edge = variantSetting.variantSetting(EDGE_ID);
		assert.deepEqual(
			law.variants.map((v) => [v.value, v.label]),
			[
				['equal-power', 'Equal power'],
				['equal-gain', 'Linear'],
				['dry-held', 'Dry held']
			]
		);
		assert.equal(law.defaultValue, 'equal-power');
		assert.equal(law.defaultValue, mod.ROLL_FX_DEFAULT_LEVEL_LAW);
		assert.deepEqual(
			edge.variants.map((v) => [v.value, v.label]),
			[
				['hard', 'Hard'],
				['edge-1ms', '1 ms'],
				['edge-3ms', '3 ms']
			]
		);
		assert.equal(edge.defaultValue, 'edge-1ms');
		assert.equal(variants.ROLL_LEVEL_LAW_VARIANT, mod.ROLL_LEVEL_LAW_VARIANT);
		assert.deepEqual([...mod.ROLL_FX_LEVEL_LAWS].sort(), [...LAWS].sort());
		assert.equal(mod.rollSeamFrames('hard', SR), 0);
		assert.equal(mod.rollSeamFrames('edge-1ms', SR), 48);
		assert.equal(mod.rollSeamFrames('edge-3ms', SR), 144);
		assert.throws(() => mod.parseRollSeamEdge('edge-2ms'), /edge-2ms.*hard, edge-1ms, edge-3ms/);
		assert.throws(
			() =>
				mod.createRollFxKernel({
					sampleRate: SR,
					deck: 'A',
					beatSeconds: () => 0.5,
					levelLaw: 'equal-gain',
					readVariant: () => 'equal-power'
				}),
			/levelLaw or readVariant, not both/
		);
	});

	test('2 defaults: legacy gains unchanged, dry-exact, engage and release vetoes', () => {
		for (const d of [0, 0.25, 0.5, 0.75, 1]) {
			const a = d * (Math.PI / 2);
			const ep = d <= 0 ? [1, 0] : d >= 1 ? [0, 1] : [Math.cos(a), Math.sin(a)];
			const eg = d <= 0 ? [1, 0] : d >= 1 ? [0, 1] : [1 - d, d];
			assert.deepEqual(mod.rollLevelGains('equal-power', d), ep);
			assert.deepEqual(mod.rollLevelGains('equal-gain', d), eg);
		}
		const [mL, mR] = musicFixture(SR * 4);
		const k0 = makeKernel({ depth: 0 }).kernel;
		const [o0] = renderBlocks(k0, mL, mR, [{ atFrame: 0, fn: (k) => k.setEngaged(true) }]);
		assert.ok(bytesEqual(o0, mL), 'knob 0 is bit-exact dry');
		dispose(k0);
		const kOff = makeKernel({ depth: 1 }).kernel;
		const [oOff] = renderBlocks(kOff, mL, mR);
		assert.ok(bytesEqual(oOff, mL), 'off is bit-exact dry');
		dispose(kOff);

		// Same engage and release check as roll-fx-kernel.test.mjs test 9, on its sine fixture.
		const X = mod.ROLL_FX_XFADE_FRAMES;
		const [sL, sR] = sineFixture(SR * 8);
		for (const division of [1 / 8, 1 / 4, 1]) {
			for (const depth of [0.5, 1]) {
				const { kernel } = makeKernel({ depth, division });
				kernel.setEngaged(true);
				const L = kernel.repeatFrames;
				const offAt = Math.ceil(L) * 2 + X;
				const need = offAt + X + Q * 2;
				const pL = sL.slice(0, need);
				const pR = sR.slice(0, need);
				const [out] = renderBlocks(kernel, pL, pR, [
					{ atFrame: offAt, fn: (k) => k.setEngaged(false) }
				]);
				assert.ok(edgeClickRatio(out, pL, Math.ceil(L), X) <= CLICK_MAX, 'engage');
				assert.ok(edgeClickRatio(out, pL, Math.ceil(3 * L), X) <= CLICK_MAX, 'seam');
				assert.ok(edgeClickRatio(out, pL, offAt, X) <= CLICK_MAX, 'release');
				assert.equal(kernel.bufferFrames, 0);
				dispose(kernel);
			}
		}
	});

	test('3 wet-to-dry level at 50 percent knob per law matches the formula within 0.5 dB', () => {
		const L = 0.25 * (60 / 128) * SR; // 1/4 beat at 128 BPM
		const total = Math.ceil(L) * 4 + Q * 4;
		const [sL, sR] = sineFixture(total);
		const silent = new Float32Array(total);
		const measureFrom = Math.ceil(L) * 2;
		const measureTo = measureFrom + Math.ceil(L);
		for (const law of LAWS) {
			const [gd, gw] = mod.rollLevelGains(law, 0.5);
			// Wet: capture the sine, then feed silence; what remains is gw * repeat.
			const wetIn = sL.slice();
			wetIn.fill(0, Math.ceil(L));
			const wetInR = sR.slice();
			wetInR.fill(0, Math.ceil(L));
			const kw = makeKernel({ depth: 0.5, law }).kernel;
			kw.setEngaged(true);
			const [ow] = renderBlocks(kw, wetIn, wetInR);
			const wetDb = dB(rms(ow, measureFrom, measureTo) / rms(sL, 0, Math.ceil(L)));
			dispose(kw);
			// Dry: capture silence, then feed the sine; what remains is gd * input.
			const dryIn = sL.slice();
			dryIn.fill(0, 0, Math.ceil(L));
			const kd = makeKernel({ depth: 0.5, law }).kernel;
			kd.setEngaged(true);
			const [od] = renderBlocks(kd, dryIn, silent);
			const dryDb = dB(rms(od, measureFrom, measureTo) / rms(dryIn, measureFrom, measureTo));
			dispose(kd);
			console.log(
				`level law ${law}: wet ${wetDb.toFixed(2)} dB, dry ${dryDb.toFixed(2)} dB at 50%`
			);
			assert.ok(Math.abs(wetDb - dB(gw)) <= 0.5, `${law} wet ${wetDb} vs ${dB(gw)}`);
			assert.ok(Math.abs(dryDb - dB(gd)) <= 0.5, `${law} dry ${dryDb} vs ${dB(gd)}`);
		}
		assert.ok(Math.abs(dB(mod.rollLevelGains('equal-power', 0.5)[1]) + 3.01) < 0.01);
		assert.ok(Math.abs(dB(mod.rollLevelGains('equal-gain', 0.5)[1]) + 6.02) < 0.01);
		assert.deepEqual(mod.rollLevelGains('dry-held', 0.5), [1, 1]);
	});

	test('4 a level law change waits for the next knob move, then ramps over 128 frames', () => {
		// Capture silence, then feed DC: the output is gd * DC, so out / in reads the dry gain.
		const L = 0.25 * (60 / 128) * SR;
		const switchAt = Math.ceil(L / Q) * Q + Q * 4; // events land on quantum starts
		const knobAt = switchAt + Q * 4;
		const total = knobAt + Q * 4;
		const inL = new Float32Array(total);
		inL.fill(0.5, Math.ceil(L) + Q);
		const { kernel, setVariant } = makeKernel({ depth: 0.5 });
		kernel.setEngaged(true);
		const [out] = renderBlocks(kernel, inL, inL.slice(), [
			{ atFrame: switchAt, fn: () => setVariant(LAW_ID, 'equal-gain') },
			{ atFrame: knobAt, fn: (k) => k.setDepth(0.5) }
		]);
		const ep = Math.cos(Math.PI / 4);
		for (let i = switchAt - Q; i < knobAt; i += 1) {
			assert.ok(Math.abs(out[i] / inL[i] - ep) < 1e-6, `law moved before the knob at ${i}`);
		}
		const step = (ep - 0.5) / Q;
		for (let i = knobAt; i < knobAt + Q; i += 1) {
			const g = out[i] / inL[i];
			const prev = out[i - 1] / inL[i - 1];
			assert.ok(prev - g <= step * 1.001 && g <= prev + 1e-7, `ramp step at ${i}`);
		}
		assert.ok(Math.abs(out[knobAt + Q - 1] / inL[knobAt + Q - 1] - 0.5) < 1e-6);
		assert.ok(Math.abs(out[knobAt + Q] / inL[knobAt + Q] - 0.5) < 1e-6);
		assert.ok(Math.abs(out[knobAt] / inL[knobAt] - ep) > 1e-4, 'ramp, not a step');
		dispose(kernel);
	});

	test('5 a seam edge change applies from the next repeat, never mid-repeat', () => {
		const L = 0.25 * (60 / 128) * SR; // 5625 frames, integer
		const switchAt = Math.ceil(L) + Q * 16; // mid first repeat
		const wrap = Math.ceil(L) * 2; // next repeat starts here
		const total = wrap + Math.ceil(L) * 2;
		const [mL, mR] = musicFixture(total);
		const run = (edge, events = []) => {
			const { kernel, setVariant } = makeKernel({ depth: 1, edge });
			kernel.setEngaged(true);
			const ev = events.map((e) => ({ atFrame: e.atFrame, fn: () => setVariant(EDGE_ID, e.to) }));
			const [o] = renderBlocks(kernel, mL, mR, ev);
			dispose(kernel);
			return o;
		};
		const ref = run('edge-1ms');
		const hard = run('hard');
		const sw = run('edge-1ms', [{ atFrame: switchAt, to: 'hard' }]);
		assert.ok(bytesEqual(sw.subarray(0, wrap), ref.subarray(0, wrap)), 'repeat in play unchanged');
		assert.ok(
			bytesEqual(sw.subarray(wrap), hard.subarray(wrap)),
			'next repeat takes the hard seam'
		);
		assert.ok(!bytesEqual(ref.subarray(wrap, wrap + 48), hard.subarray(wrap, wrap + 48)));
	});

	test('6 seam click ratio: Hard > 1 ms > 3 ms for 1/16 and 1/32 rolls, 3 ms at most 1.5', () => {
		// 1/32 at 124 BPM is a 1/16 division at 248 BPM (726 frames); the kernel has no 1/32.
		const bpm = 124;
		const beatF = (60 / bpm) * SR;
		const engageAt = Math.round((beatF * 4.5) / Q) * Q; // mid-beat: the slice is bed only
		const total = engageAt + Math.ceil(beatF * 2);
		const [cL, cR] = clickFixture(total, bpm);
		const dryMax = maxSlope(cL, engageAt, total);
		const seamWin = mod.rollSeamFrames('edge-3ms', SR);
		for (const [name, rollBpm] of [
			['1/16', bpm],
			['1/32', bpm * 2]
		]) {
			const ratios = {};
			for (const edge of EDGES) {
				const { kernel } = makeKernel({ bpm: rollBpm, division: 1 / 16, depth: 1, edge });
				const [out] = renderBlocks(kernel, cL, cR, [
					{ atFrame: engageAt, fn: (k) => k.setEngaged(true) }
				]);
				const L = kernel.repeatFrames;
				// Playing starts one frame after the capture fills; seam k starts where phase wraps.
				const first = engageAt + Math.ceil(L) - 1;
				const phase0 = Math.ceil(L) - L;
				let worst = 0;
				for (let k = 1; ; k += 1) {
					const at = first + 1 + Math.ceil(k * L - phase0);
					if (at + seamWin + 24 >= total) break;
					worst = Math.max(worst, maxSlope(out, at - 24, at + seamWin + 24) / dryMax);
				}
				ratios[edge] = worst;
				dispose(kernel);
			}
			console.log(
				`seam click ratio ${name}: hard ${ratios.hard.toFixed(3)}, 1 ms ${ratios['edge-1ms'].toFixed(3)}, 3 ms ${ratios['edge-3ms'].toFixed(3)}`
			);
			assert.ok(ratios.hard > ratios['edge-1ms'], `${name} hard > 1 ms`);
			assert.ok(ratios['edge-1ms'] > ratios['edge-3ms'], `${name} 1 ms > 3 ms`);
			assert.ok(ratios['edge-3ms'] <= CLICK_MAX, `${name} 3 ms at most 1.5`);
		}
	});

	test('7 vetoes hold under every variant', () => {
		const X = mod.ROLL_FX_XFADE_FRAMES;
		for (const division of [1 / 16, 1 / 4]) {
			const span = Math.ceil(division * (60 / 128) * SR) * 3 + Q * 12;
			const fixtures = [sineFixture(span), noiseFixture(span, 3), musicFixture(span)];
			for (const law of LAWS) {
				for (const edge of EDGES) {
					for (const [fL, fR] of fixtures) {
						for (const depth of [0, 0.5, 1]) {
							const { kernel } = makeKernel({ depth, division, law, edge });
							const offAt = span - Q * 6;
							const [oL, oR] = renderBlocks(kernel, fL, fR, [
								{ atFrame: 0, fn: (k) => k.setEngaged(true) },
								{ atFrame: Q, fn: (k) => k.setDepth(depth) },
								{ atFrame: offAt, fn: (k) => k.setEngaged(false) }
							]);
							for (let i = 0; i < oL.length; i += 1) {
								for (const v of [oL[i], oR[i]]) {
									assert.ok(Number.isFinite(v) && Math.abs(v) <= 1, `${law}/${edge} clip at ${i}`);
									const av = Math.abs(v);
									assert.ok(!(av > 0 && av < FLT_MIN), 'subnormal');
								}
							}
							if (depth === 0) assert.ok(bytesEqual(oL, fL), `${law}/${edge} knob 0 dry`);
							const dryAt = offAt + X + Q;
							assert.ok(bytesEqual(oL.subarray(dryAt), fL.subarray(dryAt)), 'dry after OFF');
							assert.equal(kernel.bufferFrames, 0);
							dispose(kernel);
						}
					}
				}
			}
		}
	});

	test('8 slip null test: release residual at or below -60 dBFS RMS under every variant', () => {
		const bpm = 128;
		const bar = 4 * (60 / bpm) * SR;
		const engageAt = Math.round(bar / Q) * Q; // bar 2 beat 1
		const releaseAt = Math.round((bar * 3) / Q) * Q; // two bars later
		const total = Math.ceil(bar * 4);
		const [mL, mR] = musicFixture(total, bpm);
		const X = mod.ROLL_FX_XFADE_FRAMES;
		for (const law of LAWS) {
			for (const edge of EDGES) {
				const { kernel } = makeKernel({ bpm, depth: 1, division: 1 / 4, law, edge });
				const [out] = renderBlocks(kernel, mL, mR, [
					{ atFrame: engageAt, fn: (k) => k.setEngaged(true) },
					{ atFrame: releaseAt, fn: (k) => k.setEngaged(false) }
				]);
				const from = releaseAt + X + Q;
				const resid = new Float32Array(total - from);
				for (let i = from; i < total; i += 1) resid[i - from] = out[i] - mL[i];
				const r = rms(resid, 0, resid.length);
				assert.ok(r === 0 || dB(r) <= -60, `${law}/${edge} residual ${r}`);
				dispose(kernel);
			}
		}
	});

	test('9 no per-quantum allocation in variant mode, across a seam edge switch', () => {
		const { kernel, setVariant } = makeKernel({ depth: 0.5, division: 1 / 16 });
		const inL = new Float32Array(Q).fill(0.25);
		const inR = new Float32Array(Q).fill(0.25);
		const outL = new Float32Array(Q);
		const outR = new Float32Array(Q);
		kernel.setEngaged(true);
		const base = kernel.allocations;
		for (let q = 0; q < 1000; q += 1) {
			if (q === 300) setVariant(EDGE_ID, 'edge-3ms');
			if (q === 600) setVariant(EDGE_ID, 'hard');
			kernel.render(inL, inR, outL, outR);
		}
		assert.equal(kernel.allocations, base);
		dispose(kernel);
	});
});
