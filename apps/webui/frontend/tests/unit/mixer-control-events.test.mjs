// SETREC-16799: the page logs mixer moves the Web Audio engine applies (SETREC-05 on Web Audio).
// [if] a mixer command is dispatched with a recording bound [then] one v2 row with the engine's id posts, [else stop].
// [if] a mixer id from the page differs from ENGINE_MIXER_CONTROL_IDS [then] broken.
// [if] a scheduled plan step (at_context_sec) is logged at dispatch time [then] broken.
// [if] performance-ipc logs a mixer move the Rust engine already took [then] broken.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const mixer = await loadTypeScriptModule('src/lib/sets/mixer-control-events.ts');
const recorder = await loadTypeScriptModule('src/lib/sets/control-event-recorder.ts');

const stamp = { sample: 96_000, sample_rate: 48_000 };
const WALL = '2026-11-23T12:00:00Z';

function engineMixerIds() {
	const py = readFileSync('../../../apps/sets/control_ids.py', 'utf8');
	const block = py.slice(
		py.indexOf('ENGINE_MIXER_CONTROL_IDS: Final'),
		py.indexOf('PAGE_MIXER_CONTROL_IDS: Final')
	);
	return new Set(block.match(/"(deck\.\d\.[a-z_.]+|mixer\.[a-z_]+)"/g).map((s) => s.slice(1, -1)));
}

test('[if] every page mixer command maps to an id [then] it is one of ENGINE_MIXER_CONTROL_IDS, [else stop].', () => {
	const engine = engineMixerIds();
	const commands = [
		{ type: 'crossfader', value: 0.5 },
		{ type: 'master_volume', value: 0.8 },
		{ type: 'master_mute', muted: true }
	];
	for (let deck = 1; deck <= 4; deck += 1) {
		commands.push(
			{ type: 'trim', deck, value: 0.5 },
			{ type: 'filter', deck, value: 0.5 },
			{ type: 'fader', deck, value: 1 }
		);
		commands.push({ type: 'assign', deck, assign: 'A' });
		for (const band of ['low', 'mid', 'high'])
			commands.push({ type: 'eq', deck, band, value: 0.5 });
	}
	for (const command of commands) {
		const { control } = mixer.mixerControlOf(command);
		assert.ok(engine.has(control), `${control} not in ENGINE_MIXER_CONTROL_IDS`);
	}
});

test('[if] an eq move is captured [then] the row carries id, value, deck, sample and source, [else stop].', () => {
	const [row] = mixer.eventsFromMixerCommand(
		{ type: 'eq', deck: 2, band: 'low', value: 0.1 },
		'agent-command',
		stamp,
		'sess',
		WALL
	);
	assert.deepEqual(
		{
			control: row.control,
			value: row.value,
			deck: row.deck,
			sample: row.sample,
			kind: row.kind,
			source: row.source
		},
		{ control: 'deck.2.eq.low', value: 0.1, deck: 2, sample: 96_000, kind: 'set', source: 'agent' }
	);
	const [xf] = mixer.eventsFromMixerCommand(
		{ type: 'crossfader', value: 0.7 },
		'user-ui',
		stamp,
		'sess',
		WALL
	);
	assert.equal(xf.control, 'mixer.crossfader');
	assert.equal('deck' in xf, false);
});

test('[if] a mixer command is a scheduled plan step [then] it is not a capture command, [else stop].', () => {
	assert.equal(
		mixer.isMixerCaptureCommand({
			type: 'fader',
			deck: 1,
			value: 1,
			at_context_sec: 3,
			step_id: 's'
		}),
		false
	);
	assert.equal(mixer.isMixerCaptureCommand({ type: 'fader', deck: 1, value: 1 }), true);
	assert.equal(mixer.isMixerCaptureCommand({ type: 'play', deck: 1 }), false);
});

test('[if] a recording is bound and the clock stamps [then] captureMixerCommand posts one row, [else stop].', async () => {
	const posts = [];
	recorder.resetControlEventRecorderForTest();
	const restore = recorder.installControlEventRecorderForTest({
		sampleClock: () => stamp,
		wallClock: () => WALL,
		post: async (events) => {
			posts.push(...events);
		}
	});
	recorder.bindControlEventSession('sess');
	await recorder.captureMixerCommand({ type: 'fader', deck: 1, value: 0.25 }, 'user-ui', 1000);
	restore();
	recorder.resetControlEventRecorderForTest();
	assert.equal(posts.length, 1);
	assert.equal(posts[0].control, 'deck.1.fader');
	assert.equal(posts[0].seq, 0);
});

test('[if] performance-ipc wires mixer capture [then] it runs only after the Rust engine declined the command, [else stop].', () => {
	const src = readFileSync('src/lib/rb/performance-ipc.svelte.ts', 'utf8');
	const rust = src.indexOf('if (await executeInRustEngine(command, pushToast)) {');
	const capture = src.indexOf('void captureMixerCommand(');
	assert.ok(
		rust > 0 && capture > rust,
		'captureMixerCommand must follow the Rust engine early return'
	);
});
