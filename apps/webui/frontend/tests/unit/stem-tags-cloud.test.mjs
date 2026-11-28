// requirement: STEMS-14944
// The library Stems column shows stems that exist only in the cloud stem index.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

const ENTRY = [
	"export { default as StemTags } from '$lib/components/rb/browser/StemTags.svelte';",
	"export { render } from 'svelte/server';",
	"export * as cell from '$lib/rb/stem-cell';",
	"export { libraryRowHoverTitle } from '$lib/components/rb/browser/browser-row-wire';",
	"export { minorIssuesFor } from '$lib/rb/track-minor-issues';"
].join('\n');

let mod;

before(async () => {
	mod = await loadSvelteSsrModule(ENTRY);
});

const READY = {
	status: 'ready',
	model: 'htdemucs',
	preset: 'balanced',
	overlap: 0.25,
	shifts: 1,
	format: 'flac',
	total_bytes: 3 * 1024 * 1024,
	groups: {
		V: { bytes: 1024 * 1024, parts: ['vocals'] },
		I: { bytes: 1024 * 1024, parts: ['bass', 'other'] },
		D: { bytes: 1024 * 1024, parts: ['drums'] }
	}
};

function cellHtml(stems, remoteStemStatus) {
	return mod.render(mod.StemTags, { props: { stems, remoteStemStatus } }).body;
}

function libraryRow(stems, remote) {
	return {
		stems,
		remote_stem_status: remote,
		file_exists: true,
		file_availability: 'present',
		is_streaming: false,
		streaming_provider: null,
		has_remote_copy: true,
		quality: null,
		genre: 'House',
		genre_reason: null,
		lyrics: null
	};
}

test('[if] no ready local stems and remote_stem_status is ready [then] the cell shows the cloud badge, not "-", [else stop].', () => {
	const html = cellHtml({ status: 'none' }, 'ready');
	assert.match(html, /data-stems="cloud"/);
	assert.match(html, /class="cloud-glyph\b/);
	assert.match(html, /aria-label="stems ready in the cloud, no local stem bundle on this machine"/);
	assert.doesNotMatch(html, />-</);
	assert.equal(
		mod.cell.stemCellKind({ stems: { status: 'invalid' }, remote_stem_status: 'ready' }),
		'cloud'
	);
});

test('[if] a row has both local and remote stems ready [then] it shows the local badge only, [else stop].', () => {
	const html = cellHtml(READY, 'ready');
	assert.match(html, /data-stems="local"/);
	assert.doesNotMatch(html, /data-stems="cloud"/);
	assert.doesNotMatch(html, /cloud-glyph/);
	assert.equal(mod.cell.stemCellKind({ stems: READY, remote_stem_status: 'ready' }), 'local');
	assert.equal(mod.libraryRowHoverTitle(libraryRow(READY, 'ready')), undefined);
});

test('[if] the stems filter is "has stems" [then] cloud-only rows are included and named as cloud in the row tooltip, [else stop].', () => {
	const cloudOnly = libraryRow({ status: 'none' }, 'ready');
	const local = libraryRow(READY, 'not-run');
	const neither = libraryRow({ status: 'none' }, 'not-run');
	const kept = [cloudOnly, local, neither].filter((r) =>
		mod.cell.matchesStemsFilter(r, 'has-stems')
	);
	assert.deepEqual(kept, [cloudOnly, local]);
	assert.equal(mod.libraryRowHoverTitle(cloudOnly), mod.cell.CLOUD_STEMS_ROW_TITLE);
	assert.match(mod.cell.CLOUD_STEMS_ROW_TITLE, /cloud/);
	assert.deepEqual(
		[cloudOnly, local, neither].filter((r) => mod.cell.matchesStemsFilter(r, 'no-stems')),
		[neither]
	);
});

test('[if] neither local nor remote stems are ready [then] no badge shows and no cloud tooltip appears, [else stop].', () => {
	for (const [stems, remote] of [
		[{ status: 'none' }, 'not-run'],
		[{ status: 'none' }, 'unknown'],
		[{ status: 'invalid', error: 'bad' }, 'not-run'],
		[null, 'not-run']
	]) {
		const html = cellHtml(stems, remote);
		assert.match(html, /data-stems="none"/);
		assert.match(html, />-</);
		assert.equal(mod.libraryRowHoverTitle(libraryRow(stems, remote)), undefined);
	}
	// Not loaded yet: wait for the local scan rather than flash a cloud badge.
	assert.match(cellHtml(null, 'ready'), /data-stems="none"/);
	assert.equal(mod.cell.matchesStemsFilter(libraryRow(null, 'ready'), 'has-stems'), false);
});

test('[if] a local bundle failed but cloud stems are ready [then] the minor-issue square says cloud stems are ready, [else stop].', () => {
	const issues = mod.minorIssuesFor(
		libraryRow({ status: 'invalid', error: 'drums missing' }, 'ready')
	);
	const failed = issues.find((i) => i.id === 'stems-failed');
	assert.equal(failed?.label, 'Stems failed: drums missing (cloud stems ready)');
	const alone = mod.minorIssuesFor(libraryRow({ status: 'invalid' }, 'not-run'));
	assert.equal(alone.find((i) => i.id === 'stems-failed')?.label, 'Stems failed');
});
