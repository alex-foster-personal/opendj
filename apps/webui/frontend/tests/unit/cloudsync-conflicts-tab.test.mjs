/**
 * The /cloudsync Conflicts tab (issue #11304, parent #3868): pure decisions in
 * cloudsync-view.ts plus SSR renders of the props-only view, no DOM, no mocks.
 *
 * Regression one-liners:
 * - if /cloudsync?tab=conflicts resolves to any other tab then broken
 * - if a listed conflict row renders without both versions then broken
 * - if Keep both is enabled on a cue or any non-track non-playlist row then broken
 * - if the tab resolves without calling the HTTP resolve twin, or writes state locally, then broken
 * - if the tab does not re-read the list endpoint after a resolve then broken
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const VIEW_ENTRY = [
	"export { default as ConflictsView } from '$lib/components/cloudsync/CloudSyncConflictsTabView.svelte';",
	"export { render } from 'svelte/server';"
].join('\n');

const TAB_SRC = readFileSync(
	new URL('../../src/lib/components/cloudsync/CloudSyncConflictsTab.svelte', import.meta.url),
	'utf8'
);

let view;
let viewMod;
let ApiError;

before(async () => {
	view = await loadTypeScriptModule('src/lib/components/cloudsync/cloudsync-view.ts');
	viewMod = await loadSvelteSsrModule(VIEW_ENTRY);
	ApiError = (await loadTypeScriptModule('src/lib/api/client.ts')).ApiError;
});

function conflict(overrides = {}) {
	return {
		conflict_id: 'c1',
		kind: 'lww_overwrite',
		table: 'cues',
		primary_key: ['cue-1'],
		status: 'unresolved',
		this_version: {
			values: { position_ms: 1200, label: 'drop' },
			origin_device_id: 'gig-laptop',
			updated_at: '2026-11-20T10:00:00Z'
		},
		other_version: {
			values: { position_ms: 1350, label: 'drop' },
			origin_device_id: 'home-desk',
			updated_at: '2026-11-20T10:00:01Z'
		},
		...overrides
	};
}

function renderView(conflicts, extra = {}) {
	return viewMod.render(viewMod.ConflictsView, {
		props: {
			conflicts,
			loadError: null,
			resolveError: null,
			busyId: null,
			onRefresh: () => {},
			onResolve: () => {},
			...extra
		}
	}).body;
}

function rowHtml(html, conflictId) {
	const start = html.indexOf(`data-conflict-id="${conflictId}"`);
	assert.ok(start >= 0, `row ${conflictId} must render`);
	const end = html.indexOf('</article>', start);
	return html.slice(start, end);
}

function buttonTag(html, testId) {
	const match = html.match(new RegExp(`<button[^>]*data-testid="${testId}"[^>]*>`));
	assert.ok(match, `${testId} must render`);
	return match[0];
}

test('?tab=conflicts opens the Conflicts tab, labelled Conflicts', () => {
	const tab = view.cloudSyncTabFromUrl(new URL('http://127.0.0.1/cloudsync?tab=conflicts'));
	assert.equal(tab, 'conflicts');
	const entry = view.CLOUDSYNC_TABS.find((t) => t.id === 'conflicts');
	assert.equal(entry?.label, 'Conflicts');
});

test('keepBothAllowed is true only for tracks and playlists', () => {
	assert.equal(view.keepBothAllowed('tracks'), true);
	assert.equal(view.keepBothAllowed('playlists'), true);
	for (const table of ['cues', 'track_tags', 'playlist_tracks', '', 'Tracks']) {
		assert.equal(view.keepBothAllowed(table), false, table);
	}
});

test('choice ids match the resolve contract', () => {
	assert.deepEqual(
		view.CONFLICT_CHOICES.map((c) => [c.id, c.label]),
		[
			['keep_this', 'Keep this one'],
			['keep_other', 'Keep the other'],
			['keep_both', 'Keep both']
		]
	);
});

test('unresolvedConflicts drops resolved rows', () => {
	const rows = [conflict(), conflict({ conflict_id: 'c2', status: 'resolved' })];
	assert.deepEqual(
		view.unresolvedConflicts(rows).map((c) => c.conflict_id),
		['c1']
	);
});

test('conflictVersionLines lists every column plus device and time', () => {
	const lines = view.conflictVersionLines(conflict().this_version);
	assert.deepEqual(lines, [
		'label: drop',
		'position_ms: 1200',
		'from device: gig-laptop',
		'updated: 2026-11-20T10:00:00Z'
	]);
});

test('every listed row renders both versions', () => {
	const rows = [conflict(), conflict({ conflict_id: 'c2', table: 'tracks', kind: 'identity' })];
	const html = renderView(rows);
	for (const row of rows) {
		const block = rowHtml(html, row.conflict_id);
		assert.match(block, /data-testid="conflict-this-version"/);
		assert.match(block, /data-testid="conflict-other-version"/);
		assert.match(block, /position_ms: 1200/);
		assert.match(block, /position_ms: 1350/);
		assert.match(block, /from device: gig-laptop/);
		assert.match(block, /from device: home-desk/);
	}
});

test('Keep both is disabled on a cue row and enabled on tracks and playlists', () => {
	const cue = rowHtml(renderView([conflict()]), 'c1');
	assert.match(buttonTag(cue, 'conflict-keep-both'), /disabled/);
	assert.doesNotMatch(buttonTag(cue, 'conflict-keep-this'), /disabled/);
	assert.doesNotMatch(buttonTag(cue, 'conflict-keep-other'), /disabled/);
	for (const table of ['tracks', 'playlists']) {
		const html = rowHtml(renderView([conflict({ table })]), 'c1');
		assert.doesNotMatch(buttonTag(html, 'conflict-keep-both'), /disabled/, table);
	}
});

test('a busy row disables all three choices', () => {
	const html = rowHtml(renderView([conflict({ table: 'tracks' })], { busyId: 'c1' }), 'c1');
	for (const id of ['conflict-keep-this', 'conflict-keep-other', 'conflict-keep-both']) {
		assert.match(buttonTag(html, id), /disabled/, id);
	}
});

test('empty list reads No conflicts to review', () => {
	assert.match(renderView([]), /No conflicts to review\./);
});

test('the tab resolves through the HTTP twin only and re-lists afterwards', () => {
	const resolveBody = TAB_SRC.slice(TAB_SRC.indexOf('async function resolve('));
	const callAt = resolveBody.indexOf('resolveCloudSyncConflict(row.conflict_id, choice)');
	assert.ok(callAt >= 0, 'resolve must call the HTTP resolve twin');
	assert.ok(resolveBody.indexOf('await load()', callAt) > callAt, 'resolve must re-list after');
	assert.match(TAB_SRC, /choice === 'keep_both' && !keepBothAllowed\(row\.table\)/);
	assert.doesNotMatch(TAB_SRC, /conflicts\s*=\s*conflicts/);
	assert.doesNotMatch(TAB_SRC, /\.splice\(|\.filter\(\(c\) => c\.conflict_id/);
	const imports = [...TAB_SRC.matchAll(/from '([^']+)'/g)].map((m) => m[1]);
	assert.deepEqual(imports.sort(), [
		'$lib/api-cloudsync',
		'./CloudSyncConflictsTabView.svelte',
		'./cloudsync-view',
		'svelte'
	]);
});

test('resolveErrorSentence names the documented refusals', () => {
	const refused = new ApiError(409, 'CLOUDSYNC_KEEP_BOTH_REFUSED', 'refused', new Response());
	assert.match(view.resolveErrorSentence(refused), /only for tracks and playlists/);
	const unknown = new ApiError(404, 'CLOUDSYNC_CONFLICT_UNKNOWN', 'gone', new Response());
	assert.match(view.resolveErrorSentence(unknown), /no longer exists/);
	assert.match(view.resolveErrorSentence(new Error('boom')), /boom/);
});
