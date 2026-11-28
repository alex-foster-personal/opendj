/**
 * #14916 (the maintainer, Fri 13 Nov 2026): a loaded deck with no title yet is a valid
 * loading or untagged state. The waveform gutter's track summary names it by
 * file name (or "Untitled") instead of throwing, and keeps key and BPM.
 * Rendered with svelte's SSR renderer (load-svelte-ssr.mjs), not read as text.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

let ssr;

before(async () => {
	ssr = await loadSvelteSsrModule(
		[
			"export { default as WaveTrackSummary } from '$lib/components/rb/wave/WaveTrackSummary.svelte';",
			"export { default as WaveGutter } from '$lib/components/rb/wave/WaveGutter.svelte';",
			"export { storyDeckState } from '$lib/components/rb/deck/deck-story-fixtures';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

const summary = (over) =>
	ssr.render(ssr.WaveTrackSummary, { props: { deck: ssr.storyDeckState(over) } }).body;
const nameOf = (body) =>
	/class="wave-track-name[^"]*"[^>]*>\s*<span[^>]*>([^<]*)<\/span>/.exec(body)?.[1];

// REQ: DECKUX-14941
test('[if] a loaded deck has no title [then] the summary shows the file name, and "Untitled" with no path [else stop].', () => {
	const named = summary({ title: null, source_path: '/music/Lumen Fields - Night Drive.flac' });
	assert.equal(nameOf(named), 'Lumen Fields - Night Drive');
	assert.match(
		named,
		/class="wave-track-name[^"]*\bfallback\b/,
		'a file-name fallback is marked so it reads as not a title'
	);
	const untitled = summary({ title: null, source_path: null });
	assert.equal(nameOf(untitled), 'Untitled');
	assert.equal(
		nameOf(summary({ title: '   ', source_path: null })),
		'Untitled',
		'a blank tag is no title'
	);
	assert.equal(nameOf(summary({})), 'Night Drive (Extended Mix)', 'a real title is still shown');
});

// REQ: DECKUX-14941
test('[if] a deck with no title has a key and BPM [then] both still render in the summary [else stop].', () => {
	const body = summary({ title: null, source_path: null, key: '8A', bpm: 128, pitch: 1 });
	assert.match(body, /class="key[ "][^>]*>8A<\/span>/);
	assert.match(body, /class="bpm[ "][^>]*>128\.0<\/span>/);
});

// REQ: DECKUX-14941
test('[if] stable_id is null [then] the gutter mounts no summary, and the summary itself refuses to mount [else stop].', () => {
	const empty = ssr.storyDeckState({ stable_id: null, title: null, source_path: null });
	const gutter = ssr.render(ssr.WaveGutter, { props: { deck: empty, deckId: 1 } }).body;
	assert.doesNotMatch(gutter, /wave-track-summary/);
	const loaded = ssr.render(ssr.WaveGutter, {
		props: { deck: ssr.storyDeckState({ title: null }), deckId: 1 }
	}).body;
	assert.match(loaded, /wave-track-summary/);
	assert.throws(() => summary({ stable_id: null }), /mounted for an empty deck/);
});
