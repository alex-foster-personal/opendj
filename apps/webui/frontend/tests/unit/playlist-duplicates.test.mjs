// requirement: LIBM-16878
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let playlistDuplicates;

before(async () => {
	({ playlistDuplicates } = await loadTypeScriptModule('src/lib/rb/playlist-duplicates.ts'));
});

const row = (stable_id, title, artist, duplicate_cluster) => ({
	stable_id,
	title,
	artist,
	duplicate_cluster
});

test('a "1A - " prefixed copy groups with the plain title, a different song does not', () => {
	const result = playlistDuplicates([
		row('a', 'Song', 'Artist'),
		row('b', '1A - Song', 'Artist'),
		row('c', 'Other Song', 'Artist')
	]);
	assert.deepEqual(result, { count: 1, groups: [['a', 'b']] });
});

test('two rows with different titles sharing a duplicate cluster form one group', () => {
	const result = playlistDuplicates([
		row('a', 'Alpha', 'One', 'c9'),
		row('b', 'Beta', 'Two', 'c9')
	]);
	assert.deepEqual(result, { count: 1, groups: [['a', 'b']] });
});

test('a remix suffix keeps a row distinct', () => {
	const result = playlistDuplicates([
		row('a', 'Song (Dub Mix)', 'Artist'),
		row('b', 'Song', 'Artist')
	]);
	assert.deepEqual(result, { count: 0, groups: [] });
});

test('untitled rows never group by identity', () => {
	const result = playlistDuplicates([row('a', null, 'Artist'), row('b', '', 'Artist')]);
	assert.deepEqual(result, { count: 0, groups: [] });
});

test('an untitled row still groups through a shared cluster; empty clusters never match', () => {
	const result = playlistDuplicates([
		row('a', null, 'Artist', 'c1'),
		row('b', 'Song', 'Artist', 'c1'),
		row('c', 'X', 'P', ''),
		row('d', 'Y', 'Q', '  ')
	]);
	assert.deepEqual(result, { count: 1, groups: [['a', 'b']] });
});

test('identity and cluster links merge transitively', () => {
	const result = playlistDuplicates([
		row('a', 'Song', 'Artist'),
		row('b', '6 - Song', 'Artist', 'k'),
		row('c', 'Elsewhere', 'Other', 'k')
	]);
	assert.deepEqual(result, { count: 2, groups: [['a', 'b', 'c']] });
});

test('three copies count two, the same stable id twice counts one, empty input counts zero', () => {
	assert.deepEqual(
		playlistDuplicates([row('a', 'Song', 'A'), row('b', 'Song', 'A'), row('c', 'Song', 'A')]),
		{ count: 2, groups: [['a', 'b', 'c']] }
	);
	assert.deepEqual(playlistDuplicates([row('a', 'Song', 'A'), row('a', 'Song', 'A')]), {
		count: 1,
		groups: [['a', 'a']]
	});
	assert.deepEqual(playlistDuplicates([]), { count: 0, groups: [] });
});

test('a featured-artist credit groups with the lead artist', () => {
	const result = playlistDuplicates([
		row('a', 'Song', 'Artist feat. X'),
		row('b', 'Song', 'Artist')
	]);
	assert.deepEqual(result, { count: 1, groups: [['a', 'b']] });
});

test('groups are ordered by their first row', () => {
	const result = playlistDuplicates([
		row('a', 'Two', 'A'),
		row('b', 'One', 'A'),
		row('c', 'One', 'A'),
		row('d', 'Two', 'A')
	]);
	assert.deepEqual(result.groups, [
		['a', 'd'],
		['b', 'c']
	]);
});
