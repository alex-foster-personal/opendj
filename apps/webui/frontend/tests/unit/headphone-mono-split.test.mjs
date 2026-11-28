// requirement: MIXUX-15847b
// Issue #10092: headphone MONO SPLIT in two_outputs mode. On, the monitor's left ear is the cue
// summed to mono and the right ear the master summed to mono, MIX setting the balance and LEVEL
// scaling both; STEREO (off) is exactly today's targets. One output and Split L/R ignore it.
// [if] MONO SPLIT is on in two_outputs [then] the mono cue leg is cue(mix), the mono master leg master(mix), and the stereo legs close
// [if] the output mode is practice or split_cable [then] MONO SPLIT changes no target, and MAIN never carries cue because of it
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let headphones;
let mixerState;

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

const twoOutputs = {
	output_mode: 'two_outputs',
	selected_output_device_id: 'phones',
	active: true,
	multichannel_monitor_active: false,
	level: 0.7
};

test('MONO SPLIT puts cue(mix) on the left leg and master(mix) on the right; STEREO is today exactly', () => {
	for (const mix of [0, 0.5, 1]) {
		const gains = headphones.headphoneMixGains(mix);
		const stereo = headphones.headphoneMixTargetGains({ ...twoOutputs, mix });
		const stereoExplicit = headphones.headphoneMixTargetGains({
			...twoOutputs,
			mix,
			mono_split: false
		});
		assert.deepEqual(stereoExplicit, stereo, `mix ${mix}: STEREO equals the old targets`);
		assert.equal(stereo.monitorCueMix, gains.cue);
		assert.equal(stereo.monitorMasterMix, gains.master);
		assert.equal(stereo.monitorMonoCue, 0);
		assert.equal(stereo.monitorMonoMaster, 0);
		const split = headphones.headphoneMixTargetGains({ ...twoOutputs, mix, mono_split: true });
		assert.equal(split.monitorMonoCue, gains.cue, `mix ${mix}: left ear is cue`);
		assert.equal(split.monitorMonoMaster, gains.master, `mix ${mix}: right ear is master`);
		assert.equal(split.monitorCueMix, 0);
		assert.equal(split.monitorMasterMix, 0);
		assert.equal(split.monitorLevel, 0.7, 'LEVEL scales both legs');
		for (const key of [
			'practiceCueMix',
			'practiceMasterMix',
			'splitLeft',
			'splitRightCue',
			'splitRightMaster'
		]) {
			assert.equal(split[key], stereo[key], `mix ${mix}: MAIN path ${key} untouched`);
		}
	}
});

test('practice and split_cable ignore MONO SPLIT', () => {
	for (const mode of [
		{ output_mode: 'practice', selected_output_device_id: null, active: false },
		{ output_mode: 'split_cable', selected_output_device_id: null, active: false }
	]) {
		const base = { ...mode, mix: 0.4, level: 0.6, multichannel_monitor_active: false };
		assert.deepEqual(
			headphones.headphoneMixTargetGains({ ...base, mono_split: true }),
			headphones.headphoneMixTargetGains({ ...base, mono_split: false }),
			mode.output_mode
		);
	}
});

test('the switch drives the mono legs through the monitor ramp and the state reads back', () => {
	headphones.disposeHeadphoneMonitor();
	const ctx = { currentTime: 0, sampleRate: 48000 };
	const param = () => {
		const p = {
			value: 0,
			setTargetAtTime: (v) => void (p.value = v),
			setValueAtTime: (v) => void (p.value = v)
		};
		return p;
	};
	const node = (kind, extra = {}) => ({
		kind,
		context: ctx,
		gain: param(),
		connect: (to) => to,
		disconnect() {},
		...extra
	});
	Object.assign(ctx, {
		destination: node('destination'),
		createGain: () => node('gain'),
		createDelay: () => node('delay', { delayTime: param() }),
		createChannelSplitter: () => node('splitter'),
		createChannelMerger: () => node('merger'),
		createAnalyser: () => node('analyser')
	});
	const nodes = headphones.ensureHeadphoneGraph(ctx, ctx.createGain());
	Object.assign(mixerState.headphones, {
		output_mode: 'two_outputs',
		selected_output_device_id: 'phones',
		active: true,
		mix: 0,
		level: 1
	});
	headphones.setHeadphoneMonoSplit(true);
	assert.equal(mixerState.headphones.mono_split, true);
	assert.equal(nodes.monoCueGain.gain.value, 1);
	assert.equal(nodes.cueMix.gain.value, 0);
	headphones.setHeadphoneMonoSplit(false);
	assert.equal(nodes.monoCueGain.gain.value, 0);
	assert.equal(nodes.cueMix.gain.value, 1);
	assert.throws(() => headphones.setHeadphoneMonoSplit(1), /enabled must be boolean/);
	Object.assign(mixerState.headphones, {
		output_mode: 'practice',
		selected_output_device_id: null,
		active: false
	});
	headphones.disposeHeadphoneMonitor();
});
