import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import { before, test } from 'node:test';

import {
	SCHEDULE_DECK_SERIAL_ANCHOR,
	engineBlockAfter,
	readFrontendSource
} from './engine-source.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

/**
 * #15373 (#11130 part 3) - the audio engine applies scheduler machine effects;
 * scheduler-machine.ts is the only place a transport schedule revision is allocated.
 *
 * Regression lines:
 * - if audio-engine.svelte.ts allocates a schedule revision itself then broken
 * - if any transport runtime file keeps a revision counter outside scheduler-machine.ts then broken
 * - if _scheduleDeckSerial stops routing through the scheduler machine's step() then broken
 * - if a resolvedContextTime is not used verbatim, or one below the horizon takes a revision, then broken
 */

const MACHINE = 'src/lib/player/transport/scheduler-machine.ts';
const REVISION_COUNTER =
	/\+\+\s*[\w.[\]]*[Rr]evision\b|[\w.\]]*[Rr]evision\s*(\+\+|\+=|-=)|[\w.\]]*nextScheduleRevision\s*=(?!=)|[\w.]*[Rr]evision\s*\+\s*1\b/;

const TRANSPORT_RUNTIME_FILES = [
	'src/lib/rb/audio-engine.svelte.ts',
	'src/lib/rb/deck-runtime.ts',
	'src/lib/rb/graph-rebuild-retry-controller.ts',
	'src/lib/rb/deck-channel-graph.ts',
	'src/lib/rb/stem-live-handoff.ts',
	...readdirSync(new URL('../../src/lib/player/transport/', import.meta.url))
		.filter((name) => name.endsWith('.ts'))
		.map((name) => `src/lib/player/transport/${name}`)
		.filter((path) => path !== MACHINE)
];

let machine;

before(async () => {
	machine = await loadTypeScriptModule(MACHINE);
});

test('no transport runtime file keeps a revision counter outside scheduler-machine.ts', () => {
	for (const path of TRANSPORT_RUNTIME_FILES) {
		const match = readFrontendSource(path).match(REVISION_COUNTER);
		assert.equal(match, null, `${path} allocates a revision itself: ${match?.[0]}`);
	}
});

test('the revision-counter pattern catches the machine and the old engine counter', () => {
	assert.match(readFrontendSource(MACHINE), REVISION_COUNTER);
	assert.match('const revision = ++rt.nextScheduleRevision;', REVISION_COUNTER);
	assert.match('rt.nextScheduleRevision = 0;', REVISION_COUNTER);
});

test('_scheduleDeckSerial routes the revision through the scheduler machine before the processor ack', () => {
	const body = engineBlockAfter(SCHEDULE_DECK_SERIAL_ANCHOR);
	const stepAt = body.indexOf('stepScheduler(rt.scheduler,');
	assert.ok(stepAt >= 0, '_scheduleDeckSerial no longer calls the scheduler machine');
	assert.ok(
		body.includes('rt.scheduler = transition.state;'),
		'machine state is not stored per deck'
	);
	assert.ok(
		body.includes('resolvedContextTime: effectiveWhen'),
		'engine time is not handed to the machine'
	);
	const scheduleAt = body.indexOf('await processor.schedule(');
	assert.ok(
		scheduleAt >= 0 && stepAt < scheduleAt,
		'revision must move before the processor acknowledges'
	);
});

function command(over = {}) {
	return {
		type: 'command',
		command: { kind: 'play', positionSec: 10, tempoRatio: 1 },
		nowContextTime: 5,
		processorLeadSec: 0.02,
		requestedContextTime: null,
		...over
	};
}

test('resolvedContextTime is used verbatim, even after a pending segment (ramp tail)', () => {
	const first = machine.step(machine.SCHEDULER_IDLE, command({ resolvedContextTime: 5.5 }));
	assert.equal(first.state.scheduled.atContextTime, 5.5);
	const tail = machine.step(first.state, command({ resolvedContextTime: 5.8 }));
	assert.equal(tail.state.scheduled.atContextTime, 5.8);
	assert.equal(tail.state.revision, 2);
	assert.deepEqual(
		tail.effects.map((effect) => effect.kind),
		['schedule'],
		'a later segment does not cancel an earlier pending one'
	);
});

test('a resolved time at or before the pending start cancels it', () => {
	const first = machine.step(machine.SCHEDULER_IDLE, command({ resolvedContextTime: 5.5 }));
	const next = machine.step(first.state, command({ resolvedContextTime: 5.5 }));
	assert.deepEqual(next.effects[0], { kind: 'cancel', revision: 1 });
	assert.equal(next.effects[1].segment.revision, 2);
});

test('a resolved time below the safety horizon is refused and takes no revision', () => {
	const refused = machine.step(machine.SCHEDULER_IDLE, command({ resolvedContextTime: 4 }));
	assert.equal(refused.state, machine.SCHEDULER_IDLE);
	assert.equal(refused.effects.length, 1);
	assert.equal(refused.effects[0].kind, 'refuse');
	const nonFinite = machine.step(
		machine.SCHEDULER_IDLE,
		command({ resolvedContextTime: Number.NaN })
	);
	assert.equal(nonFinite.effects[0].kind, 'refuse');
});

test('applySchedulerCommandEffects returns the scheduled segment and fails loudly on anything else', () => {
	const first = machine.step(machine.SCHEDULER_IDLE, command({ resolvedContextTime: 5.5 }));
	const next = machine.step(first.state, command({ resolvedContextTime: 5.5 }));
	assert.equal(machine.applySchedulerCommandEffects(next.effects, 'deck A').revision, 2);
	const refused = machine.step(machine.SCHEDULER_IDLE, command({ resolvedContextTime: 4 }));
	assert.throws(
		() => machine.applySchedulerCommandEffects(refused.effects, 'deck A'),
		/deck A command refused/
	);
	assert.throws(
		() =>
			machine.applySchedulerCommandEffects(
				[{ kind: 'publish-position', revision: 1, positionSec: 0 }],
				'deck A'
			),
		/publish-position/
	);
	assert.throws(() => machine.applySchedulerCommandEffects([], 'deck A'), /produced no segment/);
});
