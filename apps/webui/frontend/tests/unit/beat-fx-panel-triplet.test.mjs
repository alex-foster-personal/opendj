// requirement: BEATFX-16676
// Triplet panel controls through the real helpers, parser and shared dispatcher (issue #15643).
import assert from 'node:assert/strict';
import { after, before, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;
let uninstall;

function send(command) {
	return m.panel.runBeatFxPanelCommand(m.runPerformanceCommandFromUi, command);
}

function view(beats, triplet = false) {
	return { ...m.beatFxView(), beats, triplet };
}

before(async () => {
	m = await loadTypeScriptModule('tests/unit/fixtures/beat-fx-panel-entry.ts', {
		viteApiBase: 'http://127.0.0.1:9'
	});
	globalThis.window = {};
	uninstall = m.installPerformanceBrowserIpc();
});

beforeEach(async () => {
	m.buildFlags.flags = [{ flag_id: 'fx.beat_rack', enabled: true }];
	assert.equal(
		await send({ type: 'beat_fx', effect: 'filter', beats: 1, triplet: false, enabled: false }),
		null
	);
});

after(() => {
	uninstall?.();
	delete globalThis.window;
});

test('exact triplet fractions and every unchanged duple label', () => {
	// [if] divisions are labelled [then] exact fractions appear, [else stop].
	assert.deepEqual(m.BEAT_FX_TRIPLET_BEATS.map(m.panel.beatFxDivisionLabel), [
		'1/12',
		'1/6',
		'1/3',
		'2/3',
		'4/3',
		'8/3',
		'4'
	]);
	assert.deepEqual(m.BEAT_FX_BEATS.map(m.panel.beatFxDivisionLabel), [
		'1/16',
		'1/8',
		'1/4',
		'1/2',
		'3/4',
		'1',
		'2',
		'4',
		'8',
		'16'
	]);
	assert.equal(m.panel.beatFxDivisionLabel(null), '');
});

test('toggle chooses the nearest destination division, shorter on floating-point ties', () => {
	// [if] TRIPLET is toggled [then] nearest beats and the new mode travel together, [else stop].
	for (const [beats, triplet, expected] of [
		[1 / 16, false, 1 / 12],
		[1 / 12, true, 1 / 16],
		[1 / 2, false, 1 / 3],
		[3 / 4, false, 2 / 3],
		[2 / 3, true, 3 / 4],
		[16, false, 4],
		[4, false, 4],
		[4, true, 4],
		[8 / 3, true, 2]
	]) {
		const command = m.panel.beatFxTripletCommand(view(beats, triplet));
		assert.deepEqual(command, { type: 'beat_fx', triplet: !triplet, beats: expected });
		assert.deepEqual(m.parseBeatFxCommand(command), command);
	}
});

test('steps traverse only the active list and stop at both endpoints', () => {
	// [if] BEAT is stepped [then] the active set and both bounds are respected, [else stop].
	for (const [triplet, divisions] of [
		[false, m.BEAT_FX_BEATS],
		[true, m.BEAT_FX_TRIPLET_BEATS]
	]) {
		for (const [index, beats] of divisions.entries()) {
			for (const direction of [-1, 1]) {
				const next = divisions[index + direction];
				const command = m.panel.beatFxBeatStepCommand(view(beats, triplet), direction);
				assert.deepEqual(
					command,
					next === undefined ? null : { type: 'beat_fx', triplet, beats: next }
				);
				if (command) assert.deepEqual(m.parseBeatFxCommand(command), command);
			}
		}
	}
});

test('divisionless effects do nothing and invalid active-set divisions fail explicitly', () => {
	// [if] a division is absent or invalid [then] commands no-op or fail explicitly, [else stop].
	for (const triplet of [false, true]) {
		assert.equal(m.panel.beatFxTripletCommand(view(null, triplet)), null);
		for (const direction of [-1, 1]) {
			assert.equal(m.panel.beatFxBeatStepCommand(view(null, triplet), direction), null);
			assert.throws(
				() => m.panel.beatFxBeatStepCommand(view(triplet ? 1 : 1 / 3, triplet), direction),
				RangeError
			);
		}
	}
});

test('helper commands toggle, step and reverse through the real dispatcher and readback', async () => {
	// [if] panel commands run [then] acknowledged mode and beats match the command, [else stop].
	assert.equal(await send({ type: 'beat_fx', beats: 1 / 16, triplet: false }), null);
	const toggle = m.panel.beatFxTripletCommand(m.beatFxView());
	assert.equal(await send(toggle), null);
	assert.equal(m.beatFxView().triplet, true);
	assert.equal(m.beatFxView().beats, 1 / 12);
	assert.equal(await send(m.panel.beatFxTripletCommand(m.beatFxView())), null);
	assert.equal(m.beatFxView().triplet, false);
	assert.equal(m.beatFxView().beats, 1 / 16);

	assert.equal(await send({ type: 'beat_fx', beats: 1 / 2, triplet: false }), null);
	assert.equal(await send(m.panel.beatFxTripletCommand(m.beatFxView())), null);
	assert.equal(m.beatFxView().beats, 1 / 3);
	assert.equal(await send({ type: 'beat_fx', beats: 8 / 3, triplet: true }), null);
	assert.equal(await send(m.panel.beatFxBeatStepCommand(m.beatFxView(), 1)), null);
	assert.equal(m.beatFxView().triplet, true);
	assert.equal(m.beatFxView().beats, 4);
	assert.equal(m.panel.beatFxBeatStepCommand(m.beatFxView(), 1), null);
});

test('refused toggle preserves the acknowledged mode and exposes its reason', async () => {
	// [if] a toggle is refused [then] its reason is shown and mode stays acknowledged, [else stop].
	const before = m.beatFxView();
	m.buildFlags.flags = [{ flag_id: 'fx.beat_rack', enabled: false }];
	assert.equal(await send(m.panel.beatFxTripletCommand(before)), 'fx.beat_rack is off');
	m.buildFlags.flags = [{ flag_id: 'fx.beat_rack', enabled: true }];
	assert.deepEqual(m.beatFxView(), before);
});
