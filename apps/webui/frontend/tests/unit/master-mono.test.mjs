// requirement: MIXUX-15847c
// Issue #10095: master output MONO or STEREO. A single stage after the master gain: identity in
// stereo, 0.5 on every L/R path in mono; the cue taps stay upstream (stereo).
// [if] master_mono is on [then] both master output channels carry 0.5 L + 0.5 R and the switch ramps, never steps
// [if] the graph is built [then] the cue bus and split taps read the master gain upstream of the mono stage
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mono, ipc, prefs, headphones, topology, mixerState;
let uninstall;

function stubContext() {
	const ctx = { currentTime: 3, sampleRate: 48000 };
	const param = (value = 1) => {
		const p = {
			value,
			events: [],
			cancelScheduledValues: (t) => void (p.events = p.events.filter((e) => e[2] < t)),
			setTargetAtTime: (v, t, tau) => void p.events.push(['target', v, t, tau]),
			setValueAtTime: (v, t) => void p.events.push(['set', v, t])
		};
		return p;
	};
	const node = (kind, extra = {}) => {
		const n = { kind, context: ctx, gain: param(), outputs: [], disconnect() {}, ...extra };
		n.connect = (to, outIndex = 0, inIndex = 0) => {
			n.outputs.push({ to, outIndex, inIndex });
			return to;
		};
		return n;
	};
	Object.assign(ctx, {
		destination: node('destination'),
		createGain: () => node('gain'),
		createDelay: () => node('delay', { delayTime: param(0) }),
		createChannelSplitter: () => node('splitter'),
		createChannelMerger: () => node('merger'),
		createAnalyser: () => node('analyser')
	});
	return ctx;
}
const feeds = (from, to) => from.outputs.some((o) => o.to === to);

before(async () => {
	({ mono, ipc, prefs, headphones, topology, mixerState } = await loadTypeScriptModule(
		'tests/unit/fixtures/master-mono-entry.ts',
		{ viteApiBase: 'http://127.0.0.1:9' }
	));
	globalThis.window = {};
	uninstall = ipc.installPerformanceBrowserIpc();
});

after(() => {
	uninstall();
	delete globalThis.window;
});

test('the gains are identity in stereo and 0.5 on every path in mono (a single stage)', () => {
	assert.deepEqual(mono.masterMonoGains(false), { ll: 1, lr: 0, rl: 0, rr: 1 });
	assert.deepEqual(mono.masterMonoGains(true), { ll: 0.5, lr: 0.5, rl: 0.5, rr: 0.5 });
	// Each output channel = 0.5 L + 0.5 R.
	const g = mono.masterMonoGains(true);
	assert.equal(g.ll * 0.8 + g.rl * 0.2, 0.5, 'left out of L=0.8, R=0.2');
	assert.equal(g.lr * 0.8 + g.rr * 0.2, 0.5, 'right out the same');
});

test('the stage wires L and R into both outputs and a switch ramps on the 10 ms smoothing', () => {
	const ctx = stubContext();
	const source = ctx.createGain();
	const stage = mono.buildMasterMonoStage(ctx, source, false);
	assert.deepEqual(
		[stage.ll.gain.value, stage.lr.gain.value, stage.rl.gain.value, stage.rr.gain.value],
		[1, 0, 0, 1]
	);
	const merger = stage.output;
	assert.deepEqual(stage.ll.outputs[0], { to: merger, outIndex: 0, inIndex: 0 });
	assert.deepEqual(stage.rl.outputs[0], { to: merger, outIndex: 0, inIndex: 0 });
	assert.deepEqual(stage.lr.outputs[0], { to: merger, outIndex: 0, inIndex: 1 });
	assert.deepEqual(stage.rr.outputs[0], { to: merger, outIndex: 0, inIndex: 1 });
	mono.applyMasterMono(stage, true, 3);
	for (const node of [stage.ll, stage.lr, stage.rl, stage.rr]) {
		assert.deepEqual(node.gain.events, [['target', 0.5, 3, mono.MASTER_MONO_RAMP_SEC]]);
	}
});

test('the cue bus and split-cable taps read the master gain upstream of the stage', () => {
	headphones.disposeHeadphoneMonitor();
	const ctx = stubContext();
	const masterGain = ctx.createGain();
	const stage = mono.buildMasterMonoStage(ctx, masterGain, true);
	const nodes = headphones.ensureHeadphoneGraph(ctx, masterGain);
	const muteGain = ctx.createGain();
	headphones.wirePracticeBlendIntoMasterPath(stage.output, muteGain, nodes);
	headphones.wireSplitCableIntoMasterPath(masterGain, muteGain, nodes);
	assert.ok(
		feeds(masterGain, nodes.masterMonitor),
		'the cue bus master side taps the stereo master gain'
	);
	assert.ok(feeds(masterGain, nodes.masterSplitter), 'split cable taps the stereo master gain');
	assert.ok(feeds(stage.output, nodes.practiceMasterMix), 'the speaker master leg takes the stage');
	assert.equal(
		feeds(stage.output, nodes.masterMonitor),
		false,
		'the stage never reaches the cue bus'
	);
	headphones.disposeHeadphoneMonitor();
});

test('master_mono flips the setting, drives the live stage and shows in the mixer mirror', async () => {
	const seen = [];
	mono.registerMasterMonoApplier((value) => seen.push(value));
	const before = topology.masterBusPathGain(mixerState, 1, null, 1);
	await window.musicDjToolsPerformance.dispatch({ type: 'master_mono', enabled: true });
	assert.equal(prefs.uiPrefs.master_mono, true);
	assert.deepEqual(seen, [true]);
	assert.equal(ipc.queryPerformanceState().mixer.master_mono, true);
	assert.equal(
		topology.masterBusPathGain(mixerState, 1, null, 1),
		before,
		'the silence watchdog path gain is unchanged'
	);
	await window.musicDjToolsPerformance.dispatch({ type: 'master_mono', enabled: false });
	assert.equal(ipc.queryPerformanceState().mixer.master_mono, false);
	await assert.rejects(
		window.musicDjToolsPerformance.dispatch({ type: 'master_mono', enabled: 'yes' }),
		/enabled/
	);
	mono.registerMasterMonoApplier(null);
});
