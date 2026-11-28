// requirement: VARIANT-15581
// [if] both color-knob variants sit at Reference [then] the return gains and the send end points equal today's constants, [else stop]
// [if] a wet-return voicing is picked [then] the ECHO and SPACE return gains are 0.6, 0.8 or 1.0, [else stop]
// [if] a send-tone voicing is picked [then] the dark and bright far end points are (1000, 1600), (700, 2400) or (500, 3600) Hz, [else stop]
// [if] a voicing changes while SPACE is engaged [then] the return and the send filters ramp over COLOR_FX_RAMP_SEC, no node is built and the dry path keeps its value, [else stop]
// [if] a voicing changes [then] the variant is read once through onVariantChange, never per drive, [else stop]
import assert from 'node:assert/strict';
import { after, before, beforeEach, describe, test } from 'node:test';

import { deckOneNodes, fakeContext } from './color-fx-variant-fakes.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let pure;
let graph;
let variants;
let live;
let channel;
let prefs;

const WET = 'variant_colorfx_wet_return';
const TONE = 'variant_colorfx_send_tone';

before(async () => {
	({ pure, graph, variants, live, channel, prefs } = await loadTypeScriptModule(
		'tests/unit/fixtures/color-fx-variants-entry.ts',
		{ viteApiBase: 'http://127.0.0.1:9' }
	));
});

after(() => {
	prefs.setVariant(WET, 'reference');
	prefs.setVariant(TONE, 'reference');
	live._resetColorFxForTests();
});

describe('color-knob variant defs', () => {
	test('the two rows default to Reference, which is today', () => {
		assert.equal(variants.COLORFX_WET_RETURN_VARIANT.id, WET);
		assert.equal(variants.COLORFX_SEND_TONE_VARIANT.id, TONE);
		assert.equal(variants.COLORFX_WET_RETURN_VARIANT.defaultValue, 'reference');
		assert.equal(variants.COLORFX_SEND_TONE_VARIANT.defaultValue, 'reference');
		const { echoWet, spaceWet, darkHzFar, brightHzFar } = graph.colorFxVoicing(() => 'reference');
		assert.deepEqual(
			{ echoWet, spaceWet, darkHzFar, brightHzFar },
			{
				echoWet: graph.ECHO_WET_GAIN,
				spaceWet: graph.SPACE_WET_GAIN,
				darkHzFar: pure.DARK_HZ_FAR,
				brightHzFar: pure.BRIGHT_HZ_FAR
			}
		);
	});

	test('each wet-return voicing sets both returns', () => {
		for (const [value, gain] of [
			['soft', 0.6],
			['reference', 0.8],
			['full', 1.0]
		]) {
			const v = graph.colorFxVoicing((id) => (id === WET ? value : 'reference'));
			assert.equal(v.echoWet, gain, value);
			assert.equal(v.spaceWet, gain, value);
		}
	});

	test('each send-tone voicing sets the far end points the knob sweeps to', () => {
		const cases = [
			['narrow', 1000, 1600],
			['reference', 700, 2400],
			['wide', 500, 3600]
		];
		for (const [value, dark, bright] of cases) {
			const v = graph.colorFxVoicing((id) => (id === TONE ? value : 'reference'));
			assert.equal(v.darkHzFar, dark, value);
			assert.equal(v.brightHzFar, bright, value);
			assert.ok(
				Math.abs(pure.colorFxTargets('space', 0, false, v).darkHz - dark) < 1e-6,
				`${value} dark end`
			);
			assert.ok(
				Math.abs(pure.colorFxTargets('space', 1, false, v).brightHz - bright) < 1e-6,
				`${value} bright end`
			);
		}
	});

	test('no override keeps the shipped end points exactly', () => {
		for (const value of [0, 0.2, 0.5, 0.8, 1]) {
			assert.deepEqual(
				pure.colorFxTargets('echo', value, true, {}),
				pure.colorFxTargets('echo', value, true)
			);
		}
		assert.ok(Math.abs(pure.colorFxTargets('space', 0, false).darkHz - pure.DARK_HZ_FAR) < 1e-6);
	});

	test('a built graph starts at the voicing return gains', () => {
		const ctx = fakeContext();
		const g = graph.buildColorFxGraph(ctx, ctx.createGain(), [ctx.createGain()], {
			echoWet: 0.6,
			spaceWet: 0.6
		});
		assert.equal(g.echoReturn.gain.value, 0.6);
		assert.equal(g.spaceReturn.gain.value, 0.6);
	});
});

describe('live voicing change', () => {
	let ctx;
	let nodes;

	beforeEach(() => {
		prefs.setVariant(WET, 'reference');
		prefs.setVariant(TONE, 'reference');
		live._resetColorFxForTests();
		ctx = fakeContext();
		nodes = deckOneNodes(channel, ctx);
	});

	test("at Reference the spliced graph carries today's gains and end points", () => {
		live.applyColorFxSettings({ type: 'color_fx', deck: 1, effect: 'space' });
		live.applyColorKnob(1, nodes, 1);
		const g = live._colorFxGraphForTests(1);
		assert.equal(g.spaceReturn.gain.value, graph.SPACE_WET_GAIN);
		assert.equal(g.echoReturn.gain.value, graph.ECHO_WET_GAIN);
		assert.ok(Math.abs(g.toneBright.frequency.landing() - pure.BRIGHT_HZ_FAR) < 1e-6);
	});

	test('a wet-return change ramps both returns and builds nothing', () => {
		live.applyColorFxSettings({ type: 'color_fx', deck: 1, effect: 'space' });
		live.applyColorKnob(1, nodes, 0.9);
		const g = live._colorFxGraphForTests(1);
		const built = ctx.created.length;
		const dryBefore = nodes.filterDry.gain.landing();
		prefs.setVariant(WET, 'full');
		assert.deepEqual(g.spaceReturn.gain.last(), [
			'target',
			1,
			ctx.currentTime,
			graph.COLOR_FX_RAMP_SEC
		]);
		assert.deepEqual(g.echoReturn.gain.last(), [
			'target',
			1,
			ctx.currentTime,
			graph.COLOR_FX_RAMP_SEC
		]);
		assert.equal(ctx.created.length, built, 'no node built');
		assert.ok(live._colorFxGraphForTests(1) === g, 'same graph');
		assert.equal(nodes.filterDry.gain.landing(), dryBefore, 'dry path unchanged');
		prefs.setVariant(WET, 'soft');
		assert.equal(g.spaceReturn.gain.landing(), 0.6);
	});

	test('a send-tone change ramps the engaged side to the new end point', () => {
		live.applyColorFxSettings({ type: 'color_fx', deck: 1, effect: 'space' });
		live.applyColorKnob(1, nodes, 1);
		const g = live._colorFxGraphForTests(1);
		const built = ctx.created.length;
		prefs.setVariant(TONE, 'wide');
		const last = g.toneBright.frequency.last();
		assert.equal(last[0], 'target');
		assert.ok(Math.abs(last[1] - 3600) < 1e-6, `bright end ${last[1]}`);
		assert.equal(last[3], graph.COLOR_FX_RAMP_SEC);
		assert.equal(ctx.created.length, built, 'no node built');
		live.applyColorKnob(1, nodes, 0);
		assert.ok(
			Math.abs(g.toneDark.frequency.landing() - 500) < 1e-6,
			'dark end follows on the next turn'
		);
	});

	test('the variant is read once at splice and then only through onVariantChange', () => {
		const reads = [];
		graph.colorFxVoicing((id) => {
			reads.push(id);
			return prefs.readVariant(id);
		});
		assert.ok(reads.includes(WET) && reads.includes(TONE));
		assert.deepEqual(reads, [...new Set(reads)], 'one read per variant');
		const seen = [];
		const off = graph.bindColorFxVoicing((patch) => seen.push(patch));
		prefs.setVariant(WET, 'soft');
		prefs.setVariant(WET, 'soft');
		prefs.setVariant(TONE, 'narrow');
		off();
		prefs.setVariant(TONE, 'wide');
		assert.deepEqual(seen, [
			{ echoWet: 0.6, spaceWet: 0.6 },
			{ darkHzFar: 1000, brightHzFar: 1600 }
		]);
	});
});
