// requirement: STEMPERF-15831
// [if] a part's filter is at 0.5 or inside the dead zone [then] the part plays processor -> gain with no active lowpass or highpass in the path, [else stop].
// [if] a part's filter is at 0 or 1 [then] its biquad is lowpass at filterParamsFromKnob(0).lpHz or highpass at filterParamsFromKnob(1).hpHz and the other parts are untouched, [else stop].
// [if] the filter value is outside 0..1 or non-finite [then] it throws naming the part and the value, [else stop].
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let stems;
let guards;

before(async () => {
	stems = await loadTypeScriptModule('src/lib/rb/stem-graph.ts');
	guards = await loadTypeScriptModule('src/lib/rb/audio-engine-guards.ts');
});

function fakeNode(kind) {
	return {
		kind,
		gain: { value: 1, setTargetAtTime() {} },
		type: 'lowpass',
		frequency: { value: 350 },
		connections: [],
		connect(node) {
			this.connections.push(node);
		},
		disconnect() {
			this.connections = [];
		}
	};
}

/** A 4-part processor on a fake context, the way stem-graph.test.mjs builds one. */
function processor() {
	const biquads = [];
	const ctx = {
		currentTime: 0,
		createGain: () => fakeNode('gain'),
		createBiquadFilter: () => {
			const node = fakeNode('biquad');
			biquads.push(node);
			return node;
		}
	};
	const procs = {};
	const gains = {};
	const sends = {};
	for (const part of ['vocals', 'drums', 'bass', 'other']) {
		procs[part] = fakeNode('processor');
		const bus = stems.createStemPartBus(ctx, procs[part]);
		gains[part] = bus.gain;
		sends[part] = bus.send;
	}
	const p = new stems.AlignedStemDeckProcessor(ctx, procs, gains, sends, 0, 'demucs4', {});
	return { p, procs, gains, sends, biquads };
}

/** The filter nodes on the path from a part's processor to its gain. */
function filtersOnPath(proc, gain) {
	return proc.connections.filter(
		(node) => node.kind === 'biquad' && node.connections.includes(gain)
	);
}

test('at the centre and anywhere in the dead zone the part plays with no filter in its path', () => {
	const { p, procs, gains, sends } = processor();
	for (const value of [0.5, 0.495, 0.505]) {
		p.setPartFilter('drums', value);
		assert.ok(procs.drums.connections.includes(gains.drums), `processor -> gain at ${value}`);
		assert.ok(procs.drums.connections.includes(sends.drums), `send still tapped at ${value}`);
		assert.deepEqual(
			filtersOnPath(procs.drums, gains.drums),
			[],
			`no filter in the path at ${value}`
		);
	}
	// A filter that was active is taken out of the path again on return to the centre.
	p.setPartFilter('drums', 0);
	p.setPartFilter('drums', 0.5);
	assert.deepEqual(procs.drums.connections, [gains.drums, sends.drums]);
	assert.deepEqual(filtersOnPath(procs.drums, gains.drums), []);
});

test('0 is a lowpass at the law floor, 1 a highpass at the law ceiling, other parts untouched', () => {
	const { p, procs, gains, sends } = processor();
	p.setPartFilter('bass', 0);
	const [lp] = filtersOnPath(procs.bass, gains.bass);
	assert.ok(lp, 'the bass part routes through its biquad');
	assert.equal(lp.type, 'lowpass');
	assert.equal(lp.frequency.value, guards.filterParamsFromKnob(0).lpHz);
	assert.ok(!procs.bass.connections.includes(gains.bass), 'no dry bypass beside the filter');
	assert.ok(procs.bass.connections.includes(sends.bass), 'the FX send stays tapped');

	p.setPartFilter('bass', 1);
	const [hp] = filtersOnPath(procs.bass, gains.bass);
	assert.equal(hp, lp, 'the same biquad is reused');
	assert.equal(hp.type, 'highpass');
	assert.equal(hp.frequency.value, guards.filterParamsFromKnob(1).hpHz);

	for (const part of ['vocals', 'drums', 'other']) {
		assert.deepEqual(procs[part].connections, [gains[part], sends[part]], part);
	}
});

test('a value outside 0..1 or non-finite throws naming the part and the value', () => {
	const { p } = processor();
	for (const value of [-0.1, 1.5, Number.NaN, Number.POSITIVE_INFINITY]) {
		assert.throws(() => p.setPartFilter('vocals', value), new RegExp(`vocals.*${String(value)}`));
	}
	assert.throws(() => p.setPartFilter('instrumental', 0.2), /instrumental/);
});
