// Issue #15763: since #14938 the channel bar draws heardDb, which follows the channel
// fader only because each deck's heardSource sits at or after its fader node. This pins
// that wiring on the built graph. The fake context proves edges only; real audio is in
// tests/e2e/meter-artifact-production.spec.ts.
import assert from 'node:assert/strict';
import test from 'node:test';

import { FakeAudioContext, ancestorsOf } from './fixtures/fake-web-audio.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const graph = await loadTypeScriptModule('src/lib/rb/deck-channel-graph-core.ts');

const channel = (deck_id) => ({
	deck_id,
	trim: 0.5,
	fader: 1,
	assign: 'THRU',
	eq_high: 0.5,
	eq_mid: 0.5,
	eq_low: 0.5,
	filter: 0.5,
	cue_enabled: false,
	stem_eq_mode: false
});

function buildGraph({ externalMerger, routing, externalMixerBypass }) {
	FakeAudioContext.maxChannelCount = 8;
	const ctx = new FakeAudioContext();
	const nodesByTap = new Map();
	const meterSources = graph.buildDeckChannelGraphCore({
		ctx,
		mixerState: {
			crossfader: 0.5,
			master: 1,
			channels: { 1: channel(1), 2: channel(2), 3: channel(3), 4: channel(4) }
		},
		masterGain: ctx.createGain(),
		externalMerger: externalMerger === 'gain' ? ctx.createGain() : null,
		routing,
		externalMixerBypass,
		eqVoicing: 'current',
		cueSum: ctx.createGain(),
		xfGainFor: () => 1,
		onDeck: (_deck, nodes, tap) => nodesByTap.set(tap, nodes),
		trimStageGain: () => 1,
		colorFilterParamsForBuild: () => ({
			lpHz: 20_000,
			hpHz: 20,
			dryGain: 1,
			lpWetGain: 0,
			hpWetGain: 0
		}),
		colorFxChannelBuilt: () => {},
		// A real insert node, so the walk has to pass through it as the beat-FX insert does.
		postFaderInsert: (_deck, fader) => {
			const insert = ctx.createGain();
			fader.connect(insert);
			return insert;
		},
		faderGainFor: (position) => position
	});
	assert.equal(meterSources.length, 4, '[then] one meter source per deck, [else stop]');
	return { ctx, meterSources, nodesByTap };
}

function isAtOrAfterFader(ctx, node, fader) {
	return node === fader || ancestorsOf(ctx, node).has(fader);
}

function assertHeardAfterFader(ctx, meterSource, nodes, label) {
	assert.equal(
		meterSource.source,
		nodes.fader,
		`[then] ${label} meter taps its fader, [else stop]`
	);
	assert.ok(
		isAtOrAfterFader(ctx, meterSource.heardSource, nodes.fader),
		`[then] ${label} heardSource sits downstream of the channel fader, [else stop]`
	);
}

test('[if] the channel graph is built with no external split [then] every heardSource is downstream of its fader', () => {
	const { ctx, meterSources, nodesByTap } = buildGraph({
		externalMerger: null,
		routing: null,
		externalMixerBypass: false
	});
	for (const [i, source] of meterSources.entries()) {
		const nodes = nodesByTap.get(source.tap);
		assertHeardAfterFader(ctx, source, nodes, `deck ${i + 1}`);
		assert.equal(source.heardSource, nodes.xf, `[then] deck ${i + 1} is heard at xf, [else stop]`);
	}
});

test('[if] one deck routes to an external split without bypass [then] every heardSource is downstream of its fader', () => {
	const { ctx, meterSources, nodesByTap } = buildGraph({
		externalMerger: 'gain',
		routing: new Map([[1, 1]]),
		externalMixerBypass: false
	});
	assert.notEqual(
		nodesByTap.get(meterSources[0].tap).extsplit,
		null,
		'[then] deck 1 split ran, [else stop]'
	);
	for (const [i, source] of meterSources.entries()) {
		assertHeardAfterFader(ctx, source, nodesByTap.get(source.tap), `deck ${i + 1}`);
	}
});

test('[if] heardSource were the color bus or dry gate [then] the downstream check rejects it', () => {
	const { ctx, meterSources, nodesByTap } = buildGraph({
		externalMerger: null,
		routing: null,
		externalMixerBypass: false
	});
	for (const source of meterSources) {
		const nodes = nodesByTap.get(source.tap);
		for (const upstream of [nodes.colorBus, nodes.dryGate]) {
			assert.equal(
				isAtOrAfterFader(ctx, upstream, nodes.fader),
				false,
				'[then] a node upstream of the fader fails the check, [else stop]'
			);
		}
	}
});

test('[if] the external mixer bypasses the software fader (#11690) [then] the routed deck is heard at the post-stem tap, the documented exception', () => {
	const { ctx, meterSources, nodesByTap } = buildGraph({
		externalMerger: 'gain',
		routing: new Map([[1, 1]]),
		externalMixerBypass: true
	});
	const [routed, ...rest] = meterSources;
	const nodes = nodesByTap.get(routed.tap);
	assert.notEqual(nodes.extDirect, null, '[then] deck 1 builds the bypass tap, [else stop]');
	assert.equal(
		routed.heardSource,
		nodes.extDirect,
		'[then] deck 1 is heard at extDirect, [else stop]'
	);
	assert.equal(
		isAtOrAfterFader(ctx, nodes.extDirect, nodes.fader),
		false,
		'[then] the bypass tap is not after the fader, by design, [else stop]'
	);
	for (const [i, source] of rest.entries()) {
		assertHeardAfterFader(ctx, source, nodesByTap.get(source.tap), `deck ${i + 2}`);
	}
});
