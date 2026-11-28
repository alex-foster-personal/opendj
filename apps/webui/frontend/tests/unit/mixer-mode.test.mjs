// requirement: MIXUX-15869
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { afterEach, test } from 'node:test';

import { FakeAudioContext } from './fixtures/fake-web-audio.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

// Issue #10119: Mixer Mode (internal or external) and the saved deck to
// output-pair map, replacing the ?extroute= URL opt-in as the default.

const mm = await loadTypeScriptModule('src/lib/rb/mixer-mode.ts');
const topology = await loadTypeScriptModule('src/lib/rb/audio-output-topology.ts');
const guards = await loadTypeScriptModule('src/lib/rb/performance-ipc-guards.ts');

const STORAGE_KEY = 'mdt.rb.ui-prefs.v1';

function _fakeWindow(raw) {
	const store = new Map();
	if (raw !== undefined) store.set(STORAGE_KEY, raw);
	globalThis.window = {
		localStorage: {
			getItem: (k) => (store.has(k) ? store.get(k) : null),
			setItem: (k, v) => store.set(k, v)
		}
	};
	return store;
}

afterEach(() => {
	delete globalThis.window;
});

const entries = (routing) => (routing === null ? null : [...routing]);

test('[if] the resolver is given a URL, a saved external map or neither [then] URL wins for the load, saved applies only in external mode, else null, [else stop].', () => {
	const saved = { 1: 1, 2: 7 };
	const cases = [
		// [search, mode, outputs, routing entries, source]
		['?extroute=1:3', 'external', saved, [[1, 3]], 'url'],
		['?extroute=1:3', 'internal', {}, [[1, 3]], 'url'],
		[
			'',
			'external',
			saved,
			[
				[1, 1],
				[2, 7]
			],
			'saved'
		],
		['', 'internal', saved, null, null],
		['', 'external', {}, null, null],
		[
			'?extroute=',
			'external',
			saved,
			[
				[1, 1],
				[2, 7]
			],
			'saved'
		]
	];
	for (const [search, mode, outputs, routing, source] of cases) {
		const got = mm.resolveExternalRouting({ search, mode, outputs });
		assert.deepEqual(entries(got.routing), routing, `${search} ${mode}`);
		assert.equal(got.source, source, `${search} ${mode}`);
	}
	assert.throws(
		() => mm.resolveExternalRouting({ search: '?extroute=1-1', mode: 'internal', outputs: {} }),
		/extroute: bad segment '1-1'/
	);
});

test('[if] a saved routing meets ?djio= at graph build [then] the topology still throws the mutual exclusion, [else stop].', () => {
	const ctx = new FakeAudioContext();
	const { routing } = mm.resolveExternalRouting({
		search: '',
		mode: 'external',
		outputs: { 1: 1 }
	});
	assert.throws(
		() =>
			topology.wireAudioOutputTopology({
				context: ctx,
				routing,
				profile: topology.parseDjOutputProfile('?djio=master12-cue34'),
				masterGain: ctx.createGain(),
				masterMuteGain: ctx.createGain(),
				masterDelay: ctx.createDelay(),
				headphoneDelay: ctx.createDelay()
			}),
		/extroute and djio are mutually exclusive/
	);
});

test('[if] a saved map has an even, repeated, out-of-range or non-deck entry [then] validation names the problem, [else stop].', () => {
	assert.equal(mm.externalOutputsProblem({ 1: 1, 2: 3, 3: 31 }), null);
	assert.match(mm.externalOutputsProblem({ 1: 2 }), /must be odd/);
	assert.match(mm.externalOutputsProblem({ 1: 3, 2: 3 }), /decks 1 and 2 share the pair USB 3\/4/);
	assert.match(mm.externalOutputsProblem({ 1: 33 }), /outside 1\.\.31/);
	assert.match(mm.externalOutputsProblem({ 1: 0 }), /outside 1\.\.31/);
	assert.match(mm.externalOutputsProblem({ 5: 1 }), /deck '5' is not 1-4/);
	assert.match(mm.externalOutputsProblem({ 1: 1.5 }), /must be an integer/);
	assert.match(mm.externalOutputsProblem([1]), /must be an object/);
	assert.deepEqual(mm.parseExternalOutputsSpec('2:3,1:1'), { 1: 1, 2: 3 });
	assert.deepEqual(mm.parseExternalOutputsSpec(''), {});
	assert.throws(() => mm.parseExternalOutputsSpec('1:2'), /must be odd/);
});

test('[if] a pair is beyond the output device channels [then] the view shows the needs-N-output-channels text, not a silent fallback, [else stop].', () => {
	assert.equal(mm.usbPairLabel(7), 'USB 7/8');
	assert.deepEqual(mm.externalPairChoices(6), [1, 3, 5]);
	const view = mm.mixerModeView({
		mode: 'external',
		outputs: { 1: 1, 2: 7 },
		active: null,
		activeSource: null,
		outputChannels: 4
	});
	assert.match(
		view.channel_error,
		/extroute needs 8 output channels but the current output device exposes 4/
	);
	// The graph build throws the same text.
	const before = FakeAudioContext.maxChannelCount;
	FakeAudioContext.maxChannelCount = 4;
	const ctx = new FakeAudioContext();
	FakeAudioContext.maxChannelCount = before;
	assert.throws(
		() =>
			topology.wireAudioOutputTopology({
				context: ctx,
				routing: new Map([[2, 7]]),
				profile: null,
				masterGain: ctx.createGain(),
				masterMuteGain: ctx.createGain(),
				masterDelay: ctx.createDelay(),
				headphoneDelay: ctx.createDelay()
			}),
		{ message: view.channel_error }
	);
	assert.equal(
		mm.mixerModeView({
			mode: 'external',
			outputs: { 1: 1 },
			active: null,
			activeSource: null,
			outputChannels: 8
		}).channel_error,
		null
	);
});

test('[if] the saved setting differs from the live graph [then] restart_required is true until the next build, and a URL load never asks, [else stop].', () => {
	const base = { mode: 'external', outputs: { 1: 1 }, outputChannels: 8 };
	assert.equal(
		mm.mixerModeView({ ...base, active: null, activeSource: null }).restart_required,
		true
	);
	assert.equal(
		mm.mixerModeView({ ...base, active: new Map([[1, 1]]), activeSource: 'saved' })
			.restart_required,
		false
	);
	assert.equal(
		mm.mixerModeView({
			...base,
			mode: 'internal',
			active: new Map([[1, 1]]),
			activeSource: 'saved'
		}).restart_required,
		true
	);
	assert.equal(
		mm.mixerModeView({ ...base, active: new Map([[1, 3]]), activeSource: 'url' }).restart_required,
		false
	);
	assert.deepEqual(
		mm.mixerModeView({ ...base, active: new Map([[1, 3]]), activeSource: 'url' }).active,
		{
			source: 'url',
			outputs: { 1: 3 }
		}
	);
	// Before the engine starts nothing is stale.
	assert.equal(
		mm.mixerModeView({ ...base, active: null, activeSource: null, outputChannels: null })
			.restart_required,
		false
	);
});

test('[if] the engine builds its graph [then] it reads the resolver there only (never on a setting change), [else stop].', () => {
	const src = readFileSync(
		new URL('../../src/lib/rb/audio-engine.svelte.ts', import.meta.url),
		'utf8'
	);
	const calls = src.match(/resolveExternalRouting\(/g) ?? [];
	assert.equal(calls.length, 1, 'one call site');
	const at = src.indexOf('resolveExternalRouting({');
	const build = src.lastIndexOf('wireAudioOutputTopology', at + 2000);
	assert.ok(build > at, 'the call feeds the topology wiring of the graph build');
	assert.doesNotMatch(src, /parseExternalRouting/);
});

test('[if] prefs load a blob without the fields, a valid one, or a malformed one [then] internal default, round trip, or a loud throw, [else stop].', async () => {
	_fakeWindow(JSON.stringify({ hide_broken_links: false }));
	let prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts');
	assert.equal(prefs.uiPrefs.mixer_mode, 'internal');
	assert.deepEqual(prefs.uiPrefs.external_outputs, {});

	const store = _fakeWindow(
		JSON.stringify({
			hide_broken_links: false,
			mixer_mode: 'external',
			external_outputs: { 1: 1, 2: 7 }
		})
	);
	prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts');
	assert.equal(prefs.uiPrefs.mixer_mode, 'external');
	assert.deepEqual({ ...prefs.uiPrefs.external_outputs }, { 1: 1, 2: 7 });
	prefs.setExternalOutputs({ 3: 5 });
	assert.deepEqual(JSON.parse(store.get(STORAGE_KEY)).external_outputs, { 3: 5 });
	assert.throws(() => prefs.setExternalOutputs({ 3: 4 }), /must be odd/);
	assert.deepEqual(
		JSON.parse(store.get(STORAGE_KEY)).external_outputs,
		{ 3: 5 },
		'a bad map writes nothing'
	);
	prefs.setMixerMode('internal');
	assert.equal(JSON.parse(store.get(STORAGE_KEY)).mixer_mode, 'internal');

	_fakeWindow(JSON.stringify({ hide_broken_links: false, mixer_mode: 'hardware' }));
	await assert.rejects(
		loadTypeScriptModule('src/lib/rb/prefs.svelte.ts'),
		/mixer_mode must be internal\|external/
	);
	_fakeWindow(
		JSON.stringify({
			hide_broken_links: false,
			mixer_mode: 'external',
			external_outputs: { 1: 3, 2: 3 }
		})
	);
	await assert.rejects(
		loadTypeScriptModule('src/lib/rb/prefs.svelte.ts'),
		/malformed prefs blob \(external_outputs: decks 1 and 2 share/
	);
});

test('[if] an agent sends mixer_mode [then] the bus parser takes mode, outputs or both and refuses the rest, [else stop].', () => {
	assert.deepEqual(
		guards._parseCommand({ type: 'mixer_mode', mode: 'external', outputs: '1:1,2:3' }),
		{
			type: 'mixer_mode',
			mode: 'external',
			outputs: '1:1,2:3'
		}
	);
	assert.deepEqual(guards._parseCommand({ type: 'mixer_mode', outputs: '' }), {
		type: 'mixer_mode',
		outputs: ''
	});
	assert.throws(() => guards._parseCommand({ type: 'mixer_mode' }), /needs mode/);
	assert.throws(
		() => guards._parseCommand({ type: 'mixer_mode', mode: 'hardware' }),
		/internal or external/
	);
	assert.throws(
		() => guards._parseCommand({ type: 'mixer_mode', outputs: { 1: 1 } }),
		/deck:usbLeft string/
	);
	assert.throws(
		() => guards._parseCommand({ type: 'mixer_mode', mode: 'internal', deck: 1 }),
		/unexpected fields: deck/
	);
});

// Issue #16021: the I/O panel dispatches the bus command, and djio/extroute precedence.

test('[if] a deck map is serialised to a spec [then] parseExternalOutputsSpec reads it back unchanged and {} gives an empty spec, [else stop].', () => {
	assert.equal(
		mm.externalOutputsSpec({ 3: 5, 1: 1 }),
		'1:1,3:5',
		'deck order, whatever the key order'
	);
	assert.equal(mm.externalOutputsSpec({}), '');
	for (const outputs of [{}, { 1: 1 }, { 2: 7, 4: 31 }, { 1: 3, 2: 1, 3: 5, 4: 7 }]) {
		assert.deepEqual(
			mm.parseExternalOutputsSpec(mm.externalOutputsSpec(outputs)),
			mm.validateExternalOutputs(outputs)
		);
	}
});

test('[if] saved mode is external with a map, external with an empty map, or internal [then] hasSavedExternalRouting is true, false, false, [else stop].', () => {
	assert.equal(mm.hasSavedExternalRouting({ mode: 'external', outputs: { 1: 1 } }), true);
	assert.equal(mm.hasSavedExternalRouting({ mode: 'external', outputs: {} }), false);
	assert.equal(mm.hasSavedExternalRouting({ mode: 'internal', outputs: { 1: 1 } }), false);
});

test('[if] the saved map meets a URL djio profile [then] precedence drops the saved map and flags it; a URL extroute with a profile passes through, and a null profile keeps the saved map, [else stop].', () => {
	const DJIO = 'master12-cue34';
	const saved = new Map([[1, 1]]);
	assert.deepEqual(
		topology.resolveOutputTopologyPrecedence({
			external: { routing: saved, source: 'saved' },
			profile: DJIO
		}),
		{ routing: null, source: null, profile: DJIO, saved_routing_yielded_to_djio: true }
	);
	const url = new Map([[1, 3]]);
	assert.deepEqual(
		topology.resolveOutputTopologyPrecedence({
			external: { routing: url, source: 'url' },
			profile: DJIO
		}),
		{ routing: url, source: 'url', profile: DJIO, saved_routing_yielded_to_djio: false },
		'an explicit URL contradiction stays for the builder to throw on'
	);
	assert.deepEqual(
		topology.resolveOutputTopologyPrecedence({
			external: { routing: saved, source: 'saved' },
			profile: null
		}),
		{ routing: saved, source: 'saved', profile: null, saved_routing_yielded_to_djio: false }
	);
});

test('[if] a controller asks for djio while a saved external map exists [then] djioRedirectTarget returns null, and without one it returns the djio URL, [else stop].', () => {
	const base = 'http://127.0.0.1:9427/performance';
	assert.equal(
		topology.djioRedirectTarget(base, 'master12-cue34', { savedExternalRouting: true }),
		null,
		'if a saved external map gains djio then the graph build throws - broken'
	);
	assert.equal(
		topology.djioRedirectTarget(base, 'master12-cue34', { savedExternalRouting: false }),
		`${base}?djio=master12-cue34`
	);
});

test('[if] the I/O panel edits Mixer Mode [then] it dispatches the mixer_mode command (the lifecycle lock gate) and never writes the prefs itself, [else stop].', () => {
	const src = readFileSync('src/lib/components/rb/mixer/ExternalMixerSection.svelte', 'utf8');
	assert.match(src, /runPerformanceCommandFromUi\(/);
	assert.match(src, /type: 'mixer_mode'/);
	assert.doesNotMatch(src, /setMixerMode\(|setExternalOutputs\(/);
	const ipc = readFileSync('src/lib/rb/performance-ipc.svelte.ts', 'utf8');
	assert.match(
		ipc,
		/command\.type === 'mixer_mode' \|\|/,
		'mixer_mode stays in the lock-gated list'
	);
});
