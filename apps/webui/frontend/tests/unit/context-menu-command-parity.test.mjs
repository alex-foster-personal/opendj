// LIBM-14: every library context-menu action names a command with a real transport (issue #12290).
//
// [if] a registered library context action has no command id [then fail]
// [if] a library command id has no declared transport handler [then fail]
// [if] a registered library action does not map to a catalog handler [then fail]
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

const FRONTEND = fileURLToPath(new URL('../..', import.meta.url));
const REPO = fileURLToPath(new URL('../../../../..', import.meta.url));

let commands;
let registry;

before(async () => {
	commands = await loadTypeScriptModule('src/lib/context-menu/commands.ts');
	registry = await loadTypeScriptModule('src/lib/context-menu/registry.ts');
});

function performanceCommandTypes() {
	const source = readFileSync(`${FRONTEND}src/lib/rb/performance-ipc-types.ts`, 'utf8');
	const start = source.indexOf('export type PerformanceCommand =');
	assert.ok(start >= 0, 'PerformanceCommand union not found in performance-ipc-types.ts');
	const end = source.indexOf('\nexport ', start + 1);
	const block = source.slice(start, end);
	return new Set([...block.matchAll(/type: '([a-z0-9_]+)'/g)].map((m) => m[1]));
}

function openapiRoutes() {
	const spec = JSON.parse(readFileSync(`${REPO}apps/webui/openapi.json`, 'utf8'));
	const routes = new Set();
	for (const [path, ops] of Object.entries(spec.paths)) {
		for (const method of Object.keys(ops)) routes.add(`${method.toUpperCase()} ${path}`);
	}
	return routes;
}

function menuCommandHasTransportHandler(command, probe) {
	if (command.via === 'ipc') return probe.ipcTypes.has(command.type);
	return probe.httpRoutes.has(`${command.method} ${command.path}`);
}

const PERFORMANCE_CONTEXT_MENU_TARGET_KINDS = [
	'deck',
	'hot-cue',
	'waveform',
	'mixer-channel',
	'mixer-control',
	'stem',
	'perf-empty'
];

function libraryContributions() {
	const rows = [];
	for (const kind of registry.LIBRARY_CONTEXT_MENU_TARGET_KINDS) {
		const contributions = registry.MENU_CONTRIBUTIONS[kind];
		assert.ok(contributions, `MENU_CONTRIBUTIONS missing kind ${kind}`);
		for (const c of contributions) {
			rows.push({ kind, id: c.id, command: c.command });
		}
	}
	return rows;
}

test('LIBRARY_CONTEXT_MENU_TARGET_KINDS covers every library menu kind (negative control)', () => {
	const libraryKinds = new Set(registry.LIBRARY_CONTEXT_MENU_TARGET_KINDS);
	const performanceKinds = new Set(PERFORMANCE_CONTEXT_MENU_TARGET_KINDS);
	for (const kind of performanceKinds) {
		assert.ok(!libraryKinds.has(kind), `${kind} must not be in the library parity scope`);
	}
	const unclassified = Object.keys(registry.MENU_CONTRIBUTIONS).filter(
		(kind) => !libraryKinds.has(kind) && !performanceKinds.has(kind)
	);
	assert.deepEqual(unclassified, [], `unclassified context-menu kinds: ${unclassified.join(', ')}`);
	assert.ok(libraryKinds.has('track') && libraryKinds.has('library-source'));
	assert.ok(!libraryKinds.has('definitely-not-a-menu-kind'));
});

test('every registered library context action names a catalog command id', () => {
	const missing = [];
	for (const { kind, id, command } of libraryContributions()) {
		if (command === undefined || command === null || command === '') {
			missing.push(`${kind}/${id}: no command id`);
			continue;
		}
		if (!(command in commands.MENU_COMMANDS)) {
			missing.push(`${kind}/${id}: unknown command ${String(command)}`);
		}
	}
	assert.deepEqual(missing, []);
});

test('every library menu command id resolves to an IPC type or HTTP route', () => {
	const probe = { ipcTypes: performanceCommandTypes(), httpRoutes: openapiRoutes() };
	const missing = [];
	const seen = new Set();
	for (const { kind, id, command } of libraryContributions()) {
		if (!(command in commands.MENU_COMMANDS)) continue;
		if (seen.has(command)) continue;
		seen.add(command);
		const entry = commands.MENU_COMMANDS[command];
		if (!menuCommandHasTransportHandler(entry, probe)) {
			missing.push(`${kind}/${id} -> ${command} (${JSON.stringify(entry)})`);
		}
	}
	assert.deepEqual(missing, []);
});

test('the transport parser reads real union and openapi data (positive and negative controls)', () => {
	const types = performanceCommandTypes();
	const routes = openapiRoutes();
	assert.ok(types.has('load') && types.has('browser_select_playlist'));
	assert.ok(!types.has('definitely_not_a_command'));
	assert.ok(routes.has('POST /api/v1/tracks/{stable_id}:remove'));
	assert.ok(!routes.has('POST /api/v1/tracks/{stable_id}:definitely-not'));
	const probe = { ipcTypes: types, httpRoutes: routes };
	assert.equal(menuCommandHasTransportHandler({ via: 'ipc', type: 'load' }, probe), true);
	assert.equal(menuCommandHasTransportHandler({ via: 'ipc', type: 'missing_type' }, probe), false);
	assert.equal(
		menuCommandHasTransportHandler(
			{ via: 'http', method: 'POST', path: '/api/v1/tracks/{stable_id}:remove' },
			probe
		),
		true
	);
	assert.equal(
		menuCommandHasTransportHandler(
			{ via: 'http', method: 'POST', path: '/api/v1/tracks/{stable_id}:ghost' },
			probe
		),
		false
	);
});
