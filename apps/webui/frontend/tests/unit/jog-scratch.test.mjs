import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

/**
 * Issue #15782 (parent #10097): scratch rate from pointer angle, Direct and Smoothed.
 *
 * if a steady one revolution per 1.8 s does not read rate 1 after 100 ms in either mode then broken
 * if a held hand does not read rate 0 then broken
 * if a fixture replay differs or Direct is not 6 dB above Smoothed in high-frequency energy then broken
 * if a repeated or backwards timestamp is not dropped, or any rate is NaN or infinite, then broken
 */

let REV_SECONDS;
let scratchRates;

before(async () => {
	({ REV_SECONDS, scratchRates } = await loadTypeScriptModule('src/lib/rb/jog-scratch.ts'));
});

const MODES = ['direct', 'smoothed'];
const STEPS_MS = [16, 9, 21, 12, 17];
const gesture = JSON.parse(
	readFileSync(new URL('./fixtures/jog-scratch-gesture.json', import.meta.url), 'utf8')
);

const unevenTimes = (untilMs) => {
	const times = [0];
	for (let i = 0; times.at(-1) < untilMs; i++)
		times.push(times.at(-1) + STEPS_MS[i % STEPS_MS.length]);
	return times;
};

const steadySamples = (untilMs) =>
	unevenTimes(untilMs).map((tMs) => {
		const a = (2 * Math.PI * tMs) / 1800;
		return { tMs, angleRad: Math.atan2(Math.sin(a), Math.cos(a)) };
	});

const highFrequencyEnergy = (rates) =>
	rates.slice(1).reduce((sum, rate, i) => sum + (rate - rates[i]) ** 2, 0);

test('one revolution per 1.8 s reads rate 1 after 100 ms in both modes', () => {
	assert.equal(REV_SECONDS, 1.8);
	const samples = steadySamples(1000);
	for (const mode of MODES) {
		const rates = scratchRates(samples, mode);
		assert.equal(rates.length, samples.length - 1);
		rates.forEach((rate, i) => {
			if (samples[i + 1].tMs <= 100) return;
			assert.ok(Math.abs(rate - 1) <= 0.01, `${mode} rate ${rate} at ${samples[i + 1].tMs} ms`);
		});
	}
});

test('a held hand reads rate 0 in both modes', () => {
	const samples = unevenTimes(500).map((tMs) => ({ tMs, angleRad: 2.5 }));
	for (const mode of MODES) {
		const rates = scratchRates(samples, mode);
		assert.equal(rates.length, samples.length - 1);
		assert.ok(
			rates.every((rate) => rate === 0),
			mode
		);
	}
});

// The fixture measured 10.5 dB when it was generated.
test('the recorded gesture replays identically and Direct carries 6 dB more HF energy', () => {
	const [direct, smoothed] = MODES.map((mode) => {
		const first = scratchRates(gesture.samples, mode);
		assert.deepEqual(scratchRates(gesture.samples, mode), first, mode);
		return first;
	});
	assert.equal(direct.length, 119);
	assert.equal(smoothed.length, 119);
	const gapDb = 10 * Math.log10(highFrequencyEnergy(direct) / highFrequencyEnergy(smoothed));
	assert.ok(gapDb >= 6, `Direct is only ${gapDb.toFixed(2)} dB above Smoothed`);
});

test('a repeated or backwards timestamp is dropped without moving the reference', () => {
	const clean = steadySamples(200);
	const withBad = [
		...clean.slice(0, 4),
		{ tMs: clean[3].tMs, angleRad: clean[3].angleRad + 1 },
		...clean.slice(4, 7),
		{ tMs: clean[6].tMs - 5, angleRad: -2 },
		...clean.slice(7)
	];
	for (const mode of MODES) {
		const rates = scratchRates(withBad, mode);
		assert.equal(rates.length, withBad.length - 1 - 2);
		assert.ok(rates.every(Number.isFinite), mode);
		assert.deepEqual(rates, scratchRates(clean, mode), mode);
	}
});
