// requirement: WEBUI-16160
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const wave = await loadTypeScriptModule('src/lib/components/sets/waveform-peaks.ts');

test('if the segment waveform peaks are not the max level per bucket then broken', () => {
	const samples = new Float32Array([0.1, -0.5, 0.2, 0.9, -0.3, 0.0, 0.4, -0.8]);
	assert.deepEqual(
		wave.computePeaks(samples, 4).map((v) => Number(v.toFixed(2))),
		[0.5, 0.9, 0.3, 0.8]
	);
	assert.deepEqual(wave.computePeaks(new Float32Array(), 3), [0, 0, 0]);
	assert.throws(() => wave.computePeaks(samples, 0), /positive integer/);
});

test('if a click on the waveform does not seek to the matching time (clamped) then broken', () => {
	assert.equal(wave.seekTimeForClick(50, 200, 120), 30);
	assert.equal(wave.seekTimeForClick(-10, 200, 120), 0);
	assert.equal(wave.seekTimeForClick(500, 200, 120), 120);
	assert.equal(wave.seekTimeForClick(50, 200, Number.NaN), 0);
});

test('if the readout clock is not m:ss then broken', () => {
	assert.equal(wave.formatClock(0), '0:00');
	assert.equal(wave.formatClock(75.9), '1:15');
	assert.equal(wave.formatClock(Number.NaN), '0:00');
});

test('if Dedup shows the raw "proposal rationale: audio_hash" instead of plain words then broken', async () => {
	const dedup = await loadTypeScriptModule('src/routes/dedup/dedup-api.ts');
	assert.equal(dedup.dedupRationaleLabel('audio_hash'), 'Same audio');
	assert.equal(dedup.dedupRationaleLabel('bitrate=320'), 'Kept for bitrate 320');
	assert.equal(dedup.dedupRationaleLabel('title_artist'), 'Matched by title artist');
});
