import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

// LESSV-17204. Two LESS-view overlaps seen in the README capture (1728x1080):
// the right deck's long title ran under its BPM readout, and the two channel
// strips' STEM chip rows overlapped each other with the outer chips cut off.
// Both are CSS sizing rules, so this reads them back from the source.

const read = (rel) => readFileSync(fileURLToPath(new URL(rel, import.meta.url)), 'utf8');
const DECK_HEADER = read('../../src/lib/components/rb/deck/DeckHeader.svelte');
const CHANNEL_STRIP = read('../../src/lib/components/rb/mixer/ChannelStrip.svelte');

function ruleBody(source, selector) {
	const at = source.indexOf(`${selector} {`);
	assert.notEqual(at, -1, `rule ${selector} must exist`);
	return source.slice(at, source.indexOf('}', at));
}

test('LESSV-17204: deck title and artist are capped to .meta, so a mirrored deck ellipsizes', () => {
	assert.match(DECK_HEADER, /\.deck-header\.mirrored \.meta \{[^}]*align-items: flex-end/);
	for (const sel of ['\t.title', '\t.artist']) {
		assert.match(
			ruleBody(DECK_HEADER, sel),
			/max-width: 100%/,
			`${sel.trim()} needs max-width: 100%`
		);
		assert.match(ruleBody(DECK_HEADER, sel), /text-overflow: ellipsis/);
	}
});

test('LESSV-17204: the LESS STEM row cannot size the strip grid, so it wraps inside the strip', () => {
	const body = ruleBody(CHANNEL_STRIP, '.strip.less .stem-slot');
	assert.match(body, /contain: inline-size/);
	assert.match(body, /justify-self: stretch/);
	assert.match(
		ruleBody(CHANNEL_STRIP, '.strip.less .stem-slot :global(.stems)'),
		/flex-wrap: wrap/
	);
});

test('LYR-17204: on the Light skin the live lyric word uses the skin text colour, not white', () => {
	const lyric = read('../../src/lib/components/rb/deck/DeckLyricLine.svelte');
	assert.match(lyric, /:global\(html\[data-skin='light'\]\) \.dkl \{\s*--dkl-live: var\(--rb-text/);
});
