// requirement: DECKCTL-16997
// Issue #15780: pure spin-up ramp law; transport integration is separate.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let ramp;

before(async () => {
	ramp = await loadTypeScriptModule('src/lib/rb/spin-up-ramp.ts');
});

const DURATIONS = [0.25, 0.7];

test('[if] time advances [then] rate is linear and clamped to [0, 1], [else stop].', () => {
	for (const duration of DURATIONS) {
		for (const time of [-duration, 0]) {
			assert.equal(ramp.spinUpRate(time, duration), 0, `D=${duration}, t=${time}`);
		}
		for (const time of [duration, duration * 2]) {
			assert.equal(ramp.spinUpRate(time, duration), 1, `D=${duration}, t=${time}`);
		}
		for (const fraction of [0.1, 0.25, 0.5, 0.75, 0.9]) {
			const time = fraction * duration;
			assert.ok(
				Math.abs(ramp.spinUpRate(time, duration) - fraction) <= 1e-12,
				`D=${duration}, t=${time}, expected rate=${fraction}`
			);
		}
	}
});

test('[if] rate is summed at 48 kHz [then] distance agrees within 1 ms, [else stop].', () => {
	const sampleRate = 48_000;
	for (const duration of DURATIONS) {
		const sampleCount = Math.round(duration * sampleRate);
		let distance = 0;
		for (let i = 0; i < sampleCount; i++) {
			distance += ramp.spinUpRate(i / sampleRate, duration) / sampleRate;
		}
		assert.ok(
			Math.abs(distance - ramp.spinUpDistanceSec(duration)) <= 0.001,
			`D=${duration}, integrated distance=${distance}`
		);
	}
});

test('[if] a ramp completes [then] distance and lag each equal half its duration, [else stop].', () => {
	for (const duration of DURATIONS) {
		const distance = ramp.spinUpDistanceSec(duration);
		const lag = ramp.spinUpLagSec(duration);
		assert.equal(distance, duration / 2, `distance for D=${duration}`);
		assert.equal(lag, duration / 2, `lag for D=${duration}`);
		assert.equal(distance + lag, duration, `distance + lag for D=${duration}`);
	}
});

test('[if] duration is invalid [then] every export throws a named RangeError, [else stop].', () => {
	for (const duration of [0, -0, -1, NaN, Infinity, -Infinity]) {
		const calls = [
			...[-1, 0, 0.1, 1].map((time) => () => ramp.spinUpRate(time, duration)),
			() => ramp.spinUpDistanceSec(duration),
			() => ramp.spinUpLagSec(duration)
		];
		for (const call of calls) {
			assert.throws(
				call,
				(error) => error instanceof RangeError && /durationSec/.test(error.message),
				`D=${duration}`
			);
		}
	}
});
