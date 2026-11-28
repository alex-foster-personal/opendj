// requirement: PERFMODE-16526
// [if] the handover fade is built [then] the raised-cosine out and in gains sum to 1 at every point [else stop]
// [if] two contexts report output timestamps [then] an instant in one maps to the instant heard at the same moment in the other [else stop]
// [if] the same track crossfades onto itself with up to 2 ms of alignment error over 40 ms [then] no step between samples exceeds the track's own largest step [else stop]
// [if] the same 2 ms error is a hard cut [then] the step metric exceeds the track's largest step (the metric sees clicks) [else stop]
// [if] the light player adopts a decoded track [then] it starts at the scheduled instant, offset and rate behind an equal-gain fade-in, without fetching [else stop]
// [if] Gig is left for Library with a handover wired and a track carried [then] the hold hands over instead of pausing at once [else stop]
import assert from 'node:assert/strict';
import test from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const handover = await loadTypeScriptModule('src/lib/player/light-handover.ts');
const playerMod = await loadTypeScriptModule('src/lib/library/library-preview-player.ts');
const park = await loadTypeScriptModule('src/lib/rb/gig-engine-park.ts');

const RATE = 44_100;

/** A deterministic, music-like signal: three partials plus seeded noise. */
function _track(seconds) {
	const out = new Float32Array(Math.round(seconds * RATE));
	let seed = 7;
	for (let i = 0; i < out.length; i += 1) {
		seed = (seed * 1_103_515_245 + 12_345) % 2_147_483_648;
		const noise = seed / 2_147_483_648 - 0.5;
		const t = i / RATE;
		out[i] =
			0.4 * Math.sin(2 * Math.PI * 55 * t) +
			0.25 * Math.sin(2 * Math.PI * 440 * t) +
			0.1 * Math.sin(2 * Math.PI * 3_100 * t) +
			0.1 * noise;
	}
	return out;
}

function _maxStep(samples) {
	let max = 0;
	for (let i = 1; i < samples.length; i += 1)
		max = Math.max(max, Math.abs(samples[i] - samples[i - 1]));
	return max;
}

test('the fade law is equal gain', () => {
	const { fadeOut, fadeIn } = handover.equalGainCurves(64);
	assert.equal(fadeOut[0], 1);
	assert.ok(Math.abs(fadeIn[63] - 1) < 1e-6);
	for (let i = 0; i < 64; i += 1) {
		assert.ok(Math.abs(fadeOut[i] + fadeIn[i] - 1) < 1e-6, `point ${i}`);
	}
	assert.throws(() => handover.equalGainCurves(1), /2 or more points/);
});

test('an instant maps to the instant heard at the same moment in the other context', () => {
	const gig = { contextTime: 100, performanceTime: 50_000 };
	const light = { contextTime: 0.5, performanceTime: 50_020 };
	// Gig's 100.06 is heard at 50_060 ms; the light context hears 0.54 then.
	assert.ok(Math.abs(handover.mapContextTime(gig, light, 100.06) - 0.54) < 1e-9);
	assert.throws(
		() => handover.readOutputStamp('light player', { contextTime: 0, performanceTime: 0 }),
		/no output timestamp/
	);
});

test('the crossfade onto the same track adds no click up to 2 ms of error', () => {
	const track = _track(2);
	const own = _maxStep(track);
	const fade = Math.round((handover.HANDOVER_FADE_MS / 1000) * RATE);
	for (const errorMs of [0, 0.5, 1, 2]) {
		const offset = Math.round((errorMs / 1000) * RATE);
		const step = handover.maxStepAcrossFade(track, track, RATE, fade, offset);
		assert.ok(step <= own, `error ${errorMs} ms: step ${step} over the track's own ${own}`);
	}
});

test('a hard cut with 2 ms of error is a click the metric sees', () => {
	const track = _track(2);
	const own = _maxStep(track);
	const offset = Math.round(0.002 * RATE);
	const step = handover.maxStepAcrossFade(track, track, RATE + 37, 1, offset);
	assert.ok(step > own, `hard cut step ${step} should exceed ${own}`);
});

function _fakes() {
	const calls = { starts: [], curves: [], fetches: 0, connects: [] };
	let now = 10;
	const context = {
		get currentTime() {
			return now;
		},
		destination: 'dest',
		decodeAudioData: async () => ({ duration: 1 }),
		createBufferSource() {
			return {
				buffer: null,
				onended: null,
				playbackRate: { value: 1 },
				connect(to) {
					calls.connects.push(['source', to === 'dest' ? 'dest' : 'gain']);
				},
				start(when, offset) {
					calls.starts.push({ when, offset, rate: this.playbackRate.value });
				},
				stop() {},
				disconnect() {}
			};
		},
		createGain() {
			return {
				gain: {
					setValueCurveAtTime(values, at, seconds) {
						calls.curves.push({ first: values[0], last: values[values.length - 1], at, seconds });
					}
				},
				connect(to) {
					calls.connects.push(['gain', to === 'dest' ? 'dest' : 'bus']);
				},
				disconnect() {}
			};
		},
		getOutputTimestamp: () => ({ contextTime: now, performanceTime: 1_000 }),
		resume: async () => {},
		close: async () => {}
	};
	const player = playerMod.createLibraryPreviewPlayer({
		fetchAudio: async () => {
			calls.fetches += 1;
			return new ArrayBuffer(8);
		},
		createContext: () => context,
		onchange: () => {},
		setInterval: () => 1,
		clearInterval: () => {},
		setTimeout: (fn) => {
			fn();
			return 1;
		},
		clearTimeout: () => {}
	});
	return { calls, player, advance: (s) => (now += s) };
}

test('the light player adopts a decoded track at the scheduled instant, offset and rate', async () => {
	const { calls, player, advance } = _fakes();
	const { fadeIn } = handover.equalGainCurves();
	const plan = await player.adopt({
		stable_id: 'trk',
		buffer: { duration: 300 },
		fadeIn,
		fadeSec: 0.04,
		schedule: (ctx) => ({ whenSec: ctx.currentTime + 0.06, offsetSec: 72.5, rate: 1.02 })
	});
	assert.deepEqual(plan, { whenSec: 10.06, offsetSec: 72.5, rate: 1.02 });
	assert.equal(calls.fetches, 0);
	assert.deepEqual(calls.starts, [{ when: 10.06, offset: 72.5, rate: 1.02 }]);
	assert.deepEqual(calls.curves, [
		{ first: 0, last: fadeIn[fadeIn.length - 1], at: 10.06, seconds: 0.04 }
	]);
	// The fade gain plays out through the player's one output bus (SET-12).
	assert.deepEqual(calls.connects, [
		['source', 'gain'],
		['gain', 'dest'],
		['gain', 'bus']
	]);
	assert.equal(player.snapshot().status, 'playing');
	advance(1.06);
	// One second after the start instant at 1.02x: 72.5 + 1.02 s.
	player.pause();
	assert.ok(Math.abs(player.snapshot().position_ms - 73_520) < 1e-6);
});

test('the hold hands the carry over instead of pausing at once', () => {
	park.resetGigEngineParkForTest();
	const seen = [];
	const carry = {
		deck: 2,
		stable_id: 'trk',
		position_ms: 61_000,
		duration_ms: 300_000,
		playing: true
	};
	const plan = {
		teardown: () => seen.push('teardown'),
		readCarry: () => carry,
		pauseDecks: () => seen.push('pause'),
		handOver: (c) => seen.push(`handover ${c.stable_id}`),
		graceMs: 30_000
	};
	const timers = { setTimeout: () => 1, clearTimeout: () => {}, now: () => 0 };
	assert.equal(park.leaveGig('/', plan, timers), 'held');
	assert.deepEqual(seen, ['handover trk']);
	park.resetGigEngineParkForTest();
	const plain = { ...plan, handOver: undefined };
	seen.length = 0;
	park.leaveGig('/', plain, timers);
	assert.deepEqual(seen, ['pause']);
	park.resetGigEngineParkForTest();
});
