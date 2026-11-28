// requirement: B2BBOOTH-24
// requirement: B2BBOOTH-30
// [if] a 20 Hz position sample says frame F at Link time T with rate R [then] the display shows F + (t - T) x 48 kHz x R at Link time t
// [if] a sample arrives older than the one kept for its deck [then] it is dropped and counted, never shown
// [if] no sample has arrived for 2 s [then] the deck reads stale, and not at 1.9 s
// [if] the audio laptop's samples arrive 25 ms late with 1% loss and the deck bends [then] the simulated display drift p95 stays under 10 ms
// [if] a million samples are ingested and read [then] the heap does not grow with them (no allocation per sample)
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let d;
before(async () => {
	d = await loadTypeScriptModule('src/lib/rb/link/booth/booth-display.ts');
});

const pos = (deck, pos_frames, at_link_us, rate = 1) => ({
	kind: 'pos',
	deck,
	pos_frames,
	at_link_us,
	rate
});

describe('B2BBOOTH-24 playhead extrapolation from position samples', () => {
	test('frames and ms convert on the 48 kHz booth timeline', () => {
		assert.equal(d.BOOTH_FRAME_RATE, 48_000);
		assert.equal(d.boothFramesToMs(48_000), 1000);
		assert.equal(d.boothMsToFrames(1000), 48_000);
		assert.equal(d.boothMsToFrames(0.5), 24);
	});

	test('no sample yet: null, never a fabricated position', () => {
		const display = d.createBoothDisplay();
		assert.equal(display.positionMs(1, 1_000_000), null);
		assert.equal(display.positionFrames(2, 1_000_000), null);
	});

	test('extrapolates with the sample rate between samples', () => {
		const display = d.createBoothDisplay();
		assert.equal(display.ingest(pos(1, 480_000, 10_000_000, 1), 10_025_000), true);
		// 50 ms later at rate 1: 10 s + 50 ms
		assert.equal(display.positionMs(1, 10_050_000), 10_050);
		const bent = d.createBoothDisplay();
		bent.ingest(pos(3, 480_000, 10_000_000, 1.08), 10_025_000);
		assert.ok(Math.abs(bent.positionMs(3, 10_050_000) - (10_000 + 50 * 1.08)) < 1e-9);
	});

	test('a paused deck (rate 0) holds its position', () => {
		const display = d.createBoothDisplay();
		display.ingest(pos(2, 96_000, 5_000_000, 0), 5_010_000);
		assert.equal(display.positionMs(2, 9_000_000), 2000);
	});

	test('decks are independent', () => {
		const display = d.createBoothDisplay();
		display.ingest(pos(1, 48_000, 1_000_000), 1_000_000);
		display.ingest(pos(4, 96_000, 1_000_000), 1_000_000);
		assert.equal(display.positionMs(1, 1_000_000), 1000);
		assert.equal(display.positionMs(4, 1_000_000), 2000);
		assert.equal(display.positionMs(2, 1_000_000), null);
	});

	test('an out-of-order (older) sample is dropped and counted; an equal-time one too', () => {
		const display = d.createBoothDisplay();
		display.ingest(pos(1, 480_000, 10_050_000), 10_060_000);
		assert.equal(display.ingest(pos(1, 1, 10_000_000), 10_070_000), false);
		assert.equal(display.ingest(pos(1, 2, 10_050_000), 10_070_000), false);
		assert.equal(display.droppedOutOfOrder(), 2);
		assert.equal(display.positionMs(1, 10_050_000), 10_000);
	});

	test('control: a newer sample replaces the kept one', () => {
		const display = d.createBoothDisplay();
		display.ingest(pos(1, 480_000, 10_000_000), 10_010_000);
		assert.equal(display.ingest(pos(1, 960_000, 10_050_000), 10_060_000), true);
		assert.equal(display.positionMs(1, 10_050_000), 20_000);
	});

	test('stale exactly at 2 s without a sample, not at 1.9 s (both directions)', () => {
		assert.equal(d.BOOTH_DISPLAY_STALE_US, 2_000_000);
		const display = d.createBoothDisplay();
		display.ingest(pos(1, 0, 1_000_000), 1_000_000);
		assert.equal(display.isStale(1, 2_900_000), false);
		assert.equal(display.isStale(1, 2_999_999), false);
		assert.equal(display.isStale(1, 3_000_000), true);
		assert.equal(display.isStale(2, 1_000_000), true, 'a deck with no sample at all is stale');
	});

	test('invalid samples throw loudly', () => {
		const display = d.createBoothDisplay();
		assert.throws(() => display.ingest(pos(5, 0, 1), 1), /deck/);
		assert.throws(() => display.ingest(pos(1, Number.NaN, 1), 1), /pos_frames/);
		assert.throws(() => display.ingest(pos(1, 0, 1, -1), 1), /rate/);
		assert.throws(() => display.ingest({ ...pos(1, 0, 1), kind: 'ctl' }, 1), /kind/);
		const { kind: _omit, ...body } = pos(1, 48_000, 1);
		assert.equal(display.ingest(body, 1), true, 'the core pos body without kind is accepted');
	});

	test('reset forgets one deck or all', () => {
		const display = d.createBoothDisplay();
		display.ingest(pos(1, 0, 1), 1);
		display.ingest(pos(2, 0, 1), 1);
		display.reset(1);
		assert.equal(display.positionMs(1, 1), null);
		assert.notEqual(display.positionMs(2, 1), null);
		display.reset();
		assert.equal(display.positionMs(2, 1), null);
	});
});

/** Deterministic PRNG so the simulation is reproducible. */
function lcg(seed) {
	let s = seed >>> 0;
	return () => {
		s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
		return s / 2 ** 32;
	};
}

function p95(values) {
	const sorted = [...values].sort((a, b) => a - b);
	return sorted[Math.floor(sorted.length * 0.95)];
}

/**
 * Simulated network, NOT the netns rig: truth integrates a rate that bends
 * (+/-8% jog bends of 300 ms every 2 s, a 2% tempo move at 10 s); samples
 * every 50 ms, delivered after 25 ms +/- 5 ms jitter, 1% lost, unordered.
 */
function simulateDrift({ delayUs, jitterUs, loss, seconds, seed, stampAtArrival = false }) {
	const rnd = lcg(seed);
	const stepUs = 1000;
	const rateAt = (tUs) => {
		const base = tUs >= 10_000_000 ? 1.02 : 1;
		const inBend = tUs % 2_000_000 < 300_000;
		return inBend ? base * (Math.floor(tUs / 2_000_000) % 2 === 0 ? 1.08 : 0.92) : base;
	};
	const truth = new Float64Array(Math.ceil((seconds * 1e6) / stepUs) + 2);
	for (let i = 1; i < truth.length; i += 1)
		truth[i] = truth[i - 1] + (stepUs / 1e6) * 48_000 * rateAt((i - 1) * stepUs);
	const arrivals = [];
	for (let t = 0; t < seconds * 1e6; t += 50_000) {
		if (rnd() < loss) continue;
		const arrive = t + delayUs + (rnd() * 2 - 1) * jitterUs;
		arrivals.push({
			arrive,
			sample: pos(1, truth[t / stepUs], stampAtArrival ? Math.round(arrive) : t, rateAt(t))
		});
	}
	arrivals.sort((a, b) => a.arrive - b.arrive);
	const display = d.createBoothDisplay();
	const drifts = [];
	let next = 0;
	for (let t = 1_000_000; t < seconds * 1e6; t += 16_667) {
		while (next < arrivals.length && arrivals[next].arrive <= t) {
			display.ingest(arrivals[next].sample, arrivals[next].arrive);
			next += 1;
		}
		const shown = display.positionFrames(1, t);
		const actual = truth[Math.round(t / stepUs)];
		drifts.push(Math.abs(shown - actual) / 48);
	}
	return { p95: p95(drifts), max: Math.max(...drifts), n: drifts.length };
}

describe('B2BBOOTH-24 simulated display drift (pure, not the rig)', () => {
	test('25 ms delay, 1% loss, bends: drift p95 under 10 ms', () => {
		const r = simulateDrift({ delayUs: 25_000, jitterUs: 5_000, loss: 0.01, seconds: 60, seed: 7 });
		console.log(
			`[booth-display] simulated drift 25 ms / 1% loss: p95 ${r.p95.toFixed(3)} ms, max ${r.max.toFixed(3)} ms over ${r.n} frames`
		);
		assert.ok(r.p95 <= 10, `p95 ${r.p95}`);
	});
	test('positive control: samples stamped at arrival (network delay ignored) read as drift past 10 ms', () => {
		// The instrument must be able to SEE drift: a sender that stamps the
		// receive time instead of the audible time is late by the 25 ms delay.
		const r = simulateDrift({
			delayUs: 25_000,
			jitterUs: 5_000,
			loss: 0.01,
			seconds: 30,
			seed: 7,
			stampAtArrival: true
		});
		assert.ok(r.p95 > 10, `p95 ${r.p95}`);
	});
});

describe('B2BBOOTH-30 no allocation per position sample', () => {
	test('a million ingest + read calls do not grow the heap', () => {
		const display = d.createBoothDisplay();
		const sample = pos(1, 0, 0, 1);
		for (let i = 0; i < 50_000; i += 1) {
			sample.at_link_us = i * 50_000;
			display.ingest(sample, sample.at_link_us);
			display.positionFrames(1, sample.at_link_us + 10_000);
		}
		globalThis.gc?.();
		const before = process.memoryUsage().heapUsed;
		const t0 = process.hrtime.bigint();
		const n = 1_000_000;
		let sink = 0;
		for (let i = 50_000; i < 50_000 + n; i += 1) {
			sample.at_link_us = i * 50_000;
			sample.pos_frames = i * 2400;
			display.ingest(sample, sample.at_link_us);
			sink += display.positionFrames(1, sample.at_link_us + 10_000);
		}
		const ns = Number(process.hrtime.bigint() - t0) / n;
		const grew = process.memoryUsage().heapUsed - before;
		console.log(
			`[booth-display] ${ns.toFixed(1)} ns per ingest+read, heap delta ${(grew / 1024).toFixed(0)} KiB over ${n} samples`
		);
		assert.ok(sink > 0);
		assert.ok(grew < 2 * 1024 * 1024, `heap grew ${grew} bytes`);
	});
});
