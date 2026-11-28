// requirement: VARIANT-15581b
// [if] every echo variant sits at its default [then] feedback 0.55, loop 180 Hz / 3000 Hz, 3/4 beat and a 120 ms tape glide are today's values, [else stop]
// [if] a feedback or loop tone voicing changes while the color ECHO rings [then] it goes through setFeedback and the loop filters on the 10 ms ramp and the delay line is untouched, [else stop]
// [if] the default division voicing changes [then] it applies on the next ECHO engage, never to a ringing ECHO or a picked division, [else stop]
// [if] the tape glide voicing changes outside TAPE [then] no node value changes and the variant reads inactive, [else stop]
// [if] setFeedback gets a value outside [0, 0.95] [then] it still throws, [else stop]
import assert from 'node:assert/strict';
import { after, before, beforeEach, describe, test } from 'node:test';

import { deckOneNodes, fakeContext } from './color-fx-variant-fakes.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let graph;
let echoVariants;
let kernel;
let live;
let channel;
let prefs;

const FEEDBACK = 'variant_echo_feedback';
const DIVISION = 'variant_echo_default_division';
const TONE = 'variant_echo_loop_tone';
const GLIDE = 'variant_echo_tape_glide';
const IDS = [FEEDBACK, DIVISION, TONE, GLIDE];
const DEFAULTS = {
	[FEEDBACK]: 'reference',
	[DIVISION]: 'dotted',
	[TONE]: 'reference',
	[GLIDE]: 'reference'
};

function resetVariants() {
	for (const id of IDS) prefs.setVariant(id, DEFAULTS[id]);
}

function buildKernel(ctx, mode = 'echo') {
	return kernel.buildEchoKernel(ctx, {
		mode,
		maxDelaySec: 2,
		feedback: 0.55,
		loopHpHz: 180,
		loopLpHz: 3000
	});
}

before(async () => {
	({ graph, echoVariants, kernel, live, channel, prefs } = await loadTypeScriptModule(
		'tests/unit/fixtures/color-fx-variants-entry.ts',
		{ viteApiBase: 'http://127.0.0.1:9' }
	));
});

after(() => {
	resetVariants();
	live._resetColorFxForTests();
});

describe('echo variant defs', () => {
	test('the defaults are today', () => {
		const v = graph.colorFxVoicing((id) => DEFAULTS[id] ?? 'reference');
		assert.equal(v.echoFeedback, graph.ECHO_FEEDBACK);
		assert.equal(v.echoLoopHpHz, graph.ECHO_LOOP_HP_HZ);
		assert.equal(v.echoLoopLpHz, graph.ECHO_LOOP_LP_HZ);
		assert.equal(v.echoDefaultBeats, 0.75);
		assert.equal(v.echoTapeGlideSec, kernel.ECHO_TAPE_GLIDE_SEC);
		for (const def of [
			echoVariants.ECHO_FEEDBACK_VARIANT,
			echoVariants.ECHO_DEFAULT_DIVISION_VARIANT,
			echoVariants.ECHO_LOOP_TONE_VARIANT,
			echoVariants.ECHO_TAPE_GLIDE_VARIANT
		]) {
			assert.equal(def.defaultValue, DEFAULTS[def.id], def.id);
			assert.equal(def.devOnly, true, `${def.id} is developer-only`);
		}
	});

	test('every voicing names its kernel values', () => {
		const pick = (id, value) =>
			graph.colorFxVoicing((x) => (x === id ? value : (DEFAULTS[x] ?? 'reference')));
		for (const [value, fb] of [
			['tight', 0.45],
			['reference', 0.55],
			['long', 0.7]
		]) {
			assert.equal(pick(FEEDBACK, value).echoFeedback, fb, value);
		}
		for (const [value, beats] of [
			['half', 0.5],
			['dotted', 0.75]
		]) {
			assert.equal(pick(DIVISION, value).echoDefaultBeats, beats, value);
		}
		for (const [value, hp, lp] of [
			['dark', 120, 2000],
			['reference', 180, 3000],
			['bright', 250, 4500]
		]) {
			const v = pick(TONE, value);
			assert.deepEqual([v.echoLoopHpHz, v.echoLoopLpHz], [hp, lp], value);
		}
		for (const [value, sec] of [
			['short', 0.08],
			['reference', 0.12],
			['long', 0.25],
			['crossfade', null]
		]) {
			assert.equal(pick(GLIDE, value).echoTapeGlideSec, sec, value);
		}
	});
});

describe('echo kernel voicing setters', () => {
	test('setLoopTone ramps both corners over ECHO_GATE_RAMP_SEC and refuses a non-positive corner', () => {
		const ctx = fakeContext();
		const k = buildKernel(ctx);
		k.setLoopTone(250, 4500, 10);
		assert.deepEqual(k.loopHp.frequency.last(), ['linear', 250, 10 + kernel.ECHO_GATE_RAMP_SEC]);
		assert.deepEqual(k.loopLp.frequency.last(), ['linear', 4500, 10 + kernel.ECHO_GATE_RAMP_SEC]);
		assert.throws(() => k.setLoopTone(0, 3000, 10), RangeError);
		assert.throws(() => k.setLoopTone(180, Number.NaN, 10), RangeError);
	});

	test('setFeedback still refuses values outside [0, 0.95] for every voicing', () => {
		const k = buildKernel(fakeContext());
		for (const fb of [0.45, 0.55, 0.7]) k.setFeedback(fb, 10);
		assert.throws(() => k.setFeedback(0.96, 10), RangeError);
		assert.throws(() => k.setFeedback(-0.01, 10), RangeError);
	});

	test('a tape glide change moves no node value; in TAPE the next retune uses it, or crossfades on null', () => {
		const ctx = fakeContext();
		const k = buildKernel(ctx, 'tape');
		k.setTime(0.3, 10);
		const before = ctx.created.map((n) =>
			JSON.stringify(
				Object.values(n)
					.filter((p) => p && p.events)
					.map((p) => p.events)
			)
		);
		k.setTapeGlide(0.25);
		const afterSet = ctx.created.map((n) =>
			JSON.stringify(
				Object.values(n)
					.filter((p) => p && p.events)
					.map((p) => p.events)
			)
		);
		assert.deepEqual(afterSet, before, 'no node value changed');
		assert.equal(k.tapeGlideActive(), true);
		k.setTime(0.4, 11);
		const glide = k.lines.flatMap((l) => l.delayTime.events).filter((e) => e[0] === 'target');
		assert.deepEqual(glide[glide.length - 1], ['target', 0.4, 11, 0.25]);
		k.setTapeGlide(null);
		const targetsBefore = k.lines
			.flatMap((l) => l.delayTime.events)
			.filter((e) => e[0] === 'target').length;
		k.setTime(0.5, 12);
		const targetsAfter = k.lines
			.flatMap((l) => l.delayTime.events)
			.filter((e) => e[0] === 'target').length;
		assert.equal(targetsAfter, targetsBefore, 'crossfade: no new glide');
		assert.throws(() => k.setTapeGlide(0), RangeError);
	});

	test('outside TAPE the tape glide is inactive', () => {
		const k = buildKernel(fakeContext(), 'echo');
		assert.equal(k.tapeGlideActive(), false);
	});
});

describe('live color ECHO voicing change', () => {
	let ctx;
	let nodes;

	beforeEach(() => {
		resetVariants();
		live._resetColorFxForTests();
		ctx = fakeContext();
		nodes = deckOneNodes(channel, ctx);
	});

	function engageEcho() {
		live.applyColorFxSettings({ type: 'color_fx', deck: 1, effect: 'echo' });
		live.applyColorKnob(1, nodes, 0.9);
		return live._colorFxGraphForTests(1);
	}

	test('feedback and loop tone ramp in place while the echo rings; the delay line is untouched', () => {
		const g = engageEcho();
		const built = ctx.created.length;
		const lineEvents = JSON.stringify(g.echo.lines.map((l) => l.delayTime.events));
		prefs.setVariant(FEEDBACK, 'long');
		assert.deepEqual(g.echo.feedback.gain.last(), [
			'linear',
			0.7,
			ctx.currentTime + kernel.ECHO_GATE_RAMP_SEC
		]);
		prefs.setVariant(TONE, 'dark');
		assert.deepEqual(g.echo.loopHp.frequency.last(), [
			'linear',
			120,
			ctx.currentTime + kernel.ECHO_GATE_RAMP_SEC
		]);
		assert.deepEqual(g.echo.loopLp.frequency.last(), [
			'linear',
			2000,
			ctx.currentTime + kernel.ECHO_GATE_RAMP_SEC
		]);
		assert.equal(ctx.created.length, built, 'no node built');
		assert.equal(
			JSON.stringify(g.echo.lines.map((l) => l.delayTime.events)),
			lineEvents,
			'repeat timing unchanged'
		);
	});

	test('a graph spliced after a change starts at the voicing', () => {
		prefs.setVariant(FEEDBACK, 'tight');
		prefs.setVariant(TONE, 'bright');
		const g = engageEcho();
		assert.equal(g.echo.loopHp.frequency.value, 250);
		assert.equal(g.echo.loopLp.frequency.value, 4500);
		assert.equal(g.echo.feedback.gain.landing(), 0.45);
	});

	test('the default division applies on the next engage, never mid-echo or over a picked division', () => {
		engageEcho();
		assert.equal(live.colorFxView()[1].echo_beats, 0.75);
		prefs.setVariant(DIVISION, 'half');
		assert.equal(live.colorFxView()[1].echo_beats, 0.75, 'a ringing ECHO keeps its division');
		live.applyColorFxSettings({ type: 'color_fx', deck: 1, effect: 'filter' });
		live.applyColorFxSettings({ type: 'color_fx', deck: 1, effect: 'echo' });
		assert.equal(live.colorFxView()[1].echo_beats, 0.5, 'next engage');
		live.applyColorFxSettings({ type: 'color_fx', deck: 1, echo_beats: 1 });
		live.applyColorFxSettings({ type: 'color_fx', deck: 1, effect: 'filter' });
		live.applyColorFxSettings({ type: 'color_fx', deck: 1, effect: 'echo' });
		assert.equal(live.colorFxView()[1].echo_beats, 1, 'a picked division stands');
	});

	test('a tape glide change on color ECHO changes no node value and reads inactive', () => {
		const g = engageEcho();
		const snapshot = () =>
			JSON.stringify(
				ctx.created.map((n) =>
					Object.values(n)
						.filter((p) => p && p.events)
						.map((p) => p.events)
				)
			);
		const before = snapshot();
		prefs.setVariant(GLIDE, 'long');
		assert.equal(snapshot(), before);
		assert.equal(graph.colorFxVariantActive(g, GLIDE), false);
		assert.equal(graph.colorFxVariantActive(g, FEEDBACK), true);
		assert.equal(graph.colorFxVariantActive(null, GLIDE), false);
	});
});
