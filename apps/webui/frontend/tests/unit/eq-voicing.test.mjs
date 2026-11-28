// requirement: MIXUX-16945
// Issue #10127: the EQ voicing setting picks the channel EQ corner set, current (default) or djm.
// [if] no setting was ever saved [then] the corners are 250 / 1200 / 5000 Hz, else this fails
// [if] the set changes while a knob is cut [then] only the corners move, by ramp, and no gain or knob moves, else this fails
// [if] the TS table drifts from apps/audio-engine/tests/fixtures/eq-voicings.json [then] this fails (odj-audio's
//      eq_voicings_match_the_shared_fixture reads the same file)
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

const FIXTURE = fileURLToPath(
	new URL('../../../../audio-engine/tests/fixtures/eq-voicings.json', import.meta.url)
);

let constants, voicing, core, graph, guards, ipc, prefs, settings, mixerState;
let uninstall;

/** An AudioParam stub that records every call. */
function param(value) {
	const p = { value, calls: [] };
	for (const name of [
		'cancelScheduledValues',
		'setValueAtTime',
		'linearRampToValueAtTime',
		'setTargetAtTime'
	]) {
		p[name] = (...args) => void p.calls.push([name, ...args]);
	}
	return p;
}

function stubContext() {
	const ctx = { currentTime: 4, sampleRate: 48000 };
	const node = (kind, extra = {}) => {
		const n = { kind, context: ctx, gain: param(1), disconnect() {}, ...extra };
		n.connect = (to) => to;
		return n;
	};
	Object.assign(ctx, {
		createGain: () => node('gain'),
		createAnalyser: () => node('analyser', { getFloatTimeDomainData() {} }),
		createChannelSplitter: () => node('splitter'),
		createBiquadFilter: () => node('biquad', { type: '', frequency: param(350), Q: param(1) })
	});
	return ctx;
}

function buildCore(eqVoicing, onDeck = () => {}) {
	const ctx = stubContext();
	const channels = {};
	for (const deck of [1, 2, 3, 4]) channels[deck] = { ...mixerState.channels[deck] };
	core.buildDeckChannelGraphCore({
		ctx,
		mixerState: { ...mixerState, channels },
		masterGain: ctx.createGain(),
		externalMerger: null,
		routing: null,
		eqVoicing,
		cueSum: ctx.createGain(),
		xfGainFor: () => 1,
		onDeck,
		trimStageGain: () => 1,
		colorFilterParamsForBuild: () => ({
			lpHz: 20000,
			hpHz: 20,
			dryGain: 1,
			lpWetGain: 0,
			hpWetGain: 0
		}),
		colorFxChannelBuilt: () => {},
		postFaderInsert: (_deck, fader) => fader,
		faderGainFor: (position) => position
	});
	return ctx;
}

before(async () => {
	({ constants, voicing, core, graph, guards, ipc, prefs, settings, mixerState } =
		await loadTypeScriptModule('tests/unit/fixtures/eq-voicing-entry.ts', {
			viteApiBase: 'http://127.0.0.1:9'
		}));
	globalThis.window = {};
	uninstall = ipc.installPerformanceBrowserIpc();
});

after(() => {
	uninstall();
	delete globalThis.window;
});

test("current is today's corners and the default; djm is the DJM-900NXS2 set with the same mid Q", () => {
	const { EQ_VOICINGS } = constants;
	assert.deepEqual(EQ_VOICINGS.current, { lowHz: 250, midHz: 1200, highHz: 5000, midQ: 1.0 });
	assert.deepEqual(
		[
			constants.EQ_FREQ_LOW_HZ,
			constants.EQ_FREQ_MID_HZ,
			constants.EQ_FREQ_HIGH_HZ,
			constants.EQ_MID_Q
		],
		[250, 1200, 5000, 1.0]
	);
	assert.equal(constants.EQ_VOICING_DEFAULT, 'current');
	assert.equal(prefs.uiPrefs.eq_voicing, 'current', 'no saved setting reads current');
	assert.deepEqual(EQ_VOICINGS.djm, {
		lowHz: 70,
		midHz: 1000,
		highHz: 13000,
		midQ: constants.EQ_MID_Q
	});
	assert.deepEqual(Object.keys(EQ_VOICINGS), [...constants.EQ_VOICING_IDS]);
	assert.deepEqual([constants.EQ_MIN_DB, constants.EQ_MAX_DB], [-26, 6], 'gain law unchanged');
});

test('both sets equal the fixture odj-audio is pinned to', () => {
	const doc = JSON.parse(readFileSync(FIXTURE, 'utf8'));
	assert.equal(doc.default, constants.EQ_VOICING_DEFAULT);
	assert.deepEqual(Object.keys(doc.sets).sort(), [...constants.EQ_VOICING_IDS].sort());
	for (const id of constants.EQ_VOICING_IDS) {
		const s = constants.EQ_VOICINGS[id];
		assert.deepEqual(
			doc.sets[id],
			{ low_hz: s.lowHz, mid_hz: s.midHz, high_hz: s.highHz, mid_q: s.midQ },
			id
		);
	}
});

test('every voicing corner is below Nyquist at 44.1 kHz', () => {
	for (const id of constants.EQ_VOICING_IDS) {
		const set = constants.EQ_VOICINGS[id];
		for (const hz of [set.lowHz, set.midHz, set.highHz]) {
			assert.ok(hz > 0 && hz < 44100 / 2, `${id} corner ${hz} must be below Nyquist`);
		}
	}
});

test('the graph builds each band at the chosen set', () => {
	for (const id of constants.EQ_VOICING_IDS) {
		const built = [];
		buildCore(id, (_deck, nodes) => built.push(nodes));
		assert.equal(built.length, 4);
		const want = constants.EQ_VOICINGS[id];
		for (const n of built) {
			assert.deepEqual(
				[n.low.frequency.value, n.mid.frequency.value, n.mid.Q.value, n.high.frequency.value],
				[want.lowHz, want.midHz, want.midQ, want.highHz],
				id
			);
		}
	}
	assert.throws(() => buildCore('loud'), /eq_voicing/);
});

test('a switch ramps only the corners on the smoothed path; gains and knobs see nothing', () => {
	const knobs = structuredClone(mixerState.channels);
	const built = [];
	const ctx = buildCore('current', (_deck, nodes) => built.push(nodes));
	const n = built[0];
	n.low.gain.value = -26;
	voicing.applyEqVoicing(n, 'djm', ctx.currentTime);
	const ramp = (from, to) => [
		['cancelScheduledValues', 4],
		['setValueAtTime', from, 4],
		['setTargetAtTime', to, 4, constants.PARAM_SMOOTH_S]
	];
	assert.equal(voicing.EQ_VOICING_RAMP_SEC, constants.PARAM_SMOOTH_S);
	assert.deepEqual(n.low.frequency.calls, ramp(250, 70));
	assert.deepEqual(n.mid.frequency.calls, ramp(1200, 1000));
	assert.deepEqual(n.mid.Q.calls, ramp(1, 1));
	assert.deepEqual(n.high.frequency.calls, ramp(5000, 13000));
	for (const band of [n.low, n.mid, n.high]) {
		assert.deepEqual(band.gain.calls, [], 'no gain automation');
	}
	assert.equal(n.low.gain.value, -26, 'the cut stays');
	assert.equal(n.low.frequency.value, 250, 'never a step: .value is not assigned');
	assert.deepEqual(mixerState.channels, knobs, 'no knob moved');
	assert.throws(() => voicing.applyEqVoicing(n, 'loud', 4), /eq_voicing/);
});

test('the live graph applier ramps every built deck', () => {
	const ctx = stubContext();
	const built = [];
	graph.buildDeckChannelGraph({
		ctx,
		mixerState,
		masterGain: ctx.createGain(),
		externalMerger: null,
		routing: null,
		eqVoicing: 'current',
		cueSum: ctx.createGain(),
		xfGainFor: () => 1,
		onDeck: (_deck, nodes) => built.push(nodes)
	});
	assert.equal(built.length, 4);
	voicing.announceEqVoicing('djm');
	for (const n of built) {
		assert.deepEqual(n.high.frequency.calls.at(-1), [
			'setTargetAtTime',
			13000,
			4,
			constants.PARAM_SMOOTH_S
		]);
	}
	graph.registerEqVoicingApplier(null);
});

test('eq_voicing dispatch flips the setting, drives the applier and shows in the mixer mirror', async () => {
	const seen = [];
	voicing.registerEqVoicingApplier((set) => seen.push(set));
	await window.musicDjToolsPerformance.dispatch({ type: 'eq_voicing', set: 'djm' });
	assert.equal(prefs.uiPrefs.eq_voicing, 'djm');
	assert.equal(ipc.queryPerformanceState().mixer.eq_voicing, 'djm');
	assert.equal(
		settings.readSettingValue('eq_voicing'),
		'djm',
		'the Settings row reads the same pref'
	);
	await window.musicDjToolsPerformance.dispatch({ type: 'eq_voicing', set: 'current' });
	assert.equal(ipc.queryPerformanceState().mixer.eq_voicing, 'current');
	assert.deepEqual(seen, ['djm', 'current']);
	await assert.rejects(
		window.musicDjToolsPerformance.dispatch({ type: 'eq_voicing', set: 'loud' }),
		/eq_voicing/
	);
	assert.deepEqual(guards._parseCommand({ type: 'eq_voicing', set: 'djm' }), {
		type: 'eq_voicing',
		set: 'djm'
	});
	assert.throws(() => guards._parseCommand({ type: 'eq_voicing', set: 'djm', deck: 1 }));
	assert.throws(() => guards._parseCommand({ type: 'eq_voicing', set: 'loud' }), /eq_voicing/);
	assert.throws(() => prefs.setEqVoicing('loud'), /eq_voicing/);
	assert.equal(prefs.uiPrefs.eq_voicing, 'current');
	voicing.registerEqVoicingApplier(null);
});
