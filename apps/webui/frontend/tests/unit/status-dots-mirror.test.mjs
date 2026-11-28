/**
 * HEALTH-16486: the ui-mirror publishes every bottom-bar status dot, so an agent reads the lights
 * the owner reads (Fri 20 Nov 2026: "lights seem pretty unreliable"; the dots had no mirror state).
 *
 * [if] the strip, the panel and the stem cache dot publish [then ⛔️] the mirror carries each dot's state, word and reason in screen order
 * [if] a reader edits what it read [then ⛔️] the next read must be unchanged
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

const mirror = await loadTypeScriptModule('src/lib/rb/status-dots-mirror.ts');
const tips = await loadTypeScriptModule('src/lib/rb/conn-dot-tips.ts');

test('if the status dots are published then the mirror reads each one with its state, word and reason', () => {
	mirror.publishConnStatusDots([
		tips.softDotTip({
			id: 'spotify',
			label: 'Spotify',
			up: false,
			detail: 'Spotify account not connected (optional)'
		}),
		tips.connTipFromHealthDot({ label: 'Backend', state: 'waiting', detail: 'engine starting up' })
	]);
	mirror.publishHealthStatusDots([
		{ label: 'Backend', state: 'complete', detail: 'engine online' },
		{ label: 'Library health', state: 'incomplete', detail: '415 broken links here' }
	]);
	mirror.publishStemCacheStatusDot({
		label: 'Stem cache disk',
		state: 'incomplete',
		detail: 'low disk'
	});
	const read = mirror.readStatusDotsMirror();
	assert.deepEqual(
		read.conn.map((row) => [row.id, row.state, row.word]),
		[
			['spotify', 'off', 'not set up'],
			['be', 'busy', 'busy, retrying']
		]
	);
	assert.match(read.conn[1].detail, /not offline/);
	assert.deepEqual(
		read.health.map((row) => [row.label, row.state]),
		[
			['Backend', 'complete'],
			['Library health', 'incomplete'],
			['Stem cache disk', 'incomplete']
		],
		'stem cache dot is last, as on screen'
	);
	read.health[0].state = 'error';
	assert.equal(mirror.readStatusDotsMirror().health[0].state, 'complete', 'reads are copies');
});

test('if the ui-mirror document omits status_dots then agents cannot read the lights', () => {
	const src = readFileSync(
		fileURLToPath(new URL('../../src/lib/rb/ui-mirror.ts', import.meta.url)),
		'utf8'
	);
	assert.match(src, /status_dots: readStatusDotsMirror\(\)/);
});
