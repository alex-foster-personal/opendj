import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/playlist-arc.ts');
});

const rowsOf = (bpms) => bpms.map((bpm) => ({ bpm, energy: 5 }));
const pointsOf = (run) => run.split(' ').map((p) => p.split(',').map(Number));

test('tempoDrift reports 25 percent from position 0 on a staircase whose steps are each under 6 percent', () => {
	const bpms = [120, 125, 130, 136, 142, 150];
	for (let i = 1; i < bpms.length; i++) {
		assert.ok(((bpms[i] - bpms[i - 1]) / bpms[i - 1]) * 100 < 6);
	}
	assert.deepEqual(mod.tempoDrift(rowsOf(bpms)), { percent: 25, startIndex: 0, endIndex: 5 });
});

test('tempoDrift picks the window with the largest drift', () => {
	const drift = mod.tempoDrift(rowsOf([120, 120, 100, 104, 108, 112, 116, 130]));
	assert.equal(drift.startIndex, 2);
	assert.equal(drift.endIndex, 7);
	assert.equal(drift.percent, 30);
});

test('tempoDrift reports a downward drift as a negative percent', () => {
	assert.equal(mod.tempoDrift(rowsOf([150, 145, 140, 135, 128, 120])).percent, -20);
});

test('tempoDrift with fewer than 6 rows uses the edges available', () => {
	const drift = mod.tempoDrift(rowsOf([120, 126, 132]));
	assert.equal(drift.startIndex, 0);
	assert.equal(drift.endIndex, 2);
	assert.ok(Math.abs(drift.percent - 10) < 1e-9);
});

test('tempoDrift returns null for an empty list and a single row', () => {
	assert.equal(mod.tempoDrift([]), null);
	assert.equal(mod.tempoDrift(rowsOf([120])), null);
});

test('tempoDrift skips windows with a null endpoint bpm and is null when all are skipped', () => {
	const drift = mod.tempoDrift(rowsOf([null, 120, 122, 124, 126, 128, 132]));
	assert.equal(drift.startIndex, 1);
	assert.equal(mod.tempoDrift(rowsOf([null, 120, 125, null])), null);
});

test('tempoDrift throws RangeError for a non positive integer window', () => {
	assert.throws(() => mod.tempoDrift(rowsOf([120, 130]), 0), RangeError);
	assert.throws(() => mod.tempoDrift(rowsOf([120, 130]), 1.5), RangeError);
});

test('playlistArcSeries keeps a missing energy as null and target only when present', () => {
	const series = mod.playlistArcSeries([
		{ bpm: 120, energy: 4 },
		{ bpm: 124, energy: null },
		{ bpm: null, energy: 6 }
	]);
	assert.deepEqual(series.energy, [4, null, 6]);
	assert.deepEqual(series.bpm, [120, 124, null]);
	assert.equal(series.target, null);
	const withTarget = mod.playlistArcSeries([
		{ bpm: 120, energy: 4, target_energy: 5 },
		{ bpm: 124, energy: 5 }
	]);
	assert.deepEqual(withTarget.target, [5, null]);
});

test('playlistArcSeries of an empty list is empty with no target', () => {
	assert.deepEqual(mod.playlistArcSeries([]), { energy: [], bpm: [], target: null });
});

test('arcPolyline returns two separate runs instead of drawing through a null', () => {
	const runs = mod.arcPolyline([4, 5, null, 7, 8], 400, 100);
	assert.equal(runs.length, 2);
	const first = pointsOf(runs[0]);
	const second = pointsOf(runs[1]);
	assert.equal(first.length, 2);
	assert.equal(first[0][0], 0);
	assert.equal(second.at(-1)[0], 400);
	for (const run of [first, second]) {
		assert.ok(run.every(([x]) => x !== 200));
	}
});

test('arcPolyline puts higher values higher, flat series mid-height, and empties to no runs', () => {
	const [run] = mod.arcPolyline([1, 9], 100, 50);
	const [[, yLow], [, yHigh]] = pointsOf(run);
	assert.ok(yHigh < yLow);
	assert.ok(pointsOf(mod.arcPolyline([3, 3, 3], 100, 50)[0]).every(([, y]) => y === 25));
	assert.deepEqual(mod.arcPolyline([7], 100, 50), ['50,25']);
	assert.deepEqual(mod.arcPolyline([null, null], 100, 50), []);
	assert.deepEqual(mod.arcPolyline([], 100, 50), []);
});

test('arcPolyline maps an explicit domain to the full height', () => {
	const [run] = mod.arcPolyline([10, 1], 100, 80, { min: 1, max: 10 });
	assert.deepEqual(pointsOf(run), [
		[0, 0],
		[100, 80]
	]);
});

test('arcPolyline throws RangeError on a zero width and an inverted domain', () => {
	assert.throws(() => mod.arcPolyline([1, 2], 0, 50), RangeError);
	assert.throws(() => mod.arcPolyline([1, 2], 100, 50, { min: 5, max: 1 }), RangeError);
});
