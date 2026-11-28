// requirement: VARIANT-16987
// [if] the three FILTER variants sit at their defaults [then] the glide domain, glide time and resonance ceiling equal today's constants, [else stop]
// [if] a glide variant changes [then] the next knob move schedules the new domain and time constant, read through onVariantChange and never per drive, [else stop]
// [if] a 60 ms full-travel HP flick toward the detent runs at 10 or 20 ms [then] Octave delivers at least 1 octave more span than Hertz at gesture end, [else stop]
// [if] the 150 ms flick spans drift from their pinned values, or a flick has not settled 10 time constants after it ends [then] broken, [else stop]
// [if] a resonance ceiling is picked [then] the PARAMETER knob's Q range tops out at that ceiling, never above, and a Q change ramps over 10 ms, [else stop]
// [if] Q 8 at full PARAMETER sweeps the HP full travel in 150 ms over the -3 dBFS fixture [then] no sample is NaN or over 0 dBFS, [else stop]
// [if] a 60 ms HP flick clicks over ratio 1.5 under any glide domain, time or ceiling at the live resonance, bar the pinned Octave 5 ms veto [then] broken, [else stop]
// [if] a 60 ms HP flick at full resonance clicks over ratio 1.5 under any ceiling, against the loudest static filter on its path, bar the pinned set [then] broken, [else stop]
// [if] the knob sits at the detent under any variant [then] the dry path is not bit-exact (gain 1, wet 0, flat Q, makeup 1), [else stop]
// [if] the Rust engine plays [then] the mirror does not report the three FILTER variants active: false, [else stop]
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';

import { deckOneNodes, fakeContext } from './color-fx-variant-fakes.mjs';
import { SpecAudioParam } from './fixtures/spec-audio-param.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const SR = 48000;
const DOMAIN = 'variant_filter_glide_domain';
const TIME = 'variant_filter_glide_time';
const CEILING = 'variant_filter_resonance_ceiling';
const IDS = [DOMAIN, TIME, CEILING];
const DOMAINS = ['hz', 'octave'];
const TIMES = ['fast', 'reference', 'smooth'];
const CEILINGS = ['mild', 'reference', 'screaming'];
const FLICK_MS = [60, 150, 400];
/** Knob step of the simulated hand: one control message per ms. */
const STEP_MS = 1;

/**
 * Span (octaves) delivered at gesture end, pinned from the shipped glide code (1 ms knob
 * steps, 48 kHz). The 150 ms row is the spec 06 ratchet: the winner's value is held within
 * 2 percentage points once the A/B seals it. Key: `${flick}:${domain}:${time}`.
 */
const PINNED_SPANS = {
	'hp-to-detent:150:hz:fast': 7.563,
	'hp-to-detent:150:octave:fast': 7.584,
	'hp-to-detent:150:hz:reference': 7.226,
	'hp-to-detent:150:octave:reference': 7.345,
	'hp-to-detent:150:hz:smooth': 6.159,
	'hp-to-detent:150:octave:smooth': 6.834,
	'hp-from-detent:150:hz:fast': 7.498,
	'hp-from-detent:150:octave:fast': 7.477,
	'hp-from-detent:150:hz:reference': 7.292,
	'hp-from-detent:150:octave:reference': 7.215,
	'hp-from-detent:150:hz:smooth': 6.952,
	'hp-from-detent:150:octave:smooth': 6.691,
	'lp-from-detent:150:hz:fast': 7.018,
	'lp-from-detent:150:octave:fast': 7.042,
	'lp-from-detent:150:hz:reference': 6.685,
	'lp-from-detent:150:octave:reference': 6.795,
	'lp-from-detent:150:hz:smooth': 5.723,
	'lp-from-detent:150:octave:smooth': 6.302
};

/**
 * Glide pairs that fail the zipper veto (click ratio over 1.5 on a 60 ms flick), measured, not
 * loosened: Octave at 5 ms clicks at about 1.96 on the HP flick away from the detent. A vetoed pair
 * cannot win the A/B; the test fails if it stops clicking (drop it here) or another pair starts.
 */
const CLICK_VETOED = new Set(['hp-from-detent:octave:fast']);

/**
 * Same veto at full resonance, per ceiling, measured against the static resonant filter.
 * Key: `${flick}:${domain}:${time}:${ceiling}`.
 */
const CLICK_VETOED_RESONANT = new Set([]);

let variants;
let glide;
let resonance;
let graph;
let live;
let channel;
let prefs;
let ipc;
let guards;
let constants;
let VARIANT_REGISTRY;

before(async () => {
	({
		variants,
		glide,
		resonance,
		graph,
		live,
		channel,
		prefs,
		ipc,
		guards,
		constants,
		VARIANT_REGISTRY
	} = await loadTypeScriptModule('tests/unit/fixtures/filter-variants-entry.ts', {
		viteApiBase: 'http://127.0.0.1:9'
	}));
});

after(() => {
	prefs.setVariant(DOMAIN, 'hz');
	prefs.setVariant(TIME, 'reference');
	prefs.setVariant(CEILING, 'reference');
	live._resetColorFxForTests();
});

//----- helpers

const FLICKS = {
	'hp-to-detent': { side: 'hp', from: 1, to: 0.5 },
	'hp-from-detent': { side: 'hp', from: 0.5, to: 1 },
	'lp-from-detent': { side: 'lp', from: 0.5, to: 0 }
};

function cornerAt(side, knob) {
	const f = guards.filterParamsFromKnob(knob);
	return side === 'hp' ? f.hpHz : f.lpHz;
}

/** Knob at time t (s) of a linear flick that starts at t0 and lasts durS, in STEP_MS steps. */
function knobAt(flickDef, t, t0, durS) {
	const steps = Math.round((durS * 1000) / STEP_MS);
	const i = Math.floor(((t - t0) * 1000) / STEP_MS + 1e-9);
	const done = Math.min(Math.max(i + 1, 0), steps) / steps;
	return t < t0 ? flickDef.from : flickDef.from + (flickDef.to - flickDef.from) * done;
}

/** Drive a corner param through a flick with glideCorner; returns the param and the step times. */
function driveFlick(flickDef, durS, domain, tauS, t0 = 0) {
	const p = new SpecAudioParam(cornerAt(flickDef.side, flickDef.from), SR);
	const steps = Math.round((durS * 1000) / STEP_MS);
	for (let i = 0; i < steps; i++) {
		const t = t0 + (i * STEP_MS) / 1000;
		glide.glideCorner(
			p,
			cornerAt(flickDef.side, knobAt(flickDef, t, t0, durS)),
			t,
			SR,
			domain,
			tauS
		);
	}
	return p;
}

function spanAtGestureEnd(flickDef, durS, domain, tauS) {
	const p = driveFlick(flickDef, durS, domain, tauS);
	const end = p.valueAt(durS);
	return Math.abs(Math.log2(end / cornerAt(flickDef.side, flickDef.from)));
}

function maxSlope(x, a, b) {
	let m = 0;
	for (let i = Math.max(1, a); i < Math.min(b, x.length); i++)
		m = Math.max(m, Math.abs(x[i] - x[i - 1]));
	return m;
}

/** Deterministic -3 dBFS peak fixture: Kellet pink noise from an LCG plus a 997 Hz tone. */
function loudFixture(frames) {
	let seed = 1;
	const white = () => {
		seed = (seed * 1664525 + 1013904223) >>> 0;
		return seed / 2 ** 31 - 1;
	};
	let [b0, b1, b2] = [0, 0, 0];
	const raw = Float64Array.from({ length: frames }, (_, i) => {
		const w = white();
		b0 = 0.99765 * b0 + w * 0.099046;
		b1 = 0.963 * b1 + w * 0.2965164;
		b2 = 0.57 * b2 + w * 1.0526913;
		return b0 + b1 + b2 + w * 0.1848 + 2 * Math.sin((2 * Math.PI * 997 * i) / SR);
	});
	const peak = raw.reduce((m, v) => Math.max(m, Math.abs(v)), 0);
	const gain = 10 ** (-3 / 20) / peak;
	return raw.map((v) => v * gain);
}

/**
 * Render the HP side of the channel FILTER sample by sample: the corner from the rendered glide
 * param, Q and makeup from the resonance law at the knob, the dry / wet crossfade on the 10 ms
 * smoothing ramp, the RBJ highpass difference equation (Web Audio Q in dB).
 */
function renderHpFlick(input, flickDef, t0, durS, domain, tauS, resonanceKnob, qMaxLinear) {
	const p = driveFlick(flickDef, durS, domain, tauS, t0);
	p.renderTo(input.length);
	const out = new Float64Array(input.length);
	const ramp = 1 - Math.exp(-1 / (graph.COLOR_FX_RAMP_SEC * SR));
	let dry = guards.filterParamsFromKnob(flickDef.from).dryGain;
	let wet = guards.filterParamsFromKnob(flickDef.from).hpWetGain;
	let [x1, x2, y1, y2] = [0, 0, 0, 0];
	for (let i = 0; i < input.length; i++) {
		const knob = knobAt(flickDef, i / SR, t0, durS);
		const law = guards.filterParamsFromKnob(knob);
		dry += (law.dryGain - dry) * ramp;
		wet += (law.hpWetGain - wet) * ramp;
		const { qDb, makeupGain } = resonance.filterResonanceParamsAt(knob, resonanceKnob, qMaxLinear);
		const w0 = (2 * Math.PI * p.rendered[i]) / SR;
		const alpha = Math.sin(w0) / (2 * 10 ** (qDb / 20));
		const cos = Math.cos(w0);
		const a0 = 1 + alpha;
		const b0 = (1 + cos) / 2 / a0;
		const y =
			b0 * input[i] - 2 * b0 * x1 + b0 * x2 - ((-2 * cos) / a0) * y1 - ((1 - alpha) / a0) * y2;
		[x2, x1, y2, y1] = [x1, input[i], y1, y];
		out[i] = dry * input[i] + wet * makeupGain * y;
	}
	return out;
}

function patchCurves(ctx) {
	for (const n of ctx.created) {
		if (n.kind !== 'biquad') continue;
		n.frequency.setValueCurveAtTime = function (curve, t, d) {
			this.events.push(['curve', Array.from(curve), t, d]);
		};
	}
}

//----- tests

describe('FILTER variant defs', () => {
	test('the three rows default to today', () => {
		assert.equal(variants.FILTER_GLIDE_DOMAIN_VARIANT.id, DOMAIN);
		assert.equal(variants.FILTER_GLIDE_TIME_VARIANT.id, TIME);
		assert.equal(variants.FILTER_RESONANCE_CEILING_VARIANT.id, CEILING);
		const byValue = (def) => def.variants.map((v) => v.value);
		assert.deepEqual(byValue(variants.FILTER_GLIDE_DOMAIN_VARIANT), DOMAINS);
		assert.deepEqual(byValue(variants.FILTER_GLIDE_TIME_VARIANT), TIMES);
		assert.deepEqual(byValue(variants.FILTER_RESONANCE_CEILING_VARIANT), CEILINGS);
		const def = (id) => VARIANT_REGISTRY.find((d) => d.id === id);
		assert.equal(
			variants.FILTER_GLIDE_DOMAIN_BY_VARIANT[def(DOMAIN).defaultValue],
			constants.FILTER_GLIDE_DOMAIN
		);
		assert.equal(
			variants.FILTER_GLIDE_SEC_BY_VARIANT[def(TIME).defaultValue],
			constants.FILTER_GLIDE_S
		);
		assert.equal(
			variants.FILTER_RES_CEILING_Q_BY_VARIANT[def(CEILING).defaultValue],
			resonance.FILTER_RES_Q_MAX_LINEAR
		);
		assert.deepEqual(Object.values(variants.FILTER_GLIDE_SEC_BY_VARIANT), [0.005, 0.01, 0.02]);
		assert.deepEqual(Object.values(variants.FILTER_RES_CEILING_Q_BY_VARIANT), [2, 4, 8]);
		for (const id of IDS) assert.equal(def(id).devOnly, true, id);
		const v = graph.colorFxVoicing((id) => def(id)?.defaultValue ?? 'reference');
		assert.deepEqual(
			{ domain: v.filterGlideDomain, tauS: v.filterGlideSec },
			graph.FILTER_GLIDE_SHIPPED
		);
	});
});

describe('glide variant on the live knob', () => {
	test('a glide change takes effect on the next knob move', () => {
		prefs.setVariant(DOMAIN, 'hz');
		prefs.setVariant(TIME, 'reference');
		live._resetColorFxForTests();
		const ctx = fakeContext();
		const nodes = deckOneNodes(channel, ctx);
		patchCurves(ctx);
		live.applyColorKnob(1, nodes, 0.9);
		const hpBefore = guards.filterParamsFromKnob(0.9).hpHz;
		assert.deepEqual(nodes.filterHp.frequency.last(), ['target', hpBefore, ctx.currentTime, 0.01]);
		prefs.setVariant(DOMAIN, 'octave');
		prefs.setVariant(TIME, 'smooth');
		assert.deepEqual(
			nodes.filterHp.frequency.last(),
			['target', hpBefore, ctx.currentTime, 0.01],
			'a variant change reschedules nothing'
		);
		ctx.currentTime += 0.5;
		const from = nodes.filterHp.frequency.value;
		const to = guards.filterParamsFromKnob(0.95).hpHz;
		live.applyColorKnob(1, nodes, 0.95);
		const expected = Array.from(
			Float32Array.from(glide.octaveGlideCurve(from, to, ctx.sampleRate, 0.02))
		);
		const last = nodes.filterHp.frequency.last();
		assert.equal(last[0], 'curve');
		assert.deepEqual(last[1], expected);
		assert.equal(last[2], ctx.currentTime);
		prefs.setVariant(DOMAIN, 'hz');
		prefs.setVariant(TIME, 'fast');
		live.applyColorKnob(1, nodes, 0.9);
		assert.deepEqual(nodes.filterHp.frequency.last(), ['target', hpBefore, ctx.currentTime, 0.005]);
	});

	test('the glide variants are read once and then only through onVariantChange', () => {
		prefs.setVariant(DOMAIN, 'hz');
		prefs.setVariant(TIME, 'reference');
		const reads = [];
		graph.colorFxVoicing((id) => {
			reads.push(id);
			return prefs.readVariant(id);
		});
		assert.ok(reads.includes(DOMAIN) && reads.includes(TIME));
		assert.deepEqual(reads, [...new Set(reads)], 'one read per variant');
		const seen = [];
		const off = graph.bindColorFxVoicing((patch) => seen.push(patch));
		prefs.setVariant(DOMAIN, 'octave');
		prefs.setVariant(DOMAIN, 'octave');
		prefs.setVariant(TIME, 'smooth');
		off();
		prefs.setVariant(TIME, 'fast');
		assert.deepEqual(seen, [{ filterGlideDomain: 'octave' }, { filterGlideSec: 0.02 }]);
		prefs.setVariant(DOMAIN, 'hz');
		prefs.setVariant(TIME, 'reference');
	});
});

describe('flick spans per glide variant', () => {
	const spans = {};
	before(() => {
		for (const [name, def] of Object.entries(FLICKS)) {
			for (const ms of FLICK_MS) {
				for (const d of DOMAINS) {
					for (const t of TIMES) {
						const tau = variants.FILTER_GLIDE_SEC_BY_VARIANT[t];
						spans[`${name}:${ms}:${d}:${t}`] = spanAtGestureEnd(def, ms / 1000, d, tau);
					}
				}
			}
		}
		const rows = [];
		for (const name of Object.keys(FLICKS))
			for (const t of TIMES)
				rows.push(
					`${name} ${t}: ` +
						FLICK_MS.map((ms) => {
							const hz = spans[`${name}:${ms}:hz:${t}`];
							const oct = spans[`${name}:${ms}:octave:${t}`];
							return `${ms} ms Hz ${hz.toFixed(3)} Oct ${oct.toFixed(3)} gap ${(oct - hz).toFixed(3)}`;
						}).join(' | ')
				);
		console.log(`FILTER flick span at gesture end (octaves)\n${rows.join('\n')}`);
	});

	test('Octave beats Hertz by at least 1 octave on a 60 ms flick toward the detent at 10 and 20 ms', () => {
		for (const t of ['reference', 'smooth']) {
			const gap = spans[`hp-to-detent:60:octave:${t}`] - spans[`hp-to-detent:60:hz:${t}`];
			assert.ok(gap >= 1, `${t} 60 ms gap ${gap}`);
		}
	});

	test('the 150 ms gap stays under 1 octave for every glide time (the issue target is not reachable)', () => {
		for (const t of TIMES) {
			const gap = spans[`hp-to-detent:150:octave:${t}`] - spans[`hp-to-detent:150:hz:${t}`];
			assert.ok(gap < 1, `${t} 150 ms gap ${gap}`);
		}
	});

	test('the 150 ms spans match the pinned ratchet within 0.02 octave', () => {
		for (const [key, pinned] of Object.entries(PINNED_SPANS)) {
			assert.ok(Math.abs(spans[key] - pinned) <= 0.02, `${key}: ${spans[key]} vs pinned ${pinned}`);
		}
		assert.equal(
			Object.keys(PINNED_SPANS).length,
			Object.keys(FLICKS).length * DOMAINS.length * TIMES.length
		);
	});

	test('every flick settles on the knob within 10 time constants of gesture end (glide never strands)', () => {
		for (const [name, def] of Object.entries(FLICKS)) {
			const target = cornerAt(def.side, def.to);
			for (const ms of FLICK_MS)
				for (const d of DOMAINS)
					for (const t of TIMES) {
						const tau = variants.FILTER_GLIDE_SEC_BY_VARIANT[t];
						const p = driveFlick(def, ms / 1000, d, tau);
						const miss = Math.abs(Math.log2(p.valueAt(ms / 1000 + 10 * tau) / target));
						assert.ok(miss <= 0.05, `${name} ${ms} ms ${d} ${t}: ${miss} octave short`);
					}
		}
	});
});

describe('resonance ceiling', () => {
	test('each ceiling bounds the PARAMETER Q range and the shipped forms are unchanged', () => {
		for (const value of CEILINGS) {
			const c = variants.FILTER_RES_CEILING_Q_BY_VARIANT[value];
			const qDbMax = resonance.resonanceQDbMax(c);
			assert.equal(qDbMax, 20 * Math.log10(c), value);
			assert.equal(resonance.resonanceQDbFromKnobAt(1, c), qDbMax, value);
			assert.equal(resonance.resonanceQDbFromKnobAt(0, c), resonance.FILTER_RES_Q_DB_FLAT, value);
			let top = -Infinity;
			for (let i = 0; i <= 100; i++) {
				for (let j = 0; j <= 100; j++) {
					const { qDb, makeupGain } = resonance.filterResonanceParamsAt(i / 100, j / 100, c);
					assert.ok(qDb <= qDbMax + 1e-12 && Number.isFinite(makeupGain), `${value} ${i} ${j}`);
					top = Math.max(top, qDb);
				}
			}
			assert.ok(qDbMax - top < 1e-9, `${value} reaches its ceiling (${top} of ${qDbMax})`);
		}
		for (let i = 0; i <= 20; i++) {
			const k = i / 20;
			assert.equal(resonance.resonanceQDbFromKnob(k), resonance.resonanceQDbFromKnobAt(k, 4));
			assert.deepEqual(
				resonance.filterResonanceParams(0.8, k),
				resonance.filterResonanceParamsAt(0.8, k, 4)
			);
		}
		assert.throws(() => resonance.resonanceQDbMax(3), /ceiling must be one of 2\|4\|8, got 3/);
		assert.throws(() => resonance.resonanceMakeupGainAt(12.1, 1000, 'hp', 4), RangeError);
	});

	test('a ceiling change ramps Q over 10 ms and fires once per real change', () => {
		const lp = new SpecAudioParam(resonance.FILTER_RES_Q_DB_FLAT, SR);
		const hp = new SpecAudioParam(resonance.FILTER_RES_Q_DB_FLAT, SR);
		const seen = [];
		const off = resonance.bindFilterResonanceCeiling((c) => {
			seen.push(c);
			resonance.rampFilterResonanceQ([lp, hp], resonance.resonanceQDbFromKnobAt(1, c), 1);
		});
		prefs.setVariant(CEILING, 'screaming');
		prefs.setVariant(CEILING, 'screaming');
		prefs.setVariant(CEILING, 'mild');
		off();
		prefs.setVariant(CEILING, 'reference');
		assert.deepEqual(seen, [8, 2]);
		const target = 20 * Math.log10(2);
		for (const p of [lp, hp]) {
			assert.deepEqual(p.calls.slice(-2), [
				['cancel', 1],
				['target', target, 1, 0.01]
			]);
			assert.equal(resonance.FILTER_RES_Q_RAMP_SEC, graph.COLOR_FX_RAMP_SEC);
			assert.ok(Math.abs(p.valueAt(1 + 5 * 0.01) - target) <= 0.01 * target);
		}
	});

	test('Q 8 swept full HP travel in 150 ms never goes over 0 dBFS', () => {
		const t0 = 0.05;
		const input = loudFixture(Math.round((t0 + 0.15 + 0.2) * SR));
		const out = renderHpFlick(input, FLICKS['hp-from-detent'], t0, 0.15, 'hz', 0.01, 1, 8);
		assert.ok(out.every(Number.isFinite), 'NaN in render');
		const peak = out.reduce((m, y) => Math.max(m, Math.abs(y)), 0);
		console.log(`Q 8 150 ms HP sweep peak ${(20 * Math.log10(peak)).toFixed(2)} dBFS`);
		assert.ok(peak <= 1, `peak ${peak}`);
	});
});

describe('click ratio on a 60 ms flick', () => {
	test('at most 1.5 under every glide domain, time and ceiling at the live resonance, bar the vetoed pair', () => {
		const t0 = 0.05;
		const durS = 0.06;
		const frames = Math.round((t0 + durS + 0.1) * SR);
		const tone = Float64Array.from(
			{ length: frames },
			(_, i) => 10 ** (-3 / 20) * Math.sin((2 * Math.PI * 997 * i) / SR)
		);
		const at = Math.round(t0 * SR);
		const end = Math.round((t0 + durS) * SR);
		const X = Math.round(graph.COLOR_FX_RAMP_SEC * SR);
		const ratios = {};
		for (const name of ['hp-from-detent', 'hp-to-detent']) {
			for (const d of DOMAINS)
				for (const t of TIMES)
					for (const c of CEILINGS) {
						const tau = variants.FILTER_GLIDE_SEC_BY_VARIANT[t];
						const q = variants.FILTER_RES_CEILING_Q_BY_VARIANT[c];
						const out = renderHpFlick(
							tone,
							FLICKS[name],
							t0,
							durS,
							d,
							tau,
							resonance.FILTER_RES_DEFAULT,
							q
						);
						const ratio =
							maxSlope(out, at, end + 2 * X) /
							Math.max(maxSlope(out, at - 4 * X, at), maxSlope(tone, at, end + 2 * X));
						ratios[`${name}:${d}:${t}:${c}`] = ratio;
						if (CLICK_VETOED.has(`${name}:${d}:${t}`))
							assert.ok(
								ratio > 1.5,
								`${name} ${d} ${t} ${c} no longer clicks (${ratio}): drop the veto`
							);
						else assert.ok(ratio <= 1.5, `${name} ${d} ${t} ${c} click ratio ${ratio}`);
					}
		}
		const shown = Object.entries(ratios).filter(([k]) => k.endsWith(':reference'));
		console.log(
			`60 ms flick click ratio\n${shown.map(([k, r]) => `${k} ${r.toFixed(3)}`).join('\n')}`
		);
	});

	test('at most 1.5 under every ceiling at full resonance, against the static resonant filter', () => {
		const t0 = 0.05;
		const durS = 0.06;
		const frames = Math.round((t0 + durS + 0.1) * SR);
		const tone = Float64Array.from(
			{ length: frames },
			(_, i) => 10 ** (-3 / 20) * Math.sin((2 * Math.PI * 997 * i) / SR)
		);
		const at = Math.round(t0 * SR);
		const end = Math.round((t0 + durS) * SR);
		const X = Math.round(graph.COLOR_FX_RAMP_SEC * SR);
		const ratios = {};
		/**
		 * Fair baseline: the loudest static filter on the flick's path (the same filter held still at
		 * each of 33 knob positions from start to end, at the same ceiling and full resonance). The
		 * resonant peak passing the tone mid-gesture is in the reference slope, so only the motion is
		 * measured. Held only at the gesture-end corner, the passing peak alone reads 1.5 to 4.4.
		 */
		const staticSlope = (flick, q) => {
			let m = 0;
			for (let k = 0; k <= 32; k++) {
				const knob = flick.from + ((flick.to - flick.from) * k) / 32;
				const held = { side: flick.side, from: knob, to: knob };
				m = Math.max(
					m,
					maxSlope(renderHpFlick(tone, held, t0, durS, 'hz', 0.01, 1, q), at, frames)
				);
			}
			return m;
		};
		for (const name of ['hp-from-detent', 'hp-to-detent']) {
			const flick = FLICKS[name];
			for (const c of CEILINGS) {
				const q = variants.FILTER_RES_CEILING_Q_BY_VARIANT[c];
				const still = staticSlope(flick, q);
				for (const d of DOMAINS)
					for (const t of TIMES) {
						const tau = variants.FILTER_GLIDE_SEC_BY_VARIANT[t];
						const out = renderHpFlick(tone, flick, t0, durS, d, tau, 1, q);
						assert.ok(out.every(Number.isFinite), `${name} ${d} ${t} ${c} NaN`);
						const ratio =
							maxSlope(out, at, end + 2 * X) / Math.max(maxSlope(out, at - 4 * X, at), still);
						ratios[`${name}:${d}:${t}:${c}`] = ratio;
					}
			}
		}
		console.log(
			`60 ms flick click ratio at full resonance\n${Object.entries(ratios)
				.map(([k, r]) => `${k} ${r.toFixed(3)}`)
				.join('\n')}`
		);
		const clicking = Object.keys(ratios).filter((k) => ratios[k] > 1.5);
		assert.deepEqual(clicking.sort(), [...CLICK_VETOED_RESONANT].sort());
	});
});

describe('detent', () => {
	test('bit-exact dry under every variant', () => {
		for (const d of DOMAINS)
			for (const t of TIMES)
				for (const c of CEILINGS) {
					const ctx = fakeContext();
					const nodes = {
						filterLp: ctx.createBiquadFilter(),
						filterHp: ctx.createBiquadFilter(),
						filterDry: ctx.createGain(),
						filterLpWet: ctx.createGain(),
						filterHpWet: ctx.createGain()
					};
					patchCurves(ctx);
					const targets = { filter: guards.filterParamsFromKnob(0.5) };
					graph.applyColorFilterTargets(nodes, targets, ctx.currentTime, ctx.sampleRate, {
						domain: variants.FILTER_GLIDE_DOMAIN_BY_VARIANT[d],
						tauS: variants.FILTER_GLIDE_SEC_BY_VARIANT[t]
					});
					assert.equal(nodes.filterDry.gain.landing(), 1, `${d} ${t} ${c}`);
					assert.equal(nodes.filterLpWet.gain.landing(), 0, `${d} ${t} ${c}`);
					assert.equal(nodes.filterHpWet.gain.landing(), 0, `${d} ${t} ${c}`);
					const q = variants.FILTER_RES_CEILING_Q_BY_VARIANT[c];
					for (const r of [0, 0.5, 1])
						assert.deepEqual(resonance.filterResonanceParamsAt(0.5, r, q), {
							qDb: constants.FILTER_Q_DB,
							makeupGain: 1
						});
				}
	});
});

describe('Rust mirror', () => {
	test('the FILTER variants report inactive while Rust plays, active on Web Audio', () => {
		const rust = ipc.variantsView(prefs.readVariant, true);
		const web = ipc.variantsView(prefs.readVariant, false);
		for (const id of IDS) {
			assert.equal(rust[id].active, false, id);
			assert.equal(rust[id].engine, 'webaudio', id);
			assert.equal(web[id].active, true, id);
		}
	});
});
