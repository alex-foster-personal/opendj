// requirement: WEBUI-16156b
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const api = await loadTypeScriptModule('src/routes/play-analytics/analytics-api.ts', {
	viteApiBase: 'https://analytics.example.test'
});

test('if 0 plays over sessions with 25 short loads says nothing about why then broken', () => {
	const note = api.shortLoadsNote({ plays: 0, plays_below_min_audible: 25 }, { min_audible_s: 60 });
	assert.equal(
		note,
		'25 track loads played for less than 1 minute, so they are not counted as plays.'
	);
});

test('if the note shows when nothing was filtered out or the field is absent then broken', () => {
	assert.equal(
		api.shortLoadsNote({ plays: 3, plays_below_min_audible: 0 }, { min_audible_s: 60 }),
		null
	);
	assert.equal(
		api.shortLoadsNote({ plays: 0, plays_below_min_audible: null }, { min_audible_s: null }),
		null
	);
	assert.equal(
		api.shortLoadsNote({ plays: 2, plays_below_min_audible: 1 }, { min_audible_s: 30 }),
		'1 track load played for less than 30 seconds, so it is not counted as a play.'
	);
});
