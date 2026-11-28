/**
 * `browser_select_playlist all <stable_id>` must fail when the track row is not there.
 *
 * Found Mon 16 Nov testing the installed build on silver: with the track's file absent
 * (row hidden), the order reported success while nothing was selected, because
 * `_selectPlaylistForOrder` calls `_revealTrack(stableId)` and drops its `false` return.
 * Agents read that as the track being selected and loaded the wrong thing.
 *
 * Seam: BrowserPanel.svelte has no extracted helper for this path, so this follows the
 * repo's existing source-shape test of the same order path (selection-lands.test.mjs).
 *
 * [if] the order names a stable_id whose row is not rendered [then] the order rejects with
 *   a reason naming that stable_id, [else ⛔] it reports success with nothing selected.
 *
 * Fixed Mon 16 Nov 2026: the order throws when the reveal finds no rendered row.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

function orderPathBody() {
	const panel = readFileSync(
		new URL('../../src/lib/components/rb/BrowserPanel.svelte', import.meta.url),
		'utf8'
	);
	const start = panel.indexOf('async function _selectPlaylistForOrder');
	assert.ok(start >= 0, '_selectPlaylistForOrder moved; re-point this test at the order path');
	const end = panel.indexOf('\n\t}\n', start);
	return panel.slice(start, end);
}

test('a reveal that finds no rendered row fails the order, naming the track', () => {
	/** [if] _revealTrack(stableId) returns false [then] the order throws naming the stable_id, [else stop]. */
	const body = orderPathBody();
	assert.doesNotMatch(
		body,
		/if \(stableId !== undefined\) _revealTrack\(stableId\);/,
		'calling _revealTrack and dropping its result is the bug'
	);
	assert.match(body, /!_revealTrack\(stableId\)/, 'the order must branch on a failed reveal');
	assert.match(
		body,
		/throw new Error\([^)]*\$\{stableId\}/,
		'the failure reason must name the stable_id'
	);
});
