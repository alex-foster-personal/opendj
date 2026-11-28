// requirement: EDGESAMP-15811
/**
 * The edit modal's own EQ and stems for a slot (owner, Mon 16 Nov 2026: "The edit modal doesn't
 * have stems / EQ for the track"), saved as the slot's vector through PATCH /slots/{id}.
 *
 * Regression lines:
 * - if an EQ change drops the other bands or the trim and filter then the sample's mix is lost
 * - if a stem toggle on a slot with no stems sends a partial stems object then the route refuses it
 * - if a track without stems shows live stem toggles then a DJ turns off parts that never play
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let mix;
let ssr;
before(async () => {
	mix = await loadTypeScriptModule('src/lib/player/sampler/sample-mix.ts');
	ssr = await loadSvelteSsrModule(
		[
			"export { default as EdgeWave } from '$lib/components/rb/sampler/EdgeWave.svelte';",
			"export { DEFAULT_WAVE } from '$lib/player/sampler/edge-wave';",
			"export * as ui from '$lib/player/sampler/sampler-store.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n'),
		{ css: 'injected' }
	);
});

const UNITY = { gain_db: 0, mute: false, solo: false };
const VECTOR = {
	trim_db: -6,
	eq_db: { low: -12, mid: 0, high: 3 },
	filter: 0.18,
	stems: {
		vocals: { gain_db: 0, mute: true, solo: false },
		drums: { gain_db: 3, mute: false, solo: false },
		bass: UNITY,
		inst: UNITY
	},
	key_shift_st: 2,
	master_tempo: false
};
const slot = (i, o = {}) => ({
	slot_id: `s${i}`,
	stable_id: `t${i}`,
	source: 'loop_hot_cue',
	cue_letter: 'A',
	in_ms: 0,
	out_ms: 8000,
	beats: 16,
	native_bpm: 124,
	key: '8A',
	energy: null,
	color: '#3fa7ff',
	title: `Track ${i}`,
	artist: 'Artist',
	name: null,
	description: '',
	vector: null,
	settings: {
		launch: 'bar',
		key: 'auto',
		tempo: 'match',
		mode: 'loop',
		repeat: 'loop',
		downbeat_offset: 0,
		level: 80
	},
	flags: { broken: false, remix: false, vocals: false, offline: false },
	peaks: { low: [0.5], mid: [0.4], high: [0.3] },
	stems_ready: false,
	stem_parts: null,
	...o
});

/** Load `slots` onto R; PATCH bodies are recorded in `patches` and echoed like the route. */
async function load(slots, patches = []) {
	const json = (body) => new Response(JSON.stringify(body), { status: 200 });
	ssr.ui.setSamplerFetch(async (url, init) => {
		const u = new URL(String(url));
		if (init?.method === 'PATCH') {
			const body = JSON.parse(String(init.body));
			patches.push(body);
			const cur = ssr.ui.sampler.slots.find((s) => s.slot_id === u.pathname.split('/').pop());
			return json({ ...cur, ...body });
		}
		if (u.pathname.endsWith('/slots'))
			return json({ slots, total: slots.length, skipped_no_grid: 0, rekordbox: 'ok' });
		return json(u.pathname.endsWith('/sets') ? { sets: [] } : { pins: [] });
	});
	await ssr.ui.loadSampler();
	ssr.ui.setEdgeSet('R', 0);
}

function renderMix() {
	const { body } = ssr.render(ssr.EdgeWave, {
		props: {
			edge: 'R',
			top: 28,
			height: 900,
			params: ssr.DEFAULT_WAVE,
			enabled: true,
			reduceMotion: true
		}
	});
	const at = body.indexOf('data-testid="edit-sample-mix"');
	assert.ok(at >= 0, 'the edit modal shows the mix rows');
	return body.slice(at);
}

/** The edit page's one-column channel strip (EDGESAMP-16448). */
function renderStrip() {
	const { body } = ssr.render(ssr.EdgeWave, {
		props: {
			edge: 'R',
			top: 28,
			height: 900,
			params: ssr.DEFAULT_WAVE,
			enabled: true,
			reduceMotion: true
		}
	});
	const at = body.indexOf('data-testid="edit-sample-strip"');
	assert.ok(at >= 0, 'the edit modal shows the channel strip');
	return body.slice(at);
}

test('an EQ change keeps every other field and holds the band to the deck range', () => {
	/** [if] low is set on a neutral slot, or -40 / +9 on a captured one [then] only that band changes, held to -26..+6, [else stop]. */
	const n = mix.vectorWithEq(null, 'low', -12);
	assert.deepEqual(n.eq_db, { low: -12, mid: 0, high: 0 });
	assert.equal(n.stems, null);
	const v = mix.vectorWithEq(VECTOR, 'mid', -40);
	assert.deepEqual(v.eq_db, { low: -12, mid: -26, high: 3 });
	assert.equal(mix.vectorWithEq(VECTOR, 'high', 9).eq_db.high, 6);
	assert.equal(v.trim_db, -6);
	assert.equal(v.filter, 0.18);
	assert.equal(v.key_shift_st, 2);
	assert.equal(v.master_tempo, false);
	assert.deepEqual(v.stems, VECTOR.stems);
	assert.throws(() => mix.vectorWithEq(null, 'low', Number.NaN), /must be a number/);
	assert.equal(mix.eqText(3), '+3 dB');
	assert.equal(mix.eqText(-12), '-12 dB');
});

test('a stem toggle sends all four parts and changes only the one', () => {
	/** [if] vocals go off on a slot with no stems [then] four unity parts with vocals muted; [if] vocals go on [then] the rest keep their state, [else stop]. */
	const off = mix.vectorWithStem(null, 'vocals', false);
	assert.deepEqual(Object.keys(off.stems), ['vocals', 'drums', 'bass', 'inst']);
	assert.equal(off.stems.vocals.mute, true);
	for (const p of ['drums', 'bass', 'inst']) assert.deepEqual(off.stems[p], UNITY);
	const on = mix.vectorWithStem(VECTOR, 'vocals', true);
	assert.equal(on.stems.vocals.mute, false);
	assert.deepEqual(on.stems.drums, VECTOR.stems.drums);
	assert.equal(VECTOR.stems.vocals.mute, true, 'the input vector is not changed');
	assert.equal(mix.stemOn(VECTOR, 'vocals'), false);
	assert.equal(mix.stemOn(null, 'drums'), true);
});

test('the modal shows the channel strip and live stem toggles on a track with stems', async () => {
	/** [if] s0 has a captured vector and stems [then] the strip's HI/MID/LOW knobs read +3/0/-12 dB, vocals off, drums on, reset shown, [else stop]. */
	await load([
		slot(0, { vector: VECTOR, stems_ready: true, stem_parts: ['vocals', 'drums', 'bass', 'inst'] })
	]);
	ssr.ui.openSlotEditor('s0', 'R');
	try {
		const m = renderMix();
		const strip = renderStrip();
		for (const [band, db] of [
			['high', '\\+3'],
			['mid', '0'],
			['low', '-12']
		])
			assert.match(
				strip,
				new RegExp(`data-band="${band}"[\\s\\S]*?aria-valuetext="${db}(\\.0)? dB`),
				`${band} knob reads ${db} dB`
			);
		assert.match(strip, /aria-label="Sample level"[^>]*aria-valuenow="80"/);
		assert.match(m, /aria-pressed="false"[^>]*data-part="vocals"/);
		assert.match(m, /aria-pressed="true"[^>]*data-part="drums"/);
		assert.doesNotMatch(m, /data-part="drums"[^>]*disabled|disabled[^>]*data-part="drums"/);
		assert.match(m, />Reset mix</);
		assert.doesNotMatch(m, /edit-sample-mix-no-stems/);
	} finally {
		ssr.ui.openSlotEditor(null);
	}
});

test('a track without stems shows the stem toggles off limits with the reason', async () => {
	/** [if] s1 has no stem-set and no vector [then] stem buttons are disabled, the reason shows and no reset is offered, [else stop]. */
	await load([slot(1)]);
	ssr.ui.openSlotEditor('s1', 'R');
	try {
		const m = renderMix();
		assert.equal(m.match(/<button[^>]*class="stem[^"]*"[^>]*disabled/g)?.length, 4);
		assert.match(m, /data-testid="edit-sample-mix-no-stems"[^>]*>This track has no stems yet/);
		assert.doesNotMatch(m, />Reset mix</);
	} finally {
		ssr.ui.openSlotEditor(null);
	}
});

test('a mix change reaches the slot route as a whole vector', async () => {
	/** [if] the low band is saved through updateSlot [then] PATCH carries the whole vector and the store shows it, [else stop]. */
	const patches = [];
	await load([slot(2)], patches);
	await ssr.ui.updateSlot('s2', { vector: mix.vectorWithEq(null, 'low', -8) });
	assert.equal(patches.length, 1);
	assert.deepEqual(patches[0].vector.eq_db, { low: -8, mid: 0, high: 0 });
	assert.deepEqual(Object.keys(patches[0].vector).sort(), [
		'eq_db',
		'filter',
		'key_shift_st',
		'master_tempo',
		'stems',
		'trim_db'
	]);
	assert.equal(ssr.ui.sampler.slots.find((s) => s.slot_id === 's2').vector.eq_db.low, -8);
});
