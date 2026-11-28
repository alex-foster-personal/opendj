// requirement: EDGESAMP-14955
/**
 * Issue #14912: the `sampler_reveal` bus command (agent parity for the reveal setting).
 *
 * Runs the real bus, prefs and ui-mirror in one graph; only the window, storage and
 * document are stubs.
 *
 * Regression lines:
 * - if the first run is not hold_option then the sampler is back to waking on every edge trip
 * - if an agent sends sampler_reveal then the pref, the query state and the published mirror all change together
 * - if the mode is not hover|hold_option then the command is refused and nothing changes
 */
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const storage = new Map();
const localStorage = {
	getItem: (k) => (storage.has(k) ? storage.get(k) : null),
	setItem: (k, v) => storage.set(k, v),
	removeItem: (k) => storage.delete(k),
	clear: () => storage.clear()
};
const saved = {};
let bus;
let uninstall;

before(async () => {
	for (const name of ['window', 'localStorage', 'location', 'document'])
		saved[name] = globalThis[name];
	globalThis.location ??= { search: '' };
	globalThis.localStorage = localStorage;
	globalThis.window = { localStorage };
	globalThis.document = {
		querySelectorAll: () => [],
		visibilityState: 'visible',
		documentElement: { dataset: {}, style: { setProperty() {}, removeProperty() {} } }
	};
	bus = await loadTypeScriptModule('tests/unit/fixtures/sampler-reveal-command-entry.ts', {
		viteApiBase: 'https://sampler-reveal-command.example.test'
	});
	uninstall = bus.installPerformanceBrowserIpc();
});

after(() => {
	uninstall?.();
	for (const [name, value] of Object.entries(saved)) {
		if (value === undefined) delete globalThis[name];
		else globalThis[name] = value;
	}
});

test('an agent sets sampler_reveal: the pref, the query state and the mirror change together', async () => {
	/** [if] an agent sends the sampler_reveal command [then] the pref and the ui-mirror change together, [else stop]. */
	assert.equal(bus.uiPrefs.sampler_reveal, 'hold_option', 'first run default');
	assert.equal(bus.buildUiMirror().sampler_reveal, 'hold_option');
	const after = await bus.dispatchPerformanceCommand({ type: 'sampler_reveal', mode: 'hover' });
	assert.equal(after.ui.sampler_reveal, 'hover');
	assert.equal(bus.uiPrefs.sampler_reveal, 'hover');
	assert.equal(bus.queryPerformanceState().ui.sampler_reveal, 'hover');
	assert.equal(bus.buildUiMirror().sampler_reveal, 'hover');
	assert.match([...storage.values()].join('\n'), /"sampler_reveal":"hover"/);
	await assert.rejects(
		bus.dispatchPerformanceCommand({ type: 'sampler_reveal', mode: 'always' }),
		/hover\|hold_option/
	);
	assert.equal(bus.uiPrefs.sampler_reveal, 'hover');
	await bus.dispatchPerformanceCommand({ type: 'sampler_reveal', mode: 'hold_option' });
	assert.equal(bus.buildUiMirror().sampler_reveal, 'hold_option');
});
