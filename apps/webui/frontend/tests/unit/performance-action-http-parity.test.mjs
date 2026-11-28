/**
 * Issue #12958: master_mute through the UI dispatcher matches executeAgentOrder.
 */
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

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
	globalThis.window = {
		localStorage: globalThis.localStorage,
		setTimeout: (fn, ms) => setTimeout(fn, ms)
	};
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

let entry;

test('master_mute UI dispatch and executeAgentOrder agree on serializable state', async () => {
	installHostStubs();
	entry = await loadTypeScriptModule('tests/unit/fixtures/performance-http-parity-entry.ts', {
		viteApiBase: 'https://performance-http-parity.example.test'
	});
	const uninstall = entry.installPerformanceBrowserIpc();
	try {
		const uiAfter = await entry.dispatchPerformanceCommand(MASTER_MUTE);
		assert.equal(uiAfter.master.muted, true);
		assert.equal(uiAfter.history.at(-1)?.type, 'master_mute');

		const agent = await entry.executeAgentOrder({ kind: 'single', payload: MASTER_MUTE });
		assert.equal(agent.steps[0]?.status, 'succeeded');
		assert.ok(agent.mirror_delta.changed && Object.keys(agent.mirror_delta.changed).length > 0);
		assert.equal(entry.queryPerformanceState().master.muted, true);
		const mirrorMaster = entry.buildUiMirror().master;
		assert.equal(mirrorMaster.muted, true);
	} finally {
		uninstall();
	}
});

afterEach(() => {
	delete globalThis.window;
	delete globalThis.document;
	delete globalThis.fetch;
});
