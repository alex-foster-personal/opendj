// requirement: FXROLL-9793
// Release edges of the ROLL kernel that PR #10649's review found (#15579):
// [if] a second OFF during the release restarts the fade (output jumps back up, or off comes late) [then] broken
// [if] a division change while a re-ON is pending captures past a buffer sized for the old division (NaN) [then] broken
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const SR = 48000;
const BLOCK = 64;
const Q = 128;
const FLT_MIN = 1.1754943508222875e-38;
const BEAT_SEC = 60 / 128;

let mod;

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/roll-fx-kernel.ts');
});

function kernelAt(division) {
	const kernel = mod.createRollFxKernel({
		sampleRate: SR,
		deck: 'A',
		beatSeconds: () => BEAT_SEC,
		depth: 1,
		division
	});
	kernel.setEngaged(true);
	return kernel;
}

/** Render one block of `frames` from a fill function; returns [outL, outR]. */
function block(kernel, frames, fill) {
	const inL = new Float32Array(frames);
	const inR = new Float32Array(frames);
	for (let i = 0; i < frames; i += 1) {
		inL[i] = fill(i);
		inR[i] = fill(i) * 0.97;
	}
	const outL = new Float32Array(frames);
	const outR = new Float32Array(frames);
	kernel.render(inL, inR, outL, outR);
	return [outL, outR];
}

function peak(...channels) {
	let p = 0;
	for (const ch of channels) for (const v of ch) p = Math.max(p, Math.abs(v));
	return p;
}

/** Feed input until the kernel has captured its loop and plays it back. */
function untilPlaying(kernel, fill) {
	for (let n = 0; n < 10_000 && kernel.state !== 'playing'; n += 1) block(kernel, BLOCK, fill);
	assert.equal(kernel.state, 'playing');
}

test('a second OFF during the release keeps the fade: never louder, off within one crossfade', () => {
	const kernel = kernelAt(1 / 4);
	untilPlaying(kernel, () => 0.5); // a DC loop, so only the fade moves the level
	block(kernel, BLOCK, () => 0.5);
	const silence = () => 0;
	const xfade = mod.ROLL_FX_XFADE_FRAMES;
	kernel.setEngaged(false);
	const peaks = [peak(...block(kernel, BLOCK, silence))];
	kernel.setEngaged(false);
	for (let rendered = BLOCK; rendered < xfade; rendered += BLOCK) {
		peaks.push(peak(...block(kernel, BLOCK, silence)));
	}
	for (let i = 1; i < peaks.length; i += 1) {
		assert.ok(
			peaks[i] <= peaks[i - 1] + 1e-6,
			`block ${i} rose from ${peaks[i - 1]} to ${peaks[i]}`
		);
	}
	// One crossfade after the first OFF, the very next frame is dry and the kernel is off.
	const [nextL, nextR] = block(kernel, 1, silence);
	assert.equal(kernel.state, 'off', `still ${kernel.state} ${xfade} frames after the first OFF`);
	assert.deepEqual([nextL[0], nextR[0]], [0, 0]);
});

test('play, OFF, ON, then a division change renders 2000 clean blocks', () => {
	const kernel = kernelAt(1 / 4);
	let t = 0;
	const sine = () => 0.5 * Math.sin((2 * Math.PI * 440 * t++) / SR);
	untilPlaying(kernel, sine);
	kernel.setEngaged(false);
	kernel.setEngaged(true);
	kernel.setDivision(4);
	for (let n = 0; n < 2000; n += 1) {
		const [outL, outR] = block(kernel, Q, sine);
		for (const ch of [outL, outR]) {
			for (const v of ch) {
				assert.ok(!Number.isNaN(v), `NaN in block ${n}`);
				assert.ok(v === 0 || Math.abs(v) >= FLT_MIN, `subnormal ${v} in block ${n}`);
				assert.ok(Math.abs(v) <= 1, `sample ${v} over 1.0 in block ${n}`);
			}
		}
	}
});
