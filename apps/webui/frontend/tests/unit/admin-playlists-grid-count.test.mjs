// requirement: WEBUI-16204
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const states = await loadTypeScriptModule('src/lib/shell/admin-empty-states.ts');

const inbox = { playlist_id: '_incoming', name: 'Inbox', vendor: 'system' };
const mine = (n) =>
	Array.from({ length: n }, (_, i) => ({ playlist_id: `p${i}`, name: `P${i}`, vendor: 'local' }));

test('if Inbox is the only playlist card then the grid counts 1 playlist', () => {
	assert.equal(states.playlistGridSummary([inbox]), '1 playlist');
});

test('if the grid includes Inbox then its count includes every card', () => {
	assert.equal(states.playlistGridSummary([inbox, ...mine(1)]), '2 playlists');
	assert.equal(states.playlistGridSummary([inbox, ...mine(2)]), '3 playlists');
});

test('if the grid has no Inbox then its count still pluralizes correctly', () => {
	assert.equal(states.playlistGridSummary(mine(1)), '1 playlist');
	assert.equal(states.playlistGridSummary(mine(3)), '3 playlists');
	assert.equal(states.playlistGridSummary([]), '0 playlists');
});
