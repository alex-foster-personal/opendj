// requirement: WEBUI-16156b
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const api = await loadTypeScriptModule('src/routes/dedup/dedup-api.ts');

test('if Dedup Review requests artwork for a member whose file is missing (404 every load) then broken', () => {
	assert.equal(api.dedupArtworkRequestable({ file_exists: false }), false);
	assert.equal(api.dedupArtworkRequestable({ file_exists: true }), true);
});
