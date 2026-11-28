/**
 * AUTOPLAY-16250: every AutoPlay fallback is recorded once, with its rung and why, for the mirror and the health read.
 *
 * [if] a fallback is noted [then] the record carries it with a new seq and one plain sentence [⛔️ if not]
 * [if] two fallbacks are noted [then] the second replaces the first with a higher seq [⛔️ if not]
 * [if] a rung is not one of the three [then] it is refused [⛔️ if accepted]
 * [if] the mirror is built [then] it publishes autoplay_fallback and each deck's duration_ms [⛔️ if either is missing]
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let log;

before(async () => {
	log = await loadTypeScriptModule('src/lib/rb/autoplay-fallback-log.ts');
});

test('[if] a fallback is noted [then] it is readable with a new seq and one plain sentence, [else stop]', () => {
	const realInfo = console.info;
	console.info = () => {};
	try {
		const at = new Date('2026-11-18T17:19:00Z');
		const first = log.noteAutoPlayFallback('plain_blend', 'decide answered 422', at);
		assert.deepEqual(log.readAutoPlayFallback(), first);
		assert.equal(first.at, '2026-11-18T17:19:00.000Z');
		assert.match(
			first.sentence,
			/^Auto DJ could not plan this mix \(decide answered 422\), so it blends/
		);
		const second = log.noteAutoPlayFallback('timed_fade', 'no beat grid on deck 1', at);
		assert.ok(
			second.seq > first.seq,
			'if a later fallback does not move seq then the bus never announces it, broken'
		);
		assert.equal(log.readAutoPlayFallback().rung, 'timed_fade');
		assert.throws(() => log.noteAutoPlayFallback('silence', 'x'), /unknown AutoPlay fallback rung/);
	} finally {
		console.info = realInfo;
	}
});

test('[if] the mirror is built [then] it publishes autoplay_fallback and deck duration_ms, [else stop]', () => {
	const source = readFileSync(
		fileURLToPath(new URL('../../src/lib/rb/ui-mirror.ts', import.meta.url)),
		'utf8'
	);
	assert.match(source, /autoplay_fallback: readAutoPlayFallback\(\)/);
	assert.match(source, /duration_ms: deck\.duration_ms/);
});

test('[if] the controller falls back [then] every rung has its writer, [else stop]', () => {
	const read = (path) =>
		readFileSync(fileURLToPath(new URL(`../../src/lib/rb/${path}`, import.meta.url)), 'utf8');
	assert.match(read('auto-play-early.svelte.ts'), /noteAutoPlayFallback\('plain_blend', reason\)/);
	assert.match(read('auto-play.svelte.ts'), /noteAutoPlayFallback\(\s*'timed_fade'/);
	assert.match(read('auto-play.svelte.ts'), /noteAutoPlayFallback\('handoff_failed', message\)/);
});
