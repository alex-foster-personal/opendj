// requirement: FXSTUT-15967
// #15625: STUTTER re-records the new bar on resync, and chunk edges pass the click veto.
// [if] resync after a tempo rise keeps the old, longer bar [then] broken
// [if] a chunk edge clicks past ratio 1.5 at its real frame for any crossfade length [then] broken
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const SR = 48000;
const Q = 128;
const PEAK = 0.5;
const CLICK_MAX = 1.5;

let mod;

before(async () => {
	mod = await loadTypeScriptModule('tests/unit/stutter-fx-kernel-entry.mjs');
});

function makeKernel({ beatSeconds, len, rotate = 0, reverse = false, edgeXfadeFrames }) {
	const k = mod.kernel.createStutterFxKernel({
		sampleRate: SR,
		deck: 'A',
		beatSeconds,
		readVariant: (id) => {
			if (id === mod.kernel.STUTTER_CHUNK_VARIANT.id) return '1/4';
			if (id === mod.kernel.STUTTER_BLEND_VARIANT.id) return 'equal-power';
			throw new Error(`unknown variant ${id}`);
		},
		edgeXfadeFrames
	});
	k.setEngaged(true);
	k.setDepth(1);
	k.setLength(len);
	k.setRotate(rotate);
	k.setReverse(reverse);
	return k;
}

function sine(frames, freq = 440) {
	const l = new Float32Array(frames);
	const r = new Float32Array(frames);
	for (let i = 0; i < frames; i += 1) {
		l[i] = PEAK * Math.sin((2 * Math.PI * freq * i) / SR);
		r[i] = l[i] * 0.97;
	}
	return [l, r];
}

/** A ramp: every input frame is its own value, so a replay names the frame it reads. */
function ramp(frames) {
	const l = new Float32Array(frames);
	for (let i = 0; i < frames; i += 1) l[i] = ((i % 100_000) + 1) / 200_000;
	return [l, l.slice()];
}

function maxSlope(y, a, b) {
	let mx = 0;
	for (let i = a + 1; i < b && i < y.length; i += 1) mx = Math.max(mx, Math.abs(y[i] - y[i - 1]));
	return mx;
}

/** Render in `step`-frame blocks, calling `onBlock(kernel, framesRenderedSoFar)` after each. */
function render(kernel, inL, inR, { step = Q, onBlock } = {}) {
	const outL = new Float32Array(inL.length);
	const outR = new Float32Array(inL.length);
	for (let base = 0; base < inL.length; base += step) {
		const end = Math.min(base + step, inL.length);
		kernel.render(
			inL.subarray(base, end),
			inR.subarray(base, end),
			outL.subarray(base, end),
			outR.subarray(base, end)
		);
		onBlock?.(kernel, end);
	}
	return [outL, outR];
}

test('resync after 128 to 160 BPM records a 72000-frame bar and the replay wraps at it', () => {
	let beat = 60 / 128;
	// 1-beat chunk at rotate 7 reads beats 3.5 to 4.5, so its second half wraps to the bar start.
	const kernel = makeKernel({ beatSeconds: () => beat, len: '1', rotate: 7 });
	const total = 90_000 * 3 + 72_000 + 18_000 + Q;
	const [inL, inR] = ramp(total);
	let state = kernel.state;
	let recapture = -1;
	let replay = -1;
	const [outL] = render(kernel, inL, inR, {
		step: 1,
		onBlock: (k, frame) => {
			if (frame === 90_000 + Q) {
				beat = 60 / 160;
				k.resync();
			}
			if (k.state === state) return;
			if (state === 'playing' && k.state === 'capturing') recapture = frame - 1;
			if (recapture >= 0 && state === 'capturing' && k.state === 'playing') replay = frame;
			state = k.state;
		}
	});
	assert.ok(recapture > 0 && replay > 0, `resync re-captured (${recapture}, ${replay})`);
	assert.equal(kernel.bufferFrames, 72_000);
	assert.equal(replay - recapture, 72_000, 'the re-capture records exactly the new bar');
	// The replay's first frame is the one that completed the capture (replay - 1). The chunk
	// origin is beat 3.5 of 18000 frames (63000), so 12000 frames in it has crossed the bar
	// end and reads bar frame 3000: the re-captured input at recapture + 3000.
	const at = replay - 1 + 12_000;
	assert.equal(outL[at], inL[recapture + 3000]);
});

const CASES = [
	['1/8', 0],
	['1/4', 0],
	['1/4', 3],
	['1', 0],
	['1', 3]
];

for (const edgeXfadeFrames of [128, 256, 512]) {
	test(`chunk edges stay under the click veto with a ${edgeXfadeFrames}-frame crossfade`, () => {
		const beatFrames = (60 / 128) * SR;
		const bar = Math.round(4 * beatFrames);
		const worst = [];
		for (const [len, rotate] of CASES) {
			const lenF = mod.kernel.STUTTER_LENGTH_BEATS[len] * beatFrames;
			const [inL, inR] = sine(bar + Math.ceil(3 * lenF) + edgeXfadeFrames + Q);
			for (const reverse of [false, true]) {
				const kernel = makeKernel({
					beatSeconds: () => 60 / 128,
					len,
					rotate,
					reverse,
					edgeXfadeFrames
				});
				const [outL] = render(kernel, inL, inR);
				for (let c = 1; c <= 2; c += 1) {
					const edge = bar + Math.round(c * lenF);
					const a = edge - 64;
					const b = edge + edgeXfadeFrames + 64;
					const ratio = maxSlope(outL, a, b) / (maxSlope(inL, a, b) + 1e-12);
					worst.push([`${len} r${rotate}${reverse ? ' rev' : ''} c${c}`, ratio]);
				}
			}
		}
		const over = worst.filter(([, ratio]) => ratio > CLICK_MAX);
		assert.deepEqual(
			over.map(([name, ratio]) => `${name}: ${ratio.toFixed(2)}`),
			[],
			'every edge passes the 1.5 veto'
		);
	});
}
