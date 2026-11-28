/**
 * OJ-16243: every tool pill says what it did in plain words.
 *
 * [if] a pill shows a raw tool name, "Search library" for a read that searched nothing, or
 * "Deck command" without the command [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let labels;

before(async () => {
	labels = await loadTypeScriptModule('src/lib/assistant/agent-labels.ts');
});

const RAW = /[a-z]+_[a-z_]+|\(.*:.*\)/;

test('the crossfader at 0.5 reads as the middle', () => {
	assert.equal(labels.toolLabel('mixer_crossfader', { value: 0.5 }), 'Crossfader to the middle');
});

test('mixer, deck and FX tools name the deck and the move, never the tool', () => {
	const cases = [
		['mixer_fader', { deck: 1, value: 0.8 }, 'Deck 1 fader to 80%'],
		['mixer_eq', { deck: 2, band: 'low', value: 0 }, 'Cut the low EQ on deck 2'],
		['mixer_master_volume', { value: 0.7 }, 'Master volume to 70%'],
		['deck_beat_loop', { deck: 1, beats: 4 }, 'Loop 4 beats on deck 1'],
		['deck_hot_cue_trigger', { deck: 3, slot: 'B' }, 'Play hot cue B on deck 3']
	];
	for (const [name, args, want] of cases) assert.equal(labels.toolLabel(name, args), want);
	for (const name of [
		'deck_beat_loop',
		'deck_loop_exit',
		'deck_beat_jump',
		'deck_hot_cue_trigger',
		'fx_beat',
		'fx_color',
		'mixer_fader',
		'mixer_eq',
		'mixer_filter',
		'mixer_trim',
		'mixer_crossfader',
		'mixer_channel_cue',
		'mixer_master_volume'
	]) {
		for (const args of [{}, { deck: 1, value: 0.25, enabled: true, beats: 2, slot: 'A' }]) {
			const label = labels.toolLabel(name, args);
			assert.doesNotMatch(label, RAW, `${name} reads "${label}"`);
		}
	}
});

test('a library read says what it read', () => {
	assert.equal(
		labels.toolLabel('library_read', { path: '/api/v1/playlists/abc/sets' }),
		'Read the sets of a playlist'
	);
	assert.equal(
		labels.toolLabel('library_read', { path: '/api/v1/set-notes/scratch' }),
		'Read the Set notes'
	);
	assert.equal(
		labels.toolLabel('library_read', { path: '/api/v1/search?q=house' }),
		'Search the library'
	);
	assert.equal(labels.toolLabel('library_read', { path: '/api/v1/stems/abc/state' }), 'Read stems');
	assert.notEqual(
		labels.toolLabel('library_read', { path: '/api/v1/tracks?limit=5' }),
		'Search library'
	);
	assert.equal(labels.toolLabel('library_read', {}), 'Read the library');
});

test('a library write says what it changes, and a delete says delete', () => {
	assert.equal(
		labels.toolLabel('library_write', { method: 'POST', path: '/api/v1/playlists' }),
		'Change playlists'
	);
	assert.equal(
		labels.toolLabel('library_write', { method: 'DELETE', path: '/api/v1/tracks/x' }),
		'Delete from tracks'
	);
});

test('a deck command names the command it would run', () => {
	assert.equal(labels.toolLabel('command', { verb: 'play 2' }), 'Deck command: play 2');
	assert.equal(
		labels.toolLabel('command', {
			order: {
				kind: 'sequence',
				steps: [
					{ type: 'play', deck: 1 },
					{ type: 'load', deck: 2 }
				]
			}
		}),
		'Deck command: play deck 1, then load deck 2'
	);
	assert.notEqual(labels.toolLabel('command', {}), 'Deck command');
});

test('generic reads say what OJ is looking at', () => {
	assert.equal(labels.toolLabel('app_state', {}), 'Look at the decks and mixer');
	assert.equal(labels.toolLabel('status', {}), 'Check the engine');
});
