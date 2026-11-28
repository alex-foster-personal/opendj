import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const SSR_ENTRY = [
	"export { default as PlaylistArcStrip } from '$lib/components/rb/browser/PlaylistArcStrip.svelte';",
	"export { default as PlayItPanelView } from '$lib/components/PlayItPanelView.svelte';",
	"export { render } from 'svelte/server';"
].join('\n');

let mod;
let ssr;

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/playlist-arc-strip.ts');
	ssr = await loadSvelteSsrModule(SSR_ENTRY);
});

const polylines = (html, series) =>
	html.match(new RegExp(`<polyline[^>]*data-series="${series}"[^>]*>`, 'g')) ?? [];
const pointCount = (run) => run.split(' ').length;

const BPMS = [120, 125, 130, 136, 142, 150, 150, 148];
const solveRows = BPMS.map((bpm, i) => ({ bpm, energy: 4 + (i % 5), target_energy: 4 + (i % 5) }));

test('arcStripModel renders one energy and one BPM polyline over 8 positions and a dashed target for an 8-step solve', () => {
	const model = mod.arcStripModel(solveRows, 320, 64);
	assert.equal(model.positions, 8);
	assert.equal(model.energyRuns.length, 1);
	assert.equal(model.bpmRuns.length, 1);
	assert.equal(pointCount(model.energyRuns[0]), 8);
	assert.equal(pointCount(model.bpmRuns[0]), 8);
	assert.equal(model.targetRuns.length, 1);
	assert.equal(pointCount(model.targetRuns[0]), 8);
});

test('arcStripModel has no target line when no step has a target', () => {
	const omitted = BPMS.map((bpm) => ({ bpm, energy: 5 }));
	const nulls = BPMS.map((bpm) => ({ bpm, energy: 5, target_energy: null }));
	assert.equal(mod.arcStripModel(omitted, 320, 64).targetRuns, null);
	assert.equal(mod.arcStripModel(nulls, 320, 64).targetRuns, null);
});

test('arcStripModel readout says 25% when the steps drift 25 percent over 5 edges', () => {
	const up = [120, 125, 130, 136, 142, 150].map((bpm) => ({ bpm, energy: 5 }));
	assert.equal(mod.arcStripModel(up, 320, 64).driftLabel, 'Largest drift over 5 tracks: 25%');
	const down = [150, 145, 140, 135, 128, 120].map((bpm) => ({ bpm, energy: 5 }));
	assert.equal(mod.arcStripModel(down, 320, 64).driftLabel, 'Largest drift over 5 tracks: 20%');
});

test('arcStripModel breaks the energy line at a missing energy', () => {
	const rows = solveRows.map((row, i) => (i === 3 ? { ...row, energy: null } : row));
	assert.equal(mod.arcStripModel(rows, 320, 64).energyRuns.length, 2);
});

test('arcStripModel of no rows draws nothing', () => {
	assert.deepEqual(mod.arcStripModel([], 320, 64), {
		positions: 0,
		energyRuns: [],
		bpmRuns: [],
		targetRuns: null,
		driftLabel: null
	});
});

test('PlaylistArcStrip renders a dashed target line only, and the drift readout, for a solve with targets', () => {
	const { body } = ssr.render(ssr.PlaylistArcStrip, { props: { rows: solveRows } });
	assert.match(body, /data-testid="playlist-arc-strip"/);
	assert.match(body, /data-positions="8"/);
	assert.equal(polylines(body, 'target').length, 1);
	assert.equal(polylines(body, 'energy').length, 1);
	assert.equal(polylines(body, 'bpm').length, 1);
	assert.match(polylines(body, 'target')[0], /stroke-dasharray=/);
	assert.equal(body.match(/stroke-dasharray=/g).length, 1);
	assert.match(body, /<figcaption[^>]*>Largest drift over 5 tracks: 25%<\/figcaption>/);
});

test('PlaylistArcStrip renders no target line when no row has a target, and nothing for no rows', () => {
	const { body } = ssr.render(ssr.PlaylistArcStrip, {
		props: { rows: BPMS.map((bpm) => ({ bpm, energy: 5 })) }
	});
	assert.equal(polylines(body, 'target').length, 0);
	assert.doesNotMatch(body, /stroke-dasharray=/);
	const empty = ssr.render(ssr.PlaylistArcStrip, { props: { rows: [] } }).body;
	assert.doesNotMatch(empty, /playlist-arc-strip/);
});

test('PlayItPanelView renders the arc strip for the proposed order above the diff', () => {
	const ids = BPMS.map((_, i) => `t${i}`);
	const steps = solveRows.map((row, i) => ({
		...row,
		actual_energy: row.energy,
		artist: null,
		bpm_delta_pct: null,
		camelot_distance: null,
		key_camelot: null,
		position: i,
		stable_id: ids[i],
		title: `Track ${i}`,
		transition_hint: 'smooth'
	}));
	const result = {
		constraints_unmet: [],
		etag: 'e1',
		playlist_id: 'p1',
		previous_order: [...ids].reverse(),
		proposed_order: ids,
		solve_ms: 1,
		steps,
		unchanged: false,
		unscored_edges: 0
	};
	const noop = () => {};
	const { body } = ssr.render(ssr.PlayItPanelView, {
		props: {
			durationMin: 60,
			peakAtMin: null,
			peakPins: [],
			openerPins: [],
			closerPin: '',
			playlistTracks: [],
			solving: false,
			solveError: null,
			result,
			applying: false,
			applyError: null,
			applied: null,
			solve: noop,
			apply: noop,
			undo: noop
		}
	});
	const strip = body.indexOf('data-testid="playlist-arc-strip"');
	assert.ok(strip !== -1);
	assert.match(body, /data-positions="8"/);
	const diff = body.indexOf('tracks would move');
	assert.ok(diff !== -1 && strip < diff);
	assert.ok(strip < body.indexOf('class="preview'));
});
