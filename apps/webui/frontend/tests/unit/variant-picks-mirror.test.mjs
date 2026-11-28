/**
 * @pytest.mark.requirement VARIANT-16356b
 * [if] the UI mirror publishes variant_picks_export [then] agents read dwell like Settings export, [else stop ⛔️]
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

test('buildUiMirror publishes variant_picks_export with export shape', async () => {
	const { buildUiMirror } = await loadTypeScriptModule('src/lib/rb/ui-mirror.ts');
	globalThis.document = { querySelectorAll: () => [] };
	try {
		const mirror = buildUiMirror();
		const payload = mirror.variant_picks_export;
		assert.equal(typeof payload, 'object');
		assert.notEqual(payload, null);
		assert.equal(payload.rater, 'maintainer');
		assert.equal(typeof payload.exported_at, 'string');
		assert.ok(Array.isArray(payload.picks));
		assert.equal(typeof payload.dwell_s, 'object');
	} finally {
		delete globalThis.document;
	}
});
