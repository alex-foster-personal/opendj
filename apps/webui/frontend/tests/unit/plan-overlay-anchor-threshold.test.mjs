/** WAVEPLAN-7896d: pin the anchor-movement threshold and tempo-move suppression. */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const { buildPlanOverlay } = await loadTypeScriptModule('src/lib/rb/plan-overlay.ts');

const BAR_MS = 2000;
const IN_BAR_MS = 1600;
const clockGrid = Array.from({ length: 80 }, (_, bar) => bar * BAR_MS);
const inGrid = Array.from({ length: 80 }, (_, bar) => 300 + bar * IN_BAR_MS);

const ORDER = {
	clock: { deck: 1, stable_id: 'out' },
	incoming: { deck: 2, stable_id: 'in' },
	start_bar: 41,
	bars: 16,
	prepare: [
		{ type: 'seek', deck: 2, position_ms: 300 + 8 * IN_BAR_MS, exact: true },
		{ type: 'fader', deck: 2, value: 0 },
		{ type: 'eq', deck: 2, band: 'low', value: 0 }
	],
	events: [
		{ at_bar: -0.25, command: { type: 'play', deck: 2, playing: true, quantize: true } },
		{ at_bar: 0, ramp: { command: { type: 'fader', deck: 2 }, to: 1, over_bars: 8 } },
		{ at_bar: 4, ramp: { command: { type: 'filter', deck: 1 }, to: 0.2, over_bars: 8 } },
		{ at_bar: 8, command: { type: 'eq', deck: 1, band: 'low', value: 0 } },
		{ at_bar: 8, command: { type: 'eq', deck: 2, band: 'low', value: 0.5 } },
		{ at_bar: 8, ramp: { command: { type: 'fader', deck: 1 }, to: 0, over_bars: 8 } },
		{ at_bar: 16, command: { type: 'play', deck: 1, playing: false } }
	]
};

function input({ clockMs = 70_000, inMs, inPlaying = false, order = ORDER }) {
	return {
		order,
		channels: {
			1: { fader: 1, eq_low: 0.5, eq_mid: 0.5, eq_high: 0.5, filter: 0.5 },
			2: { fader: 0.8, eq_low: 0.5, eq_mid: 0.5, eq_high: 0.5, filter: 0.5 }
		},
		liveKnobs: false,
		clock: { stable_id: 'out', position_ms: clockMs, downbeats: clockGrid },
		incoming: { stable_id: 'in', position_ms: inMs, downbeats: inGrid, playing: inPlaying },
		gridBarsPerClockBar: 1
	};
}

test('an idle incoming deck 0.04 bars off its planned cue reports no anchor move', () => {
	const geometry = buildPlanOverlay(input({ inMs: 300 + (8 + 0.04) * IN_BAR_MS }));
	assert.deepEqual(
		geometry.decks.map((deck) => deck.unavailable),
		[null, null]
	);
	assert.equal(geometry.anchor_moved, null);
});

test('an idle incoming deck 0.06 bars off reports hundredths and preserves the planned bar', () => {
	const geometry = buildPlanOverlay(input({ inMs: 300 + (8 + 0.06) * IN_BAR_MS }));
	assert.deepEqual(geometry.anchor_moved, { planned_bar: 9, live_bar: 9.06, moved_bars: 0.06 });
});

test('a launched tempo-move plan suppresses a three-bar anchor move without changing the order', () => {
	const playingInput = input({
		clockMs: 42 * BAR_MS,
		inMs: 300 + 13 * IN_BAR_MS,
		inPlaying: true
	});
	const control = buildPlanOverlay(playingInput);
	assert.deepEqual(control.anchor_moved, { planned_bar: 9, live_bar: 12, moved_bars: 3 });

	const order = structuredClone(ORDER);
	order.events.push({ at_bar: 0, command: { type: 'tempo', deck: 2, ratio: 1.05 } });
	const before = structuredClone(order);
	const geometry = buildPlanOverlay({ ...playingInput, order });
	assert.deepEqual(
		geometry.decks.map((deck) => deck.unavailable),
		[null, null]
	);
	assert.equal(geometry.anchor_moved, null);
	assert.deepEqual(order, before);
});
