// requirement: BEATFX-15816
// [if] the unit runs LFO FILTER and gets a 1/3 triplet [then] the view shows triplet true, beats 1/3 and 167 ms at 120 BPM, [else stop].
// [if] an effect refuses a triplet division [then] applyBeatFxUnitCommand does not throw, the refusal names the effect and division, and beats keeps its value, [else stop].
// [if] a later command sends triplet false and beats 1 [then] the view goes back to triplet false and beats 1, [else stop].
import assert from 'node:assert/strict';
import { before, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let unit;

before(async () => {
	unit = await loadTypeScriptModule('tests/unit/fixtures/beat-fx-unit-entry.ts');
	// A stand-in effect whose division check refuses 1/3, registered in the registry the unit reads.
	unit.fx.registerBeatFxEffect({
		name: 'duple_only_stand_in',
		levelLaw: 'balance',
		builtOnMain: true,
		usesDivision: true,
		assertDivisionAllowed: (beats) => {
			if (beats === 1 / 3) throw new RangeError(`beats ${beats} is not a duple division`);
		},
		createHost: () => new unit.fx.RecordingKernelHost('duple_only_stand_in')
	});
});

beforeEach(() => {
	Object.assign(unit.live.beatFxUnit, {
		effect: 'echo',
		beats: 1,
		triplet: false,
		time_ms: null,
		tempo_bpm: 120,
		refusal: null,
		host: null
	});
});

test('LFO FILTER holds a 1/3 triplet division and times it at 120 BPM', () => {
	unit.live.applyBeatFx({ effect: 'filter' });
	unit.live.applyBeatFx({ triplet: true, beats: 1 / 3 });
	const view = unit.live.beatFxView();
	assert.equal(view.triplet, true);
	assert.equal(view.beats, 1 / 3);
	assert.equal(Math.round(view.timing.effective_ms), 167);
	assert.equal(view.refusal, null);
});

test('an effect that refuses the triplet names it and the division and keeps its beats', () => {
	Object.assign(unit.live.beatFxUnit, { effect: 'duple_only_stand_in', beats: 2 });
	assert.doesNotThrow(() => unit.live.applyBeatFx({ triplet: true, beats: 1 / 3 }));
	const view = unit.live.beatFxView();
	assert.match(view.refusal, /duple_only_stand_in/);
	assert.match(view.refusal, /0\.333/);
	assert.equal(view.beats, 2);
	assert.equal(view.triplet, false);
});

test('a duple command after a triplet puts the unit back on triplet false, beats 1', () => {
	unit.live.applyBeatFx({ effect: 'filter' });
	unit.live.applyBeatFx({ triplet: true, beats: 1 / 3 });
	unit.live.applyBeatFx({ triplet: false, beats: 1 });
	const view = unit.live.beatFxView();
	assert.equal(view.triplet, false);
	assert.equal(view.beats, 1);
	assert.equal(view.timing.effective_ms, 500);
});
