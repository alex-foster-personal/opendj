/**
 * OJ3: the OJ side panel's width (drag its left edge) and dock (OJ takes his own column), only on
 * the DJ's own action or an agent's oj_panel, remembered per computer.
 *
 * - if a dragged width escapes 300..760 px or 60% of the window then the app loses its room
 * - if oj_panel accepts a malformed order or an out-of-range width then agents can set what a DJ cannot
 * - if the width or the dock is not remembered, or a damaged value is not dropped, then it resets or breaks
 * - if the page query or mirror hides the panel state then agents cannot read it
 * - if Gig does not lay out beside a docked OJ then docking does nothing on Gig
 */
import assert from 'node:assert/strict';
import { before, beforeEach, test } from 'node:test';

import { readFrontendSource } from './engine-source.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

globalThis.location ??= { search: '' };

let guards;
let perf;
const store = new Map();
globalThis.localStorage = {
	getItem: (key) => (store.has(key) ? store.get(key) : null),
	setItem: (key, value) => store.set(key, String(value)),
	removeItem: (key) => store.delete(key)
};

before(async () => {
	guards = await loadTypeScriptModule('src/lib/rb/performance-ipc-guards.ts');
	perf = await loadTypeScriptModule('tests/unit/fixtures/oj-agent-entry.ts', {
		viteApiBase: 'https://oj.example.test'
	});
});

beforeEach(() => {
	store.clear();
	perf.setOjPanel({ width: null, docked: false });
	store.clear();
});

test('a dragged width stays inside 300..760 px and 60% of the window', () => {
	assert.equal(perf.clampOjPanelWidth(100, 1600), 300);
	assert.equal(perf.clampOjPanelWidth(5000, 1600), 760);
	assert.equal(perf.clampOjPanelWidth(900, 1000), 600);
	assert.equal(perf.clampOjPanelWidth(420.4, 1600), 420);
	assert.equal(perf.clampOjPanelWidth(500, 400), 300);
});

test('setOjPanel keeps a width and the dock, remembers both, and refuses a width out of bounds', () => {
	perf.setOjPanel({ width: 480 });
	perf.setOjPanel({ docked: true });
	assert.deepEqual({ ...perf.ojSidebar.panel }, { width: 480, docked: true });
	const kept = JSON.parse(store.get(perf.OJ_PLACES_STORAGE_KEY));
	assert.deepEqual([kept.panelWidth, kept.docked], [480, true]);
	assert.throws(() => perf.setOjPanel({ width: 120 }), RangeError);
	assert.throws(() => perf.setOjPanel({ width: Number.NaN }), RangeError);
	assert.deepEqual({ ...perf.ojSidebar.panel }, { width: 480, docked: true });
	perf.setOjPanel({ width: null });
	assert.equal(perf.ojSidebar.panel.width, null);
});

test('a stored width and dock come back on load; a width out of bounds is dropped', () => {
	store.set(perf.OJ_PLACES_STORAGE_KEY, JSON.stringify({ panelWidth: 520, docked: true }));
	perf.loadOjPlaces();
	assert.deepEqual({ ...perf.ojSidebar.panel }, { width: 520, docked: true });
	store.set(perf.OJ_PLACES_STORAGE_KEY, JSON.stringify({ panelWidth: 9000, docked: 'yes' }));
	perf.loadOjPlaces();
	assert.deepEqual({ ...perf.ojSidebar.panel }, { width: null, docked: false });
});

test('oj_panel parses strictly and sets the panel; the page query reads it back', async () => {
	assert.deepEqual(guards._parseCommand({ type: 'oj_panel', width: 480 }), {
		type: 'oj_panel',
		width: 480
	});
	assert.deepEqual(guards._parseCommand({ type: 'oj_panel', docked: true }), {
		type: 'oj_panel',
		docked: true
	});
	for (const bad of [
		{ type: 'oj_panel' },
		{ type: 'oj_panel', width: '480' },
		{ type: 'oj_panel', docked: 1 },
		{ type: 'oj_panel', width: 480, side: 'left' }
	])
		assert.throws(() => guards._parseCommand(bad), TypeError, JSON.stringify(bad));
	globalThis.window = {};
	const uninstall = perf.installPerformanceBrowserIpc();
	try {
		await perf.dispatchPerformanceCommand({ type: 'oj_panel', width: 500, docked: true });
		assert.deepEqual(perf.queryPerformanceState().oj.panel, { width: 500, docked: true });
		await assert.rejects(
			perf.dispatchPerformanceCommand({ type: 'oj_panel', width: 50 }),
			/300 to 760/
		);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('Gig lays out beside a docked OJ: its root ends where the docked column starts', () => {
	const page = readFrontendSource('src/routes/performance/+page.svelte');
	assert.match(page, /\.perf-root \{[^}]*right: var\(--assistant-docked-width, 0px\)/s);
	const mount = readFrontendSource('src/lib/components/assistant/AgentSidebarMount.svelte');
	assert.match(mount, /'--assistant-docked-width'/);
	assert.match(mount, /docked && open && !floating \? dockWidth : 0/);
});
