/**
 * PARITY: the ui-mirror reports the edge sampler's own bus level, because the master meter does
 * not carry sampler voices (DEFECT-QUEUE Mon 16 Nov: master.rms stayed 0 while voices played).
 *
 * Regression lines:
 * - if the bus level stays null or 0 while a voice feeds the bus then agents cannot hear the sampler
 * - if the same output yields a new sum node each time then warm voices never re-use
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;
before(async () => {
	m = await loadTypeScriptModule('src/lib/player/sampler/sampler-bus.ts');
});

/** A fake context whose analyser reads a constant signal level. */
function fakeContext(level) {
	const connections = [];
	const node = (name) => ({
		name,
		connect: (to) => connections.push([name, to.name]),
		disconnect: () => connections.push([name, 'off'])
	});
	return {
		connections,
		createGain: () => node('gain'),
		createAnalyser: () => ({
			...node('analyser'),
			fftSize: 0,
			getFloatTimeDomainData: (buf) => buf.fill(level)
		})
	};
}

test('the bus level is the RMS of what the voices feed it', () => {
	/** [if] a voice feeds the bus at 0.5 [then] the level reads 0.5, [else stop]. */
	const ctx = fakeContext(0.5);
	const holder = m.createSamplerBusHolder();
	assert.equal(holder.level(), null);
	holder.busInto(ctx, { name: 'master' });
	assert.equal(holder.level(), 0.5);
	assert.deepEqual(ctx.connections, [
		['gain', 'master'],
		['gain', 'analyser']
	]);
});

test('one output keeps one sum node; a new output rebuilds it', () => {
	/** [if] the same output is asked for twice [then] the same node comes back, a new one rebuilds, [else stop]. */
	const ctx = fakeContext(0);
	const dest = { name: 'master' };
	const holder = m.createSamplerBusHolder();
	const first = holder.busInto(ctx, dest);
	assert.equal(holder.busInto(ctx, dest), first);
	assert.notEqual(holder.busInto(ctx, { name: 'master2' }), first);
	assert.equal(holder.level(), 0);
});
