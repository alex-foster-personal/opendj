// requirement: MIXUX-15847
// Issue #10088: MASTER CUE as mixer state. While on, the master bus feeds the cue bus at unity
// through its own gain node in every output mode; MIX keeps its position.
// [if] master_cue is on in practice, two_outputs or split_cable [then] the master-into-cue gain is 1 and every MIX target is unchanged
// [if] the headphone graph is built [then] master feeds the cue sum through the MASTER CUE gain, closed until switched on
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let headphones;
let mixerState;

function fakeAudioContext() {
	const ctx = { currentTime: 0, sampleRate: 48000 };
	const param = () => {
		const p = {
			value: 0,
			setTargetAtTime: (v) => void (p.value = v),
			setValueAtTime: (v) => void (p.value = v)
		};
		return p;
	};
	const node = (kind, extra = {}) => {
		const n = { kind, context: ctx, gain: param(), outputs: new Set(), disconnect() {}, ...extra };
		n.connect = (to) => {
			n.outputs.add(to);
			return to;
		};
		return n;
	};
	ctx.destination = node('destination');
	ctx.createGain = () => node('gain');
	ctx.createDelay = () => node('delay', { delayTime: param() });
	ctx.createChannelSplitter = () => node('splitter');
	ctx.createChannelMerger = () => node('merger');
	ctx.createAnalyser = () => node('analyser');
	return ctx;
}

before(async () => {
	const store = new Map();
	globalThis.window = {
		localStorage: {
			getItem: (key) => (store.has(key) ? store.get(key) : null),
			setItem: (key, value) => store.set(key, String(value)),
			removeItem: (key) => store.delete(key)
		}
	};
	globalThis.Audio = class {
		pause() {}
	};
	headphones = await loadTypeScriptModule('src/lib/player/headphones.ts');
	mixerState = (await loadTypeScriptModule('src/lib/player/state.svelte.ts')).mixerState;
});

test('the master-into-cue gain is 1 with MASTER CUE on in every output mode, and MIX targets do not move', () => {
	const cases = [
		{ output_mode: 'practice', selected_output_device_id: null, active: false },
		{ output_mode: 'two_outputs', selected_output_device_id: 'phones', active: true },
		{ output_mode: 'split_cable', selected_output_device_id: null, active: false }
	];
	for (const mode of cases) {
		const base = { ...mode, mix: 0.3, level: 0.8, multichannel_monitor_active: false };
		const off = headphones.headphoneMixTargetGains({ ...base, master_cue: false });
		const on = headphones.headphoneMixTargetGains({ ...base, master_cue: true });
		assert.equal(off.masterCue, 0, `${mode.output_mode} off`);
		assert.equal(on.masterCue, 1, `${mode.output_mode} on`);
		const { masterCue: _a, ...offRest } = off;
		const { masterCue: _b, ...onRest } = on;
		assert.deepEqual(
			onRest,
			offRest,
			`${mode.output_mode}: MIX, level and split targets are unchanged`
		);
	}
	assert.equal(
		headphones.headphoneMixTargetGains({
			...cases[0],
			mix: 0,
			level: 1,
			multichannel_monitor_active: false
		}).masterCue,
		0,
		'absent reads as off'
	);
});

test('the graph taps master into the cue sum through the MASTER CUE gain; setMasterCue opens it and leaves MIX', () => {
	headphones.disposeHeadphoneMonitor();
	const ctx = fakeAudioContext();
	const masterGain = ctx.createGain();
	const nodes = headphones.ensureHeadphoneGraph(ctx, masterGain);
	assert.ok(masterGain.outputs.has(nodes.masterCue));
	assert.ok(nodes.masterCue.outputs.has(nodes.cueSum));
	assert.equal(nodes.masterCue.gain.value, 0, 'closed until switched on');
	mixerState.headphones.mix = 0.3;
	headphones.setMasterCue(true);
	assert.equal(mixerState.headphones.master_cue, true);
	assert.equal(nodes.masterCue.gain.value, 1);
	assert.equal(mixerState.headphones.mix, 0.3, 'MIX keeps its position');
	headphones.setMasterCue(false);
	assert.equal(nodes.masterCue.gain.value, 0);
	assert.throws(() => headphones.setMasterCue('on'), /enabled must be boolean/);
	headphones.disposeHeadphoneMonitor();
});
