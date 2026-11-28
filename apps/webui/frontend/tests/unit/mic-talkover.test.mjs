// requirement: MIXUX-15847f
// Issue #10113: TALK OVER. While the mic carries signal the non-mic master sum is ducked by the
// level (normal), or only its mid range is (advanced); attack 10 ms, hold 300 ms, release 500 ms.
// [if] a silent, then loud, then silent mic is stepped through the detector [then] it engages within 10 ms, holds 300 ms and is back at unity within 500 ms more, and never engages under -40 dBFS
// [if] normal or advanced mode ducks [then] normal moves the duck gain only and advanced the peaking gain only, and with the mic off both sit at unity
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mic, guards;

before(async () => {
	({ mic, guards } = await loadTypeScriptModule('tests/unit/fixtures/mic-channel-entry.ts', {
		viteApiBase: 'http://127.0.0.1:9'
	}));
});

function run(steps, levelDb = -18) {
	let state = { ...mic.TALKOVER_IDLE };
	const out = [];
	for (const [t, rms] of steps) {
		state = mic.talkoverStep(state, rms, t, levelDb);
		out.push([t, state.duckDb]);
	}
	return out;
}

test('engage within 10 ms, hold 300 ms, release to unity within 500 ms; nothing under -40 dBFS', () => {
	const steps = [];
	for (let t = 0; t <= 100; t += 5) steps.push([t, -80]);
	for (let t = 105; t <= 205; t += 5) steps.push([t, -20]);
	for (let t = 210; t <= 1200; t += 5) steps.push([t, -80]);
	const at = new Map(run(steps));
	assert.equal(at.get(100), 0, 'silence never engages');
	assert.equal(at.get(115), -18, 'full duck within 10 ms of the first loud step');
	assert.equal(at.get(505), -18, 'held 300 ms after the last loud step (205)');
	assert.ok(at.get(600) > -18 && at.get(600) < 0, 'releasing');
	assert.equal(at.get(1005), 0, 'back to unity within 500 ms of the hold ending');
	const quiet = run([
		[0, -45],
		[10, -41],
		[20, -40.5],
		[30, -45]
	]);
	assert.ok(
		quiet.every(([, db]) => db === 0),
		'a mic under -40 dBFS never ducks'
	);
});

function stubStage() {
	const ctx = { currentTime: 2 };
	const param = (value) => {
		const p = {
			value,
			events: [],
			setTargetAtTime: (v, t, tau) => void p.events.push(['target', v, t, tau])
		};
		return p;
	};
	const node = (extra) => ({
		context: ctx,
		outputs: new Set(),
		connect(to) {
			this.outputs.add(to);
			return to;
		},
		...extra
	});
	const c = {
		createGain: () => node({ gain: param(1) }),
		createBiquadFilter: () => node({ type: '', frequency: param(350), Q: param(1), gain: param(0) })
	};
	const master = node({});
	return { stage: mic.buildTalkoverStage(c, master), master };
}

test('normal ducks the gain, advanced the 1 kHz peaking band; the mic path is never ducked', () => {
	const { stage, master } = stubStage();
	assert.equal(stage.peaking.type, 'peaking');
	assert.equal(stage.peaking.frequency.value, 1000);
	assert.equal(stage.peaking.Q.value, 0.7);
	assert.ok(
		stage.input.outputs.has(stage.peaking) &&
			stage.peaking.outputs.has(stage.duck) &&
			stage.duck.outputs.has(master)
	);
	mic.applyTalkoverDuck(stage, 'normal', -18, 2);
	assert.ok(Math.abs(stage.duck.gain.events.at(-1)[1] - 10 ** (-18 / 20)) < 1e-12);
	assert.equal(stage.peaking.gain.events.at(-1)[1], 0, 'normal leaves the band flat');
	mic.applyTalkoverDuck(stage, 'advanced', -18, 2);
	assert.equal(stage.duck.gain.events.at(-1)[1], 1, 'advanced leaves the gain at unity');
	assert.equal(stage.peaking.gain.events.at(-1)[1], -18);
});

test('with the mic off, talkover does nothing and sits at unity', () => {
	const { stage } = stubStage();
	mic.attachTalkoverStage(stage);
	const state = {
		enabled: false,
		level: 0.5,
		state: 'off',
		eq_high: 0.5,
		eq_low: 0.5,
		talkover: { enabled: true, mode: 'normal', level_db: -18, engaged: true }
	};
	mic.syncTalkover(state);
	assert.equal(state.talkover.engaged, false);
	assert.equal(stage.duck.gain.events.at(-1)[1], 1);
	assert.equal(stage.peaking.gain.events.at(-1)[1], 0);
	mic.attachTalkoverStage(null);
});

test('the level accepts exactly -6, -12, -18, -24 and the mode normal or advanced, naming the set', () => {
	for (const db of [-6, -12, -18, -24]) mic.assertTalkoverLevelDb(db);
	assert.throws(() => mic.assertTalkoverLevelDb(-9), /-6\|-12\|-18\|-24/);
	assert.throws(() => mic.assertTalkoverMode('loud'), /normal\|advanced/);
	assert.equal(mic.TALKOVER_DEFAULT_LEVEL_DB, -18);
	assert.deepEqual(guards._parseCommand({ type: 'mic_talkover', enabled: true, level_db: -24 }), {
		type: 'mic_talkover',
		enabled: true,
		level_db: -24
	});
	assert.throws(
		() => guards._parseCommand({ type: 'mic_talkover', level_db: -9 }),
		/-6\|-12\|-18\|-24/
	);
	assert.throws(
		() => guards._parseCommand({ type: 'mic_talkover' }),
		/needs enabled, mode or level_db/
	);
});
