// [if] a deck plays toward a cue [then] the header shows bars.beats to the
// nearest cue ahead next to the clocks, and nothing for a gridless track or
// with no cue ahead (#9977)
//
// Regression lines:
// - if the readout ticks on its own timer then it drifts from the playhead
//   the clocks read
// - if the span renders without a guard then a gridless track shows an empty
//   or stale countdown
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const header = readFileSync(
	new URL('../../src/lib/components/rb/deck/DeckHeader.svelte', import.meta.url),
	'utf8'
);

test('cueCountdownText is derived from the playhead through the countdown module', () => {
	const derived = header.match(
		/const cueCountdown: CueCountdown \| null = \$derived\(\s*nextCueCountdown\(([^;]*)\)\s*\);/
	);
	assert.ok(derived, 'no $derived nextCueCountdown(...) in DeckHeader.svelte');
	assert.match(derived[1], /deck\.position_ms/);
	assert.match(
		header,
		/const cueCountdownText: string = \$derived\(formatCueCountdown\(cueCountdown\)\);/
	);
	assert.match(header, /from '\$lib\/rb\/cue-countdown'/);
	// The header has no timer of its own (none on main either): the countdown follows the playhead.
	assert.doesNotMatch(header, /setInterval\(|requestAnimationFrame\(/);
});

test('the cue-countdown span sits inside .clocks behind an if guard', () => {
	const clocks = header.slice(
		header.indexOf('<div class="clocks">'),
		header.indexOf('</div>', header.indexOf('<div class="clocks">'))
	);
	assert.match(
		clocks,
		/\{#if cueCountdownText\}\s*<span class="cue-countdown" title=\{cueCountdownTitle\}>\{cueCountdownText\}<\/span>\s*\{\/if\}/
	);
});
