// requirement: PERF-16763 (issue #11158, parent #325)
// [if] a view bypasses the typed dispatcher [then] stop, [else stop].
// [if] a registered view command is rejected by the real parser [then] stop, [else stop].
// [if] a view enables a performance IPC fork [then] stop, [else stop].
// [if] the fixture posts an untyped command body [then] the constraint test fails, [else stop].
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { before, test } from 'node:test';

import { readFrontendSource } from './engine-source.mjs';
import {
	auditPerfViewDescriptor,
	auditViewSource,
	auditViewSourceDetails,
	validatePerfViewDescriptor
} from './view-constraint-source.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

globalThis.location ??= { search: '' };

let registry;
let ipc;

const samples = {
	set_perf_view: { type: 'set_perf_view', view: 'waveform' },
	set_skin: {
		type: 'set_skin',
		ui_skin: 'default',
		wave_palette: 'rekordbox',
		wave_split_master: 'auto'
	},
	wave_zoom_step: { type: 'wave_zoom_step', direction: 'in', deck: 1 },
	seek: { type: 'seek', deck: 1, position_ms: 1_000, exact: true },
	fader: { type: 'fader', deck: 1, value: 0.5 },
	unload: { type: 'unload', deck: 1 },
	stem_mute: { type: 'stem_mute', deck: 1, stem: 'vocal', muted: true },
	stem_solo: { type: 'stem_solo', deck: 1, stem: 'vocal', solo: true }
};

before(async () => {
	registry = await loadTypeScriptModule('src/lib/rb/view-registry.ts');
	ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');
});

test('[if] registered view modules bypass the dispatcher [then] stop', () => {
	const entries = registry.listPerfViewRegistry();
	assert.equal(entries.find((entry) => entry.id === 'list')?.sourceModules.length, 0);
	assert.deepEqual(
		entries.filter((entry) => entry.sourceModules.length === 0).map((entry) => entry.id),
		['list']
	);
	const waveform = registry.getPerfViewEntry('waveform');
	assert.ok(waveform.sourceModules.includes('src/lib/components/rb/wave/WaveRow.svelte'));
	for (const entry of entries) {
		assert.deepEqual(
			auditPerfViewDescriptor(
				entry,
				(message) => ipc.parsePerformanceCommandForTest(message),
				readFrontendSource,
				samples
			),
			[],
			`${entry.id}: source audit failed`
		);
	}
});

test('[if] a view registers an unparseable command type [then] stop', () => {
	for (const entry of registry.listPerfViewRegistry()) {
		const errors = validatePerfViewDescriptor(
			entry,
			(message) => ipc.parsePerformanceCommandForTest(message),
			samples
		);
		assert.deepEqual(errors, [], `${entry.id}: ${errors.join(', ')}`);
		for (const type of entry.commandTypes) {
			const parsed = ipc.parsePerformanceCommandForTest(samples[type]);
			assert.equal(parsed.type, type, `${entry.id}:${type}`);
		}
	}
	assert.deepEqual(registry.PERF_VIEW_DISPATCHER_COMMAND_TYPES, ['set_perf_view', 'set_skin']);
	for (const type of registry.PERF_VIEW_DISPATCHER_COMMAND_TYPES) {
		const parsed = ipc.parsePerformanceCommandForTest(samples[type]);
		assert.equal(parsed.type, type);
	}
	assert.throws(
		() => ipc.parsePerformanceCommandForTest({ type: 'view_bypass_untyped' }),
		/unknown|must/i
	);
});

test('[if] a view descriptor permits an IPC fork [then] the shared validator rejects it', () => {
	const live = registry.getPerfViewEntry('phase-scope');
	for (const [label, mutation, expected] of [
		[
			'fork',
			{ flags: { ...live.flags, allowsForkPerformanceIpc: true } },
			'allows-fork-performance-ipc'
		],
		['missing module', { sourceModules: undefined }, 'source-modules'],
		[
			'unexplained empty source',
			{ sourceModules: [], noSourceModuleReason: null },
			'no-source-module-reason'
		],
		['unknown command', { commandTypes: ['view_bypass_untyped'] }, 'command:view_bypass_untyped'],
		['invalid known command payload', { commandTypes: ['seek'] }, 'command:seek']
	]) {
		const mutated = { ...live, ...mutation };
		const payloads =
			label === 'invalid known command payload'
				? { ...samples, seek: { ...samples.seek, position_ms: -1 } }
				: samples;
		const errors = validatePerfViewDescriptor(
			mutated,
			(message) => ipc.parsePerformanceCommandForTest(message),
			payloads
		);
		assert.ok(errors.includes(expected), `${label}: ${errors.join(', ')}`);
	}
	const missingSource = { ...live, sourceModules: ['src/lib/views/does-not-exist.svelte'] };
	assert.ok(
		auditPerfViewDescriptor(
			missingSource,
			(message) => ipc.parsePerformanceCommandForTest(message),
			(relativePath) => readFrontendSource(relativePath),
			samples
		).some((error) => error.startsWith('source:src/lib/views/does-not-exist.svelte:'))
	);
});

test('[if] a fixture mutates a view rule [then] its source violation is reported', async () => {
	const fixture = await readFile(
		new URL('./fixtures/alternate-view-command-fixture.ts', import.meta.url),
		'utf8'
	);
	assert.deepEqual(auditViewSource(fixture, 'alternate-view-command-fixture.ts'), []);
	const cases = [
		[
			"\nawait fetch('/api/v1/commands', { method: 'POST', body: JSON.stringify({ play: true }) });\n",
			'commands-post'
		],
		['\nconst endpoint = "/api/v1/commands"; void window.fetch(endpoint);\n', 'commands-post'],
		[
			"\nimport { dispatchPerformanceCommand } from '$lib/rb/performance-ipc.svelte';\nawait dispatchPerformanceCommand({ play: true });\n",
			'untyped-dispatch'
		],
		[
			"\nimport { _parseCommand } from '$lib/rb/performance-ipc-guards';\n_parseCommand({ type: 'play' });\n",
			'performance-ipc-fork'
		],
		[
			"\nimport { engine } from '$lib/rb/audio-engine.svelte';\nengine.play(1);\n",
			'engine-mutation'
		],
		[
			"\nimport { getDeckState as readDeck } from '$lib/components/rb/wave/engine-accessor';\nconst deck = readDeck(1); deck.playing = true;\n",
			'engine-mutation'
		],
		[
			"\nimport * as accessor from '$lib/components/rb/wave/engine-accessor';\naccessor.getDeckState(1).playing = true;\n",
			'engine-mutation'
		],
		[
			"\nconst copied = await import('$lib/rb/performance-ipc-copy.svelte');\ncopied.dispatch({ type: 'play' });\n",
			'performance-ipc-fork'
		],
		["\nconst el = document.body; el.style.setProperty('--rb-red', 'blue');\n", 'rb-red-restyle'],
		[
			'\nconst _parseCommand = (value: unknown) => value; _parseCommand({});\n',
			'parse-command-fork'
		],
		[
			'\nconst token = "--rb-red"; document.body.style.setProperty(token, "var(--rb-red)");\n',
			'rb-red-restyle'
		],
		[
			"\nimport * as ipc from '$lib/rb/performance-ipc.svelte'; ipc.dispatchPerformanceCommand({ play: true });\n",
			'untyped-dispatch'
		],
		[
			"\nimport { dispatchPerformanceCommand } from '$lib/rb/performance-ipc.svelte'; dispatchPerformanceCommand({ type: 'not-a-command' });\n",
			'untyped-dispatch'
		],
		[
			"\nimport { dispatchPerformanceCommand } from '$lib/rb/performance-ipc.svelte'; const unknownCommand = getCommand(); dispatchPerformanceCommand(unknownCommand);\n",
			'untyped-dispatch'
		],
		[
			"\nimport { dispatchPerformanceCommand, type PerformanceCommand } from '$lib/rb/performance-ipc.svelte'; function go(command: PerformanceCommand) { return dispatchPerformanceCommand(command); }\n",
			'clean'
		],
		[
			"\nimport { dispatchPerformanceCommand, type PerformanceCommand } from '$lib/rb/performance-ipc.svelte'; const castCommand = ({ type: 'seek' } as PerformanceCommand); dispatchPerformanceCommand(castCommand);\n",
			'untyped-dispatch'
		]
	];
	for (const [addition, expected] of cases) {
		const hits = auditViewSource(fixture + addition, 'alternate-view-command-fixture.ts');
		if (expected === 'clean') assert.deepEqual(hits, []);
		else assert.ok(hits.includes(expected), `${expected}: ${hits.join(', ')}`);
	}
	const svelteBypass =
		'<button on:click={() => fetch("/api/v1/commands", { method: "POST" })} style="--rb-red: var(--rb-red)">x</button>';
	const svelteHits = auditViewSource(svelteBypass, 'alternate-view-bypass.svelte');
	assert.ok(svelteHits.includes('commands-post'), svelteHits.join(', '));
	assert.ok(svelteHits.includes('rb-red-restyle'), svelteHits.join(', '));
});

test('[if] positive source controls stay in use [then] the audit remains clean', () => {
	const clean = `
// fetch('/api/v1/commands', { method: 'POST' }) and _parseCommand are forbidden only as executable calls.
const docs = 'https://example.test/api/v1/commands';
import { getDeckState, DECK_IDS } from '$lib/rb/audio-engine.svelte';
fetch('/api/v1/tracks/1/lyrics');
getDeckState(DECK_IDS[0]);
const colour = 'var(--rb-red)';
`;
	assert.deepEqual(auditViewSource(clean, 'positive-control.ts'), []);
	const svelte = `<script lang="ts">const endpoint = '/api/v1/tracks/1/lyrics'; fetch(endpoint);</script><div style="color: var(--rb-red)">ok</div>`;
	assert.deepEqual(auditViewSource(svelte, 'positive-control.svelte'), []);
	const event = `<script lang="ts">
import { getDeckState, DECK_IDS } from '$lib/rb/audio-engine.svelte';
const endpoint = '/api/v1/tracks/1/lyrics';
</script><button on:click={() => { getDeckState(DECK_IDS[0]); fetch(endpoint); }}>ok</button>`;
	assert.deepEqual(auditViewSource(event, 'positive-event.svelte'), []);
	const details = auditViewSourceDetails(
		"\nconst endpoint = '/api/v1/commands'; fetch(endpoint);\n",
		'diagnostic.ts'
	);
	assert.equal(details[0].fileName, 'diagnostic.ts');
	assert.equal(details[0].id, 'commands-post');
	assert.equal(details[0].line, 2);
});

test('[if] a mutated fixture descriptor is registered with live rows [then] the shared validator rejects it', async () => {
	const fixture = await readFile(
		new URL('./fixtures/alternate-view-command-fixture.ts', import.meta.url),
		'utf8'
	);
	const live = registry.getPerfViewEntry('phase-scope');
	const fixtureEntry = {
		...live,
		id: 'fixture-view',
		sourceModules: ['fixture-view.ts'],
		commandTypes: ['set_perf_view'],
		noSourceModuleReason: null
	};
	const entries = [...registry.listPerfViewRegistry(), fixtureEntry];
	const sources = new Map([['fixture-view.ts', fixture]]);
	const readSource = (relativePath) =>
		sources.get(relativePath) ?? readFrontendSource(relativePath);
	for (const entry of entries.slice(0, -1)) {
		assert.deepEqual(
			auditPerfViewDescriptor(
				entry,
				(message) => ipc.parsePerformanceCommandForTest(message),
				readSource,
				samples
			),
			[],
			entry.id
		);
	}
	assert.deepEqual(
		auditPerfViewDescriptor(
			fixtureEntry,
			(message) => ipc.parsePerformanceCommandForTest(message),
			readSource,
			samples
		),
		[],
		'fixture view'
	);
	const bypassed = fixture.replace(
		'runPerformanceCommandFromUi(command)',
		"fetch('/api/v1/commands', { method: 'POST', body: JSON.stringify(command) })"
	);
	sources.set('fixture-view.ts', bypassed);
	const errors = auditPerfViewDescriptor(
		fixtureEntry,
		(message) => ipc.parsePerformanceCommandForTest(message),
		readSource,
		samples
	);
	assert.ok(
		errors.some((error) => error.includes('source:fixture-view.ts:commands-post')),
		errors.join(', ')
	);
});
