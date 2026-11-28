/**
 * TaglistTreeView keeps a tag tree load failure distinct from an empty tree
 * (#13254, private-path-redacted, Goal). Rendered with
 * svelte/server at the prop boundary TaglistTree drives: a refresh that throws
 * sets `error`, a refresh that succeeds clears it and sets `catalog`.
 *
 * [if] the tag tree request succeeds with no nodes [then ⛔] the empty-state row shows, never the error row.
 * [if] the tag tree request fails [then ⛔] the error row shows, never the empty-state copy.
 * [if] a failed request is retried [then ⛔] a successful retry replaces the error with the tags.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

let ssr;

before(async () => {
	ssr = await loadSvelteSsrModule(
		[
			"export { default as TaglistTreeView } from '$lib/components/rb/browser/TaglistTreeView.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

const html = (props) =>
	ssr.render(ssr.TaglistTreeView, {
		props: { selectedId: null, onselect: () => {}, ...props }
	}).body;

const testIds = (body) => [...body.matchAll(/data-testid="([^"]+)"/g)].map((m) => m[1]);

test('a successful request with no tags renders the empty tree, not an error', () => {
	const body = html({ catalog: { catalog_revision: 'r1', tags: [] }, error: null });
	assert.deepEqual(testIds(body), ['taglists-empty']);
	assert.match(body, /No tags yet/);
	assert.doesNotMatch(body, /taglists unavailable/);
});

test('a failed request renders the error row, not the empty tree', () => {
	for (const catalog of [null, { catalog_revision: 'r1', tags: [] }]) {
		const body = html({ catalog, error: 'mytags_unavailable' });
		assert.deepEqual(testIds(body), ['taglists-error']);
		assert.match(body, /taglists unavailable/);
		assert.match(body, /title="mytags_unavailable"/);
		assert.doesNotMatch(body, /No tags yet/);
	}
});

test('a successful retry after a failure replaces the error with the tags', () => {
	const failed = html({ catalog: null, error: 'mytags_unavailable' });
	assert.deepEqual(testIds(failed), ['taglists-error']);
	const retried = html({
		catalog: { catalog_revision: 'r2', tags: [{ name: 'Warmup', track_count: 48 }] },
		error: null
	});
	assert.ok(!testIds(retried).includes('taglists-error'));
	assert.ok(testIds(retried).includes('taglist-row'));
	assert.match(retried, /Warmup/);
});
