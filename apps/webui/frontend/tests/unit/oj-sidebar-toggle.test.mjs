/** OJ-9477 / AISIDE-11839: the top bar OJ button, the oj_toggle command and the sidebar's motion gate. */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { readFrontendSource } from './engine-source.mjs';
import { fileURLToPath } from 'node:url';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let rules;
let state;
let guards;
let ipc;
let ssr;
let perf;

// The engine reads the page URL for ?extroute=; these tests run as a page with no query.
globalThis.location ??= { search: '' };

const SSR_ENTRY = [
	"export { default as OjTopBarButton } from '$lib/components/rb/OjTopBarButton.svelte';",
	"export { default as AgentSidebarMount } from '$lib/components/assistant/AgentSidebarMount.svelte';",
	"export { setOjSidebarOpen, setOjView, toggleOjSidebar } from '$lib/assistant/oj-sidebar.svelte';",
	"export { fakeAssistantProbe } from '$lib/assistant/status-probe.svelte';",
	"export { render } from 'svelte/server';"
].join('\n');

const FAKE_PROBE = fileURLToPath(new URL('./fake-assistant-status-probe.mjs', import.meta.url));

before(async () => {
	rules = await loadTypeScriptModule('src/lib/assistant/oj-sidebar-toggle.ts');
	state = await loadTypeScriptModule('src/lib/assistant/oj-sidebar.svelte.ts');
	guards = await loadTypeScriptModule('src/lib/rb/performance-ipc-guards.ts');
	ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');
	perf = await loadTypeScriptModule('tests/unit/fixtures/pairing-snapshot-entry.ts', {
		viteApiBase: 'https://pairing.example.test'
	});
	ssr = await loadSvelteSsrModule(SSR_ENTRY, {
		alias: { '$lib/assistant/status-probe.svelte': FAKE_PROBE }
	});
});

/** NEWUSER #16209: a new user with no model set up must still find OJ, so the button follows the flag only. */
test('if the OJ button hides while the assistant is unconfigured, unread or failing, or shows with the flag off, then broken', () => {
	assert.equal(rules.ojTopBarButtonVisible(true), true);
	assert.equal(rules.ojTopBarButtonVisible(false), false, 'flag off');
});

test('if a deck plays on /performance or reduced motion is on then the panel opens with no animation', () => {
	const base = { anyDeckPlaying: false, performanceVisible: true, reducedMotion: false };
	assert.equal(rules.ojSidebarAnimates(base), true);
	assert.equal(rules.ojSidebarAnimates({ ...base, anyDeckPlaying: true }), false);
	assert.equal(rules.ojSidebarAnimates({ ...base, reducedMotion: true }), false);
	assert.equal(
		rules.ojSidebarAnimates({ ...base, anyDeckPlaying: true, performanceVisible: false }),
		true,
		'a deck playing off /performance does not still the panel'
	);
});

test('if toggled twice then the shared sidebar state opens then closes', () => {
	assert.equal(state.ojSidebar.open, false);
	state.toggleOjSidebar();
	assert.equal(state.ojSidebar.open, true);
	state.toggleOjSidebar();
	assert.equal(state.ojSidebar.open, false);
});

test('if an agent sends oj_toggle then it parses, skips the deck queue and flips the sidebar', async () => {
	assert.deepEqual(guards._parseCommand({ type: 'oj_toggle' }), { type: 'oj_toggle' });
	assert.throws(() => guards._parseCommand({ type: 'oj_toggle', extra: 1 }));
	assert.equal(ipc.performanceCommandQueueScopes({ type: 'oj_toggle' }), null);
});

/** [if] an agent sends oj_toggle [then] the command result and the query both report oj.open flipped, [else stop]. */
test('if the performance query or the oj_toggle result hides the sidebar open state then broken', async () => {
	globalThis.window = {};
	const uninstall = perf.installPerformanceBrowserIpc();
	try {
		const before = perf.queryPerformanceState();
		const idle = { busy: false, held: 0, unread: 0 };
		const ojAt = (open, view) => ({
			open,
			view,
			icon: null,
			popover: null,
			panel: { docked: false, width: null },
			activity: idle,
			conversation: null
		});
		assert.deepEqual(before.oj, ojAt(false, 'closed'), 'closed at start');
		const opened = await perf.dispatchPerformanceCommand({ type: 'oj_toggle' });
		assert.deepEqual(
			opened.oj,
			ojAt(true, 'popover'),
			'the oj_toggle result reads back open, as the popover'
		);
		assert.deepEqual(perf.queryPerformanceState().oj, ojAt(true, 'popover'), 'the query agrees');
		assert.doesNotThrow(
			() => structuredClone(perf.queryPerformanceState().oj),
			'cloneable over IPC'
		);
		const closed = await perf.dispatchPerformanceCommand({ type: 'oj_toggle' });
		assert.deepEqual(closed.oj, ojAt(false, 'icon'), 'a second toggle minimises OJ to his icon');
	} finally {
		if (perf.queryPerformanceState().oj.open)
			await perf.dispatchPerformanceCommand({ type: 'oj_toggle' });
		uninstall();
		delete globalThis.window;
	}
});

test('if oj_toggle stops reaching the shared sidebar state then broken', async () => {
	const ipcSource = await readFrontendSource('src/lib/rb/performance-ipc.svelte.ts');
	assert.match(ipcSource, /command\.type === 'oj_toggle'\) \{\n\t\ttoggleOjSidebar\(\);/);
});

test('if the OJ button hides before the assistant reports configured, or ignores the open state, then broken', () => {
	const html = (props) =>
		ssr.render(ssr.OjTopBarButton, { props: { ontoggle: () => {}, ...props } }).body;
	const on = () => true;
	ssr.setOjSidebarOpen(false);
	ssr.fakeAssistantProbe.status = null;
	ssr.fakeAssistantProbe.statusError = null;
	assert.match(html({ isEnabled: on }), /oj-topbar-button/, 'still checking');
	ssr.fakeAssistantProbe.status = { configured: false };
	assert.match(html({ isEnabled: on }), /oj-topbar-button/, 'no model set up (#16209)');
	assert.doesNotMatch(html({ isEnabled: () => false }), /oj-topbar-button/, 'flag off');
	ssr.fakeAssistantProbe.status = { configured: true };
	const closed = html({ isEnabled: on });
	assert.match(closed, /data-testid="oj-topbar-button"/);
	assert.match(closed, /aria-label="Toggle OJ chat"/);
	assert.doesNotMatch(closed, /aria-label="Open OJ"/);
	assert.match(closed, /aria-pressed="false"/);
	ssr.setOjSidebarOpen(true);
	const opened = html({ isEnabled: on });
	assert.match(opened, /aria-label="Toggle OJ chat"/);
	assert.match(opened, /aria-pressed="true"/);
	ssr.fakeAssistantProbe.statusError = 'boom';
	assert.match(html({ isEnabled: on }), /oj-topbar-button/, 'status read failed');
	ssr.setOjSidebarOpen(false);
});

test('OJ-15592: if the top bar OJ button stops drawing his face, or animates, then broken', () => {
	ssr.setOjSidebarOpen(false);
	ssr.fakeAssistantProbe.status = { configured: true };
	ssr.fakeAssistantProbe.statusError = null;
	const html = ssr.render(ssr.OjTopBarButton, {
		props: { ontoggle: () => {}, isEnabled: () => true }
	}).body;
	assert.match(html, /aria-label="OJ"/);
	assert.match(html, /class="mouth/);
	assert.match(html, /class="oj-glass idle still/);
});

test('if the sidebar mount does not follow the shared open state then broken', () => {
	const html = (enabled) =>
		ssr.render(ssr.AgentSidebarMount, { props: { isEnabled: () => enabled } }).body;
	ssr.setOjView('closed');
	assert.equal(html(true).match(/aria-label="Open OJ"/g)?.length, 1, 'one root opener');
	assert.doesNotMatch(html(false), /assistant-tab/, 'flag off: no tab');
	ssr.toggleOjSidebar();
	assert.doesNotMatch(html(true), /assistant-tab/, 'opened by the shared toggle: tab hides');
	ssr.setOjSidebarOpen(false);
	assert.doesNotMatch(
		html(true),
		/assistant-tab/,
		'closed after opening: OJ stays as his icon, no tab'
	);
	ssr.setOjView('closed');
});
