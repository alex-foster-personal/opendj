import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const m = await loadTypeScriptModule('src/lib/settings/panel-offset.ts');
const OVERLAY = readFileSync(
	fileURLToPath(new URL('../../src/lib/components/settings/SettingsOverlay.svelte', import.meta.url)),
	'utf8'
);
const BASE = { left: 300, top: 100, width: 400 };
const VIEW = { width: 1000, height: 800 };

// requirement: SETTINGS-16698
test('the panel viewport uses the layout size when no visual viewport exists', () => {
	assert.deepEqual(m.settingsPanelViewport(VIEW, null), VIEW);
});

// requirement: SETTINGS-16698
test('the panel viewport intersects layout and visual viewport dimensions independently', () => {
	assert.deepEqual(
		m.settingsPanelViewport(
			{ width: 1000, height: 800 },
			{ width: 700, height: 900 }
		),
		{ width: 700, height: 800 }
	);
	assert.deepEqual(
		m.settingsPanelViewport(
			{ width: 1000, height: 800 },
			{ width: 1200, height: 600 }
		),
		{ width: 1000, height: 600 }
	);
	assert.deepEqual(
		m.settingsPanelViewport(
			{ width: 1000, height: 800 },
			{ width: 700, height: 600 }
		),
		{ width: 700, height: 600 }
	);
	assert.deepEqual(
		m.settingsPanelViewport(
			{ width: 1000, height: 800 },
			{ width: 1200, height: 900 }
		),
		VIEW
	);
});

// requirement: MIXGRP-09
test('a move inside the window lands where it was asked', () => {
	assert.deepEqual(m.clampPanelOffset({ dx: 50, dy: -40 }, BASE, VIEW), { dx: 50, dy: -40 });
	assert.deepEqual(m.clampPanelOffset({ dx: 0, dy: 0 }, BASE, VIEW), { dx: 0, dy: 0 });
});

// requirement: MIXGRP-09
test('a move past any edge stops with 64 px still on screen, never above the top', () => {
	const keep = m.PANEL_KEEP_PX;
	assert.equal(keep, 64);
	assert.deepEqual(m.clampPanelOffset({ dx: 1e9, dy: 1e9 }, BASE, VIEW), {
		dx: VIEW.width - keep - BASE.left,
		dy: VIEW.height - keep - BASE.top
	});
	assert.deepEqual(m.clampPanelOffset({ dx: -1e9, dy: -1e9 }, BASE, VIEW), {
		dx: keep - BASE.width - BASE.left,
		dy: -BASE.top
	});
	assert.throws(() => m.clampPanelOffset({ dx: Number.NaN, dy: 0 }, BASE, VIEW), RangeError);
});

// requirement: MIXGRP-09
test('the header drag and the agent bridge share one placement rule (Sol P1, PR #6829)', () => {
	assert.match(
		OVERLAY,
		/function placePanel\(want: PanelOffset\): PanelOffset \{[\s\S]*?const viewport = settingsPanelViewport\([\s\S]*?clampPanelOffset\([\s\S]*?viewport\s*\)/
	);
	assert.match(OVERLAY, /function onHeadPointerMove[\s\S]*?placePanel\(\{ dx: panelDrag\.dx \+/);
	assert.match(OVERLAY, /attachSettingsPanel\(\{ offset: \(\) => \(\{ dx: panelDx, dy: panelDy \}\), place: placePanel \}\)/);
	assert.match(OVERLAY, /if \(panelEl === null\) throw new Error\('settings panel is not open'\)/);
	// The bridge is not owned by the lazily mounted component any more.
	assert.doesNotMatch(OVERLAY, /__mdtSettingsPanel =/);
	assert.doesNotMatch(OVERLAY, /const keep = 64/);
	const store = readFileSync(
		fileURLToPath(new URL('../../src/lib/settings/overlay.svelte.ts', import.meta.url)),
		'utf8'
	);
	assert.match(store, /import '\.\/panel-offset';/, 'the page-lifetime store no longer installs the bridge');
});

// requirement: MIXGRP-09
test('the bridge outlives the panel: closed calls throw the closed-panel error, open calls place it', () => {
	// Sol P1, PR #6829: unmounting the panel deleted the bridge, so a closed
	// call hit an undefined property instead of the documented error.
	const b = m.settingsPanelBridge;
	assert.throws(() => b.moveBy(10, 10), /settings panel is not open/);
	assert.throws(() => b.reset(), /settings panel is not open/);
	assert.deepEqual(b.offset(), { dx: 0, dy: 0 });
	let at = { dx: 0, dy: 0 };
	const detach = m.attachSettingsPanel({
		offset: () => at,
		place: (want) => (at = m.clampPanelOffset(want, BASE, VIEW))
	});
	assert.deepEqual(b.moveBy(20, -30), { dx: 20, dy: -30 });
	assert.deepEqual(b.moveBy(1e9, 0).dx, VIEW.width - m.PANEL_KEEP_PX - BASE.left, 'the bridge escaped the drag bounds');
	assert.deepEqual(b.reset(), { dx: 0, dy: 0 });
	detach();
	assert.throws(() => b.moveBy(1, 1), /settings panel is not open/, 'a detached panel still took moves');
	// A stale detach must not unhook a newer panel.
	const detach2 = m.attachSettingsPanel({ offset: () => at, place: (want) => (at = want) });
	detach();
	assert.deepEqual(b.moveBy(5, 5), { dx: 5, dy: 5 });
	detach2();
});

// requirement: MIXGRP-09
test('the overlay re-places the panel on window resize while open (issues #9321, #13171)', () => {
	assert.match(OVERLAY, /subscribeSettingsPanelResize\(window, window\.visualViewport, onResize\)/);
	assert.match(OVERLAY, /placePanel\(\{ dx: panelDx, dy: panelDy \}\)/);
	assert.match(OVERLAY, /if \(!settingsOverlay\.open \|\| panelEl === null\) return;/);
});

// requirement: SETTINGS-16698
test('the shipped resize subscription cleans up and re-registers across a close and reopen', () => {
	const makeTarget = () => {
		const listeners = new Map();
		return {
			listeners,
			addEventListener(type, listener) {
				listeners.set(type, listener);
			},
			removeEventListener(type, listener) {
				assert.equal(listeners.get(type), listener);
				listeners.delete(type);
			}
		};
	};
	const layout = makeTarget();
	const visual = makeTarget();
	let resizeCalls = 0;
	let cleanup = m.subscribeSettingsPanelResize(layout, visual, () => {
		resizeCalls += 1;
	});
	assert.equal(layout.listeners.size, 1, 'open registered the layout listener');
	assert.equal(visual.listeners.size, 1, 'open registered the visual listener');
	layout.listeners.get('resize')?.(new Event('resize'));
	visual.listeners.get('resize')?.(new Event('resize'));
	assert.equal(resizeCalls, 2);
	cleanup();
	assert.equal(layout.listeners.size, 0, 'closing removed the layout listener');
	assert.equal(visual.listeners.size, 0, 'closing removed the visual listener');

	const reopenedLayout = makeTarget();
	cleanup = m.subscribeSettingsPanelResize(reopenedLayout, null, () => {
		resizeCalls += 1;
	});
	assert.equal(reopenedLayout.listeners.size, 1, 'reopening registered a fresh layout listener');
	cleanup();
	assert.equal(reopenedLayout.listeners.size, 0, 'the reopened listener also cleaned up');

	assert.match(OVERLAY, /const reset = resetSettingsPanelState\(\)/);
	assert.match(OVERLAY, /panelDx = reset\.offset\.dx/);
	assert.match(OVERLAY, /panelDrag = reset\.drag/);
	assert.match(OVERLAY, /headDragging = reset\.dragging/);
	const reset = m.resetSettingsPanelState();
	assert.deepEqual(reset, { offset: { dx: 0, dy: 0 }, drag: null, dragging: false });
});

// requirement: SETTINGS-16698
test('[if] the visual viewport shrinks [then] the same placement rule keeps 64 px visible, [else stop].', () => {
	const visual = { width: 700, height: 500 };
	const viewport = m.settingsPanelViewport(VIEW, visual);
	const out = m.clampPanelOffset({ dx: 600, dy: 600 }, BASE, viewport);
	assert.deepEqual(out, { dx: 336, dy: 336 });
	assert.ok(viewport.width - (BASE.left + out.dx) >= m.PANEL_KEEP_PX);
	assert.ok(viewport.height - (BASE.top + out.dy) >= m.PANEL_KEEP_PX);
	assert.deepEqual(m.clampPanelOffset({ dx: 0, dy: -1e9 }, BASE, viewport).dy, -BASE.top);
});

// requirement: MIXGRP-09
test('clampPanelOffset replays a larger-viewport offset at a smaller viewport (issues #9321, #13171)', () => {
	const want = { dx: 600, dy: 600 };
	const smallView = { width: 700, height: 500 };
	const out = m.clampPanelOffset(want, BASE, smallView);
	assert.deepEqual(out, { dx: 336, dy: 336 });
	assert.ok(smallView.width - (BASE.left + out.dx) >= m.PANEL_KEEP_PX);
	assert.ok(smallView.height - (BASE.top + out.dy) >= m.PANEL_KEEP_PX);
});

// requirement: MIXGRP-09
test('clampPanelOffset keeps a shrink-clamped offset when the viewport expands again (issue #13171)', () => {
	const clamped = { dx: 336, dy: 336 };
	const out = m.clampPanelOffset(clamped, BASE, VIEW);
	assert.deepEqual(out, clamped);
	assert.ok(VIEW.width - (BASE.left + out.dx) >= m.PANEL_KEEP_PX);
	assert.ok(VIEW.height - (BASE.top + out.dy) >= m.PANEL_KEEP_PX);
});
