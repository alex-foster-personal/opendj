import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { build } from './esbuild-tsconfig.mjs';
import { importBundledSource } from './import-bundled-source.mjs';

// Bundle the factory and helper together to preserve the real ApiError identity.
const bundled = await build({
	stdin: {
		contents: `
			export { readSupportId, supportIdFor, supportLine } from './src/lib/api/support-id.ts';
			export { apiErrorFrom } from './src/lib/api/errors.ts';
			export { mintErrorId } from './src/lib/rb/error-id.ts';
		`,
		resolveDir: fileURLToPath(new URL('../..', import.meta.url)),
		loader: 'ts'
	},
	bundle: true,
	format: 'esm',
	platform: 'node',
	write: false
});
const { readSupportId, supportIdFor, supportLine, apiErrorFrom, mintErrorId } =
	await importBundledSource(bundled.outputFiles[0].text, 'api-problem-support-id');

async function apiProblem(headers = {}) {
	return apiErrorFrom(
		new Response(
			JSON.stringify({
				detail: {
					code: 'CONFLICT',
					message: 'Conflicting update'
				}
			}),
			{ status: 409, headers }
		)
	);
}

for (const headerName of ['x-request-id', 'X-Request-Id']) {
	test(`a 409 ApiError uses the daemon id from ${headerName}`, async () => {
		const error = await apiProblem({ [headerName]: '3f2a9c0d4b5e' });
		const before = mintErrorId();
		assert.equal(readSupportId(error), '3f2a9c0d4b5e');
		assert.deepEqual(supportIdFor(error), { id: '3f2a9c0d4b5e', fromDaemon: true });
		assert.equal(supportLine(error), 'Support id: 3f2a9c0d4b5e');
		assert.equal(mintErrorId(), before + 1, 'daemon selection must not allocate a local id');
	});
}

for (const id of ['Ab0-xyZ9', 'Ab0-'.repeat(16)]) {
	test(`accepts a valid ${id.length}-character daemon id unchanged`, async () => {
		const error = await apiProblem({ 'x-request-id': id });
		assert.equal(readSupportId(error), id);
		assert.deepEqual(supportIdFor(error), { id, fromDaemon: true });
	});
}

for (const id of [
	undefined,
	'',
	'abcd efgh',
	'<script>alert(1)</script>',
	'abcd_efgh',
	'abcdefg',
	'a'.repeat(65)
]) {
	test(`missing or invalid daemon id ${JSON.stringify(id)} gets fresh local ids`, async () => {
		const error = await apiProblem(id === undefined ? {} : { 'x-request-id': id });
		assert.equal(readSupportId(error), null);
		const before = mintErrorId();
		const first = supportIdFor(error);
		const second = supportIdFor(error);
		assert.deepEqual(first, { id: `t-${before + 1}`, fromDaemon: false });
		assert.deepEqual(second, { id: `t-${before + 2}`, fromDaemon: false });
		assert.notEqual(first.id, second.id);
		assert.equal(supportLine(error), `Support id: t-${before + 3}`);
	});
}

test('non-ApiError thrown values cannot supply a daemon id and never throw', () => {
	for (const error of [
		new TypeError('Failed to fetch'),
		new Error('failure'),
		null,
		undefined,
		{
			name: 'ApiError',
			response: new Response(null, {
				headers: { 'x-request-id': '3f2a9c0d4b5e' }
			})
		}
	]) {
		assert.equal(readSupportId(error), null);
		const selected = supportIdFor(error);
		assert.match(selected.id, /^t-\d+$/);
		assert.equal(selected.fromDaemon, false);
		assert.match(supportLine(error), /^Support id: t-\d+$/);
	}
});
