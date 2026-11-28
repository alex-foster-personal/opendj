/**
 * Issue #12958: Node subprocess the Python parity test uses as the open page.
 *
 *   ui-baseline  -- UI dispatch vs executeAgentOrder on a fresh install
 *   page-execute -- stdin JSON { kind, payload } from GET /commands/next
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { loadTypeScriptModule } from '../load-typescript.mjs';

const MASTER_MUTE = { type: 'master_mute', muted: true };

function installHostStubs() {
	const storage = new Map();
	globalThis.location ??= { search: '' };
	globalThis.localStorage = {
		getItem: (k) => (storage.has(k) ? storage.get(k) : null),
		setItem: (k, v) => storage.set(k, String(v)),
		removeItem: (k) => storage.delete(k),
		clear: () => storage.clear()
	};
	globalThis.window = { localStorage: globalThis.localStorage, setTimeout: (fn, ms) => setTimeout(fn, ms) };
	globalThis.document = {
		querySelectorAll: () => [],
		visibilityState: 'visible',
		documentElement: { dataset: {}, style: { setProperty() {}, removeProperty() {} } }
	};
	globalThis.fetch = async (input, init) => {
		const url = typeof input === 'string' ? input : input.url;
		if (url.includes('/api/v1/ui-prefs') && init?.method === 'PUT') {
			return { ok: true, status: 200, json: async () => JSON.parse(init.body) };
		}
		return { ok: false, status: 404, json: async () => ({}) };
	};
}

async function loadEntry() {
	installHostStubs();
	return loadTypeScriptModule('tests/unit/fixtures/performance-http-parity-entry.ts', {
		viteApiBase: 'https://performance-http-parity.example.test'
	});
}

async function runUiBaseline() {
	const entry = await loadEntry();
	const uninstall = entry.installPerformanceBrowserIpc();
	try {
		const uiAfter = await entry.dispatchPerformanceCommand(MASTER_MUTE);
		assert.equal(uiAfter.master.muted, true);
		const historyType = uiAfter.history.at(-1)?.type;
		assert.equal(historyType, 'master_mute');

		const agent = await entry.executeAgentOrder({ kind: 'single', payload: MASTER_MUTE });
		assert.equal(agent.steps[0]?.status, 'succeeded');
		assert.ok(agent.mirror_delta.changed && Object.keys(agent.mirror_delta.changed).length > 0);

		process.stdout.write(
			JSON.stringify({
				master_muted: entry.queryPerformanceState().master.muted,
				history_type: historyType,
				mirror_delta_via_agent_order: agent.mirror_delta
			})
		);
	} finally {
		uninstall();
	}
}

async function runPageExecute() {
	const raw = readFileSync(0, 'utf8').trim();
	const claim = JSON.parse(raw);
	const entry = await loadEntry();
	const uninstall = entry.installPerformanceBrowserIpc();
	try {
		const result = await entry.executeAgentOrder({ kind: claim.kind, payload: claim.payload });
		const state = entry.queryPerformanceState();
		const uiMirrorMaster = entry.buildUiMirror().master;
		process.stdout.write(
			JSON.stringify({
				steps: result.steps,
				mirror_delta: result.mirror_delta,
				master_muted: state.master.muted,
				ui_mirror_master: uiMirrorMaster
			})
		);
	} finally {
		uninstall();
	}
}

const sub = process.argv[2];
if (sub === 'ui-baseline') {
	await runUiBaseline();
} else if (sub === 'page-execute') {
	await runPageExecute();
} else {
	process.stderr.write(`usage: ${process.argv[1]} ui-baseline | page-execute\n`);
	process.exit(2);
}