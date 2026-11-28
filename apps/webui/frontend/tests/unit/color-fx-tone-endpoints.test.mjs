// #15219: opt-in override of the color FX tone send end points
// (colorFxTargets' fourth argument, ColorFxGraphOptions.darkHzFar / brightHzFar).
//
// Regression lines:
//   if colorFxTargets with no override moves darkHz or brightHz on any effect or knob value then broken
//   if darkHzFar 500 / brightHzFar 3600 do not land exactly at a full dark / bright turn then broken
//   if driveColorChannel does not hand the graph options' end points to the tone filters then broken

import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { FakeAudioContext } from './fixtures/fake-web-audio.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let fx;
let graph;

before(async () => {
	fx = await loadTypeScriptModule('src/lib/rb/color-fx.ts');
	graph = await loadTypeScriptModule('src/lib/rb/color-fx-graph.ts');
});

const EFFECTS = ['filter', 'space', 'echo', 'crush'];
const SWEEP = Array.from({ length: 21 }, (_, i) => i / 20);

/** The shipped sweep, written out from the constants: near * (far / near) ** amount. */
function shipped(value) {
	const travel = fx.colorFxTravel(value);
	const amount = Math.abs(travel);
	const dark = travel < 0 ? amount : 0;
	const bright = travel > 0 ? amount : 0;
	return {
		darkHz: fx.DARK_HZ_NEAR * (fx.DARK_HZ_FAR / fx.DARK_HZ_NEAR) ** dark,
		brightHz: fx.BRIGHT_HZ_NEAR * (fx.BRIGHT_HZ_FAR / fx.BRIGHT_HZ_NEAR) ** bright
	};
}

test('with no override the tone end points are the shipped ones on every effect', () => {
	assert.equal(fx.DARK_HZ_FAR, 700);
	assert.equal(fx.BRIGHT_HZ_FAR, 2400);
	for (const effect of EFFECTS) {
		for (const value of SWEEP) {
			const plain = fx.colorFxTargets(effect, value, true);
			const empty = fx.colorFxTargets(effect, value, true, {});
			const want = shipped(value);
			assert.ok(Math.abs(plain.darkHz - want.darkHz) < 1e-9, `${effect} ${value} darkHz`);
			assert.ok(Math.abs(plain.brightHz - want.brightHz) < 1e-9, `${effect} ${value} brightHz`);
			assert.deepEqual(empty, plain, `${effect} ${value}: an empty override changes nothing`);
		}
	}
});

test('a full turn lands exactly on an overridden end point', () => {
	for (const effect of EFFECTS) {
		assert.equal(fx.colorFxTargets(effect, 0, true, { darkHzFar: 500 }).darkHz, 500);
		assert.equal(fx.colorFxTargets(effect, 1, true, { brightHzFar: 3600 }).brightHz, 3600);
		// The other side keeps its shipped end point.
		assert.equal(fx.colorFxTargets(effect, 1, true, { darkHzFar: 500 }).brightHz, fx.BRIGHT_HZ_FAR);
	}
	assert.throws(() => fx.colorFxTargets('echo', 0, true, { darkHzFar: 0 }), /darkHzFar/);
});

function channelRuntime(ctx) {
	const gain = () => ctx.createGain();
	return {
		nodes: {
			colorBus: gain(),
			cue: gain(),
			fader: gain(),
			filterLp: ctx.createBiquadFilter(),
			filterHp: ctx.createBiquadFilter(),
			filterDry: gain(),
			filterLpWet: gain(),
			filterHpWet: gain()
		},
		graph: null,
		crush: null,
		spaceQuietSince: null
	};
}

test('a graph built with the options drives its tone filters to the overridden end points', () => {
	const ctx = new FakeAudioContext();
	const rt = channelRuntime(ctx);
	const settings = { effect: 'echo', echo_beats: 0.5 };
	const options = { darkHzFar: 500, brightHzFar: 3600 };
	graph.driveColorChannel(rt, settings, 124, 1, 0.5, options);
	assert.ok(rt.graph !== null, 'ECHO spliced the color FX graph');
	assert.equal(rt.graph.toneBright.frequency.value, 3600);
	graph.driveColorChannel(rt, settings, 124, 0, 0.5, options);
	assert.equal(rt.graph.toneDark.frequency.value, 500);
	// Control: the same graph without the options goes back to the shipped stop.
	graph.driveColorChannel(rt, settings, 124, 0, 0.5);
	assert.equal(rt.graph.toneDark.frequency.value, fx.DARK_HZ_FAR);
});
