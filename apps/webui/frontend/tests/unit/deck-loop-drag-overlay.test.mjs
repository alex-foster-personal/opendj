import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

// #16295: the loop drag chip must float over the deck, not sit in the loop column flow,
// so the hot cue pads, jog wheel and play button do not move when a loop engages.
const SRC = fileURLToPath(new URL('../../src/lib/components/rb', import.meta.url));

function rule(source, selector) {
	const at = source.indexOf(`${selector} {`);
	assert.ok(at >= 0, `missing CSS rule ${selector}`);
	return source.slice(at, source.indexOf('}', at));
}

test('loop drag chip is positioned out of flow', () => {
	const chip = rule(
		readFileSync(`${SRC}/sampler/DeckLoopDragHandle.svelte`, 'utf8'),
		'\t.loop-drag'
	);
	assert.match(chip, /position:\s*absolute;/);
	assert.match(chip, /z-index:/);
});

test('loop column is the containing block for the chip', () => {
	const col = rule(readFileSync(`${SRC}/Deck.svelte`, 'utf8'), '\t.loop-col');
	assert.match(col, /position:\s*relative;/);
});
