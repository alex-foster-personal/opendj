// requirement: PERFMODE-16562
// [if] Gig handed its playing track to Library and no row is selected [then] the bar names that
//   track as playing from Gig and its stop says it stops that track [else stop]
// [if] the playing preview is one the DJ picked in Library before [then] the stop keeps the
//   "selected before" wording [else stop]
// [if] the carried track has no title [then] the bar still says it plays from Gig [else stop]
import assert from 'node:assert/strict';
import test from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const labels = await loadTypeScriptModule('src/lib/library/preview-other-label.ts');

test('a track Gig handed over is named as playing from Gig', () => {
	const got = labels.otherPreviewLabels({ stable_id: 'a', title: 'Blue Monday' }, 'a');
	assert.equal(got.playingFrom, 'Playing from Gig: Blue Monday');
	assert.equal(got.stop, 'Stop Blue Monday, playing from Gig');
});

test('a preview picked in Library keeps the selected-before wording', () => {
	const got = labels.otherPreviewLabels({ stable_id: 'a', title: 'Blue Monday' }, 'b');
	assert.equal(got.playingFrom, null);
	assert.equal(got.stop, 'Stop the preview of the track you selected before');
	assert.equal(labels.otherPreviewLabels(null, 'b').playingFrom, null);
});

test('an untitled carried track still says it plays from Gig', () => {
	const got = labels.otherPreviewLabels({ stable_id: 'a', title: null }, 'a');
	assert.equal(got.playingFrom, 'Playing from Gig: the track the decks were playing');
	assert.equal(got.stop, 'Stop the track playing from Gig');
});
