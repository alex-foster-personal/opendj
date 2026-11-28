/**
 * Issue #11511: a remounted /performance must not let the previous mount DELETE
 * the live mirror lease.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const SOURCE = readFileSync(
	fileURLToPath(new URL('../../src/lib/rb/ui-mirror.ts', import.meta.url)),
	'utf8'
);

test('the performance installer delegates remount cleanup to the shared owner', () => {
	assert.match(
		SOURCE,
		/return uiMirrorOwner.install\('performance', \(\) => startUiMirror\(leadership\)\)/
	);
});

test('a remounted performance installer closes the predecessor before starting and ignores stale disposal', async () => {
	const { createUiMirrorOwner } = await loadTypeScriptModule('src/lib/rb/ui-mirror-owner.ts');
	const owner = createUiMirrorOwner();
	const events = [];
	const first = owner.install('performance', () => {
		events.push('first:start');
		return async () => {
			events.push('first:delete');
		};
	});
	await new Promise((resolve) => setImmediate(resolve));
	const second = owner.install('performance', () => {
		events.push('second:start');
		return async () => {
			events.push('second:delete');
		};
	});
	await new Promise((resolve) => setImmediate(resolve));
	await first();
	assert.deepEqual(events, ['first:start', 'first:delete', 'second:start']);
	await second();
	assert.equal(events.at(-1), 'second:delete');
});
