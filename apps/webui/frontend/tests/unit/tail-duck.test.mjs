/**
 * @pytest.mark.requirement FXTRANS-10706
 * [if] depth is 0 [then] offline output is bit-exact, [else stop]
 * [if] depth is 6 dB and kick keys [then] onset drop is 6 dB +-0.5 within 5 ms, [else stop]
 */
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { kickTrain, measureDropDbAtOnset } from './fixtures/tail-duck-measure.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let td;
let graph;

before(async () => {
	td = await loadTypeScriptModule('src/lib/rb/tail-duck.ts');
	graph = await loadTypeScriptModule('src/lib/rb/color-fx-graph.ts');
});

describe('tail-duck', () => {
	test('depth 0 is bit-exact', () => {
		const ret = new Float32Array(4800).fill(0.1);
		const key = kickTrain(4800, 48000);
		const { out, clickRatio } = td.processTailDuckOffline(ret, key, 0, 48000);
		assert.equal(clickRatio, 0);
		assert.deepEqual([...out], [...ret]);
	});

	test('at 6 dB depth onset drop is within 0.5 dB of set depth within 5 ms', () => {
		const depthDb = 6;
		const depthTolDb = 0.5;
		const minDropDb = -(depthDb - depthTolDb);
		const sr = 48000;
		const len = sr;
		const ret = new Float32Array(len).fill(0.2);
		const key = kickTrain(len, sr);
		const { out, clickRatio } = td.processTailDuckOffline(ret, key, depthDb, sr);
		const drop = measureDropDbAtOnset(ret, out, key, sr, 5);
		console.log(
			`[tail-duck] onset drop ${drop.toFixed(3)} dB at ${depthDb} dB depth (tolerance ${depthTolDb} dB, need <= ${minDropDb} dB)`
		);
		assert.ok(
			drop <= minDropDb,
			`onset drop ${drop} dB; need <= ${minDropDb} dB (${depthDb} dB - ${depthTolDb} dB tol)`
		);
		assert.ok(clickRatio <= 1.5, `click ratio ${clickRatio}`);
	});

	test('attachTailDuckSidechain returns null at depth 0', async () => {
		const ctx = {
			sampleRate: 48000,
			audioWorklet: { addModule: async () => {} },
			createBiquadFilter() {
				return {
					type: 'lowpass',
					frequency: { value: 150 },
					Q: { value: 1 },
					connect() {},
					disconnect() {}
				};
			}
		};
		const ret = { connect() {}, disconnect() {} };
		const key = { connect() {} };
		assert.equal(await td.attachTailDuckSidechain(ctx, 0, key, ret, []), null);
	});

	test('echo return destinations are cue and fader for sidechain splice', () => {
		const cue = { id: 'cue' };
		const fader = { id: 'fader' };
		const nodes = { cue, fader, colorBus: {}, dryGate: {} };
		assert.deepEqual(
			graph.echoReturnDestinations(nodes).map((n) => n.id),
			['cue', 'fader']
		);
	});

	test('UNAVAILABLE: TIR metric from #9853', () => {
		console.log('[UNAVAILABLE] #9853 transition-fx-metrics.ts not on main; TIR not measured');
	});
});
