import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { bundleTypeScriptModule, loadTypeScriptModule } from './load-typescript.mjs';

/**
 * #15371 (#11130 part 1) - the pure scheduler machine
 * (src/lib/player/transport/scheduler-machine.ts).
 *
 * Regression lines:
 * - if an accepted command does not take a strictly increasing revision, or a refused one takes one, then broken
 * - if a superseded command emits any effect that changes public position then broken
 * - if a command inside the safety horizon is scheduled before the horizon then broken
 * - if the machine imports audio-engine.svelte.ts, a rune module or a Web Audio type then broken
 */

const MODULE = 'src/lib/player/transport/scheduler-machine.ts';

let machine;
let math;

before(async () => {
	machine = await loadTypeScriptModule(MODULE);
	math = await loadTypeScriptModule('src/lib/player/transport/schedule-math.ts');
});

function command(over = {}) {
	return {
		type: 'command',
		command: { kind: 'seek', positionSec: 10 },
		nowContextTime: 5,
		processorLeadSec: 0.02,
		requestedContextTime: null,
		...over
	};
}

function run(events) {
	let state = machine.SCHEDULER_IDLE;
	const effects = [];
	for (const event of events) {
		const next = machine.step(state, event);
		state = next.state;
		effects.push(...next.effects);
	}
	return { state, effects };
}

test('each accepted desired command gets a strictly increasing revision', () => {
	const { effects } = run([
		command({ command: { kind: 'play', positionSec: 0, tempoRatio: 1 } }),
		command({ command: { kind: 'seek', positionSec: 30 }, nowContextTime: 6 }),
		{ type: 'applied', revision: 2 },
		command({ command: { kind: 'seek', positionSec: Number.NaN }, nowContextTime: 7 }),
		command({ command: { kind: 'pause', positionSec: 31 }, nowContextTime: 8 }),
		command({ command: { kind: 'seek', positionSec: 12 }, nowContextTime: 8.001 })
	]);
	const revisions = effects.filter((e) => e.kind === 'schedule').map((e) => e.segment.revision);
	assert.deepEqual(revisions, [1, 2, 3, 4]);
	assert.equal(effects.filter((e) => e.kind === 'refuse').length, 1, 'the NaN seek is refused');
});

test('a command superseded by a newer revision emits no effect that changes public position', () => {
	const { state, effects } = run([
		command({ command: { kind: 'seek', positionSec: 10 }, requestedContextTime: 6 }),
		command({ command: { kind: 'seek', positionSec: 40 }, nowContextTime: 5.1 }),
		{ type: 'applied', revision: 1 },
		{ type: 'applied', revision: 2 },
		{ type: 'applied', revision: 1 }
	]);
	const published = effects.filter((e) => e.kind === 'publish-position');
	assert.deepEqual(published, [{ kind: 'publish-position', revision: 2, positionSec: 40 }]);
	assert.ok(
		effects.some((e) => e.kind === 'cancel' && e.revision === 1),
		'revision 1 is cancelled'
	);
	assert.equal(state.desired.revision, 2);
	assert.equal(state.desired.command.positionSec, 40);
});

test('a command inside the safety horizon is scheduled at the horizon, not in the past', () => {
	const now = 12;
	const lead = 0.03;
	const horizon = math.safeTransportScheduleTime(now, lead);
	for (const requestedContextTime of [null, 3, now, horizon - 0.001]) {
		const { effects } = machine.step(
			machine.SCHEDULER_IDLE,
			command({ nowContextTime: now, processorLeadSec: lead, requestedContextTime })
		);
		assert.equal(effects[0].segment.atContextTime, horizon, `requested ${requestedContextTime}`);
	}
	const later = machine.step(
		machine.SCHEDULER_IDLE,
		command({ nowContextTime: now, processorLeadSec: lead, requestedContextTime: horizon + 1 })
	);
	assert.equal(later.effects[0].segment.atContextTime, horizon + 1);
	// A superseding command lands no later than the segment it replaces, never before the horizon.
	const { effects } = run([
		command({ nowContextTime: now, processorLeadSec: lead, requestedContextTime: now + 0.5 }),
		command({ nowContextTime: now + 0.1, processorLeadSec: lead, requestedContextTime: now + 2 })
	]);
	const segments = effects.filter((e) => e.kind === 'schedule').map((e) => e.segment);
	assert.equal(segments[1].atContextTime, now + 0.5);
	assert.ok(segments[1].atContextTime >= math.safeTransportScheduleTime(now + 0.1, lead));
});

test('the machine has no import of audio-engine.svelte.ts, Svelte runes, or Web Audio types', async () => {
	const source = readFileSync(new URL(`../../${MODULE}`, import.meta.url), 'utf8')
		.replace(/\/\*[\s\S]*?\*\//g, '')
		.replace(/^\s*\/\/.*$/gm, '');
	const imports = [...source.matchAll(/^import[^;]*from\s+'([^']+)'/gm)].map((m) => m[1]);
	assert.deepEqual(imports, ['./schedule-math']);
	assert.doesNotMatch(source, /\$(state|derived|effect|props)\b/);
	assert.doesNotMatch(source, /\b(Base)?Audio(Context|Node|Param|Buffer|WorkletNode)\b/);
	const bundle = await bundleTypeScriptModule(MODULE);
	const inputs = [...bundle.matchAll(/^\/\/ (\S+\.ts)$/gm)].map((m) => m[1]);
	assert.ok(inputs.includes(MODULE), 'the bundle names its inputs');
	for (const input of inputs) {
		assert.doesNotMatch(input, /audio-engine|\.svelte\.ts$/, `transitive import ${input}`);
	}
});
