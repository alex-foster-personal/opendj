// requirement: EDGESAMP-15659
/**
 * Played-this-session marks on sampler tabs (owner, Mon 16 Nov 2026): green after a play,
 * paler as deck tracks go by, red after enough, with a mark shape so colour is never alone.
 *
 * Regression lines:
 * - if a slot played two deck tracks ago is not 'fresh' then the green fades too early
 * - if one deck load that pauses and plays again counts twice then marks age too fast
 * - if a played tab has a tint but no mark shape then colour is the only signal
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let p;
let ssr;
before(async () => {
	p = await loadTypeScriptModule('src/lib/player/sampler/sampler-played.ts');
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

test('tones step from fresh to fading to stale by deck tracks gone by', () => {
	/** [if] 0 to 2 tracks went by [then] fresh, 3 to 5 fading, 6 on stale, never played none, [else stop]. */
	assert.equal(p.playedTone(undefined, 9), 'none');
	for (const gone of [0, 1, 2]) assert.equal(p.playedTone(10, 10 + gone), 'fresh', String(gone));
	for (const gone of [3, 4, 5]) assert.equal(p.playedTone(10, 10 + gone), 'fading', String(gone));
	for (const gone of [6, 7, 40]) assert.equal(p.playedTone(10, 10 + gone), 'stale', String(gone));
	assert.deepEqual({ ...p.PLAYED_TONES }, { freshUpTo: 2, fadingUpTo: 5 });
	assert.match(p.playedToneText('fresh', 1), /1 deck track ago/);
	assert.match(p.playedToneText('stale', 6), /not used for a while/);
});

test('a deck load counts once, when it first plays; a reload counts again', () => {
	/** [if] a load plays, pauses, plays [then] +1; [if] a new load or reload plays [then] +1 each, [else stop]. */
	const t = p.createDeckTrackTally();
	t.observe(1, { stableId: 'a', loadGeneration: 1, playing: false });
	assert.equal(t.count, 0, 'loaded but not played');
	t.observe(1, { stableId: 'a', loadGeneration: 1, playing: true });
	t.observe(1, { stableId: 'a', loadGeneration: 1, playing: false });
	t.observe(1, { stableId: 'a', loadGeneration: 1, playing: true });
	assert.equal(t.count, 1);
	t.observe(2, { stableId: 'b', loadGeneration: 1, playing: true });
	t.observe(1, { stableId: 'a', loadGeneration: 2, playing: true });
	t.observe(3, { stableId: null, loadGeneration: 0, playing: true });
	assert.equal(t.count, 3);
});

test('played tabs render their tone class, a mark shape and a plain tooltip line', async () => {
	/** [if] s1 played 1 track ago, s2 4 ago, s3 7 ago [then] fresh tick, fading ring, stale cross; s0 unmarked, [else stop]. */
	const st = ssr.ui.sampler;
	const slot = (i) => ({
		slot_id: `s${i}`,
		color: '#3fa7ff',
		title: `Track ${i}`,
		artist: 'A',
		name: null,
		description: '',
		cue_letter: 'A',
		source: 'loop_hot_cue',
		native_bpm: 124,
		key: '8A',
		vector: null,
		in_ms: 0,
		out_ms: 8000,
		beats: 16,
		energy: null,
		stable_id: `t${i}`,
		flags: { broken: false, remix: false, vocals: false, offline: false },
		settings: {
			launch: 'bar',
			key: 'auto',
			tempo: 'match',
			mode: 'loop',
			repeat: 'loop',
			downbeat_offset: 0,
			level: 80
		},
		peaks: { low: [0.5], mid: [0.4], high: [0.3] },
		stems_ready: false,
		stem_parts: null
	});
	st.sets = [{ id: 'g1', name: 'G', description: '', items: [0, 1, 2, 3].map(slot) }];
	st.tracksGoneBy = 8;
	st.played = { s1: 7, s2: 4, s3: 1 };
	try {
		const { head, body } = ssr.render(ssr.EdgeWave, {
			props: {
				edge: 'R',
				top: 28,
				height: 800,
				params: ssr.DEFAULT_WAVE,
				enabled: true,
				reduceMotion: true
			}
		});
		const tab = (id) =>
			body.match(
				new RegExp(`<div class="wslot[^"]*"[^>]*data-slot-id="${id}"[\\s\\S]*?</span>`)
			)[0];
		assert.match(tab('s1'), /played-fresh/);
		assert.match(tab('s1'), /<path d="M1\.5 5\.2/);
		assert.match(tab('s2'), /played-fading/);
		assert.match(tab('s2'), /<circle/);
		assert.match(tab('s3'), /played-stale/);
		assert.match(tab('s3'), /M2 2l6 6/);
		assert.doesNotMatch(tab('s0'), /played-|edge-tab-played-mark/);
		assert.match(tab('s2'), /Played this session, 4 deck tracks ago/);
		const css = [...head.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)].map((m) => m[1]).join('\n');
		assert.match(css, /\.wslot\.played-fresh[^{]*\{[^}]*var\(--es-ok\)/);
		assert.match(css, /\.wslot\.played-stale[^{]*\{[^}]*var\(--es-bad\)/);
	} finally {
		st.sets = [];
		st.played = {};
		st.tracksGoneBy = 0;
	}
});
