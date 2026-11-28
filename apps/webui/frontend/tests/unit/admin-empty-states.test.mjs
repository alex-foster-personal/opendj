// requirement: WEBUI-16202
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const states = await loadTypeScriptModule('src/lib/shell/admin-empty-states.ts');

test('if the Library wheel with tracks but no genres does not say it needs genres then broken', () => {
	const empty = states.wheelEmptyState({ total_tracks: 14, family_count: 0 });
	assert.equal(empty?.kind, 'no-genres');
	assert.match(empty.line, /genre/i);
	assert.match(empty.action, /Library/);
});

test('if the Library wheel with no tracks does not say the library is empty then broken', () => {
	assert.equal(states.wheelEmptyState({ total_tracks: 0, family_count: 0 })?.kind, 'no-tracks');
});

test('if the Library wheel with genre families still shows an empty state then broken', () => {
	assert.equal(states.wheelEmptyState({ total_tracks: 14, family_count: 3 }), null);
});

test('if Plugins with no catalog does not say no plugins are available yet then broken', () => {
	assert.match(states.pluginsEmptyLine(true), /^No plugins are available yet/);
	assert.match(states.pluginsEmptyLine(false), /^No plugins are available yet/);
	assert.doesNotMatch(states.pluginsEmptyLine(true), /\.py|no-trusted-key|signing/);
});
