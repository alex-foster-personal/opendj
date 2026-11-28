// requirement: CLOUDSYNC-12139 / issue #11291: hash-pending backlog is enrichment, not sync failure
//
// [if] hash_pending is positive [then] the Status tab renders a distinct secondary block, [else stop]
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

function source(relative) {
	return readFileSync(fileURLToPath(new URL(`../../src/${relative}`, import.meta.url)), 'utf8');
}

const TAB_VIEW = source('lib/components/cloudsync/CloudSyncStatusTabView.svelte');
const TAB = source('lib/components/cloudsync/CloudSyncStatusTab.svelte') + TAB_VIEW;

const VIEW_ENTRY = [
	"export { default as CloudSyncStatusTabView } from '$lib/components/cloudsync/CloudSyncStatusTabView.svelte';",
	"export { render } from 'svelte/server';"
].join('\n');

let view;
let ssr;

before(async () => {
	view = await loadTypeScriptModule('src/lib/components/cloudsync/cloudsync-view.ts');
	ssr = await loadSvelteSsrModule(VIEW_ENTRY);
});

function healthyStatus(over = {}) {
	return {
		enabled: true,
		configured: true,
		running: true,
		heartbeat_at: '2026-10-14T21:04:00Z',
		enabled_source: 'file',
		endpoint_source: 'file',
		reason: null,
		signed_in_as: 'dj@example.com',
		last_push_at: '2026-10-14T21:03:40Z',
		last_pull_at: '2026-10-14T21:03:41Z',
		last_result: { status: 'ok', message: 'pushed 12, pulled 3' },
		rows_pending: 0,
		hash_pending: 7917,
		quarantined: 0,
		excluded_total: 4,
		endpoint: 'http://box.example-tailnet.ts.net:8686',
		recent_results: [],
		update_required: null,
		...over
	};
}

function baseViewProps(backlogNote) {
	return {
		status: healthyStatus(),
		config: null,
		loadError: null,
		notice: null,
		form: {
			enabled: true,
			hubUrl: 'http://box.example-tailnet.ts.net:8686',
			machineName: 'gig-laptop'
		},
		saving: false,
		syncing: false,
		syncDecision: { kind: 'refuse', reason: 'story only' },
		forceSyncDecision: { kind: 'refuse', reason: 'story only' },
		showForceSync: false,
		backlogNote,
		hashBackfillHoldersNote: null,
		hashBackfillProgressLine: null,
		showHashBackfillStart: false,
		hashBackfillStarting: false,
		startHashBackfill: () => {},
		technicalDetailsLabel: 'Technical details',
		forceSyncLabel: 'Force sync',
		presentCloudSyncResultError: view.presentCloudSyncResultError,
		envOverrideNotes: view.envOverrideNotes,
		syncNow: () => {},
		forceSyncNow: () => {},
		refresh: () => {},
		saveConfig: async () => {}
	};
}

/** [if] hash_pending > 0 and sync ok [then] backlog is secondary, not a warn headline, [else stop] */
test('hash-pending backlog avoids headline warn styling when sync is healthy', () => {
	assert.doesNotMatch(
		TAB_VIEW,
		/data-testid="cloudsync-identity-backlog-note"[\s\S]{0,120}class="headline warn"/
	);
	assert.match(TAB_VIEW, /data-testid="cloudsync-hash-backfill-secondary"/);
	assert.match(TAB_VIEW, /class="secondary-copy"/);
});

/** [if] hash_pending is 7917 [then] a distinct secondary block renders with the note, [else stop] */
test('positive hash_pending SSR-renders the secondary enrichment block', () => {
	const backlogNote = view.identityBacklogNote(7917);
	assert.ok(backlogNote);
	const { body } = ssr.render(ssr.CloudSyncStatusTabView, { props: baseViewProps(backlogNote) });
	assert.match(body, /data-testid="cloudsync-hash-backfill-secondary"/);
	assert.match(body, /data-testid="cloudsync-identity-backlog-note"/);
	assert.match(body, /7917 tracks/);
	assert.doesNotMatch(
		body,
		/class="headline warn"[^>]*data-testid="cloudsync-identity-backlog-note"/
	);
	const syncHeadline = view.statusHeadline(healthyStatus());
	assert.equal(syncHeadline.tone, 'ok');
});

/** [if] fingerprint backfill never ran [then] copy names degraded duplicate detection and relinking, [else stop] */
test('identity backlog note names degraded duplicate detection and relinking', () => {
	const note = view.identityBacklogNote(42);
	assert.match(note, /duplicate detection/i);
	assert.match(note, /relinking/i);
	assert.match(note, /42 tracks/);
	assert.match(note, /unaffected/i);
});

/** [if] hash_pending is zero or null [then] no backlog secondary item renders, [else stop] */
test('zero or missing hash_pending hides the backlog secondary block', () => {
	assert.equal(view.identityBacklogNote(0), null);
	assert.equal(view.identityBacklogNote(null), null);
	const { body } = ssr.render(ssr.CloudSyncStatusTabView, { props: baseViewProps(null) });
	assert.doesNotMatch(body, /data-testid="cloudsync-hash-backfill-secondary"/);
	assert.doesNotMatch(body, /data-testid="cloudsync-identity-backlog-note"/);
	assert.match(TAB, /identityBacklogNote\(identityBacklog/);
});

/** [if] this machine can hash and hash_pending > 0 [then] Start POSTs via api-cloudsync-ops, [else stop] */
test('can-hash machines get a start control that posts the backfill twin', () => {
	assert.match(TAB_VIEW, /data-testid="cloudsync-hash-backfill-start"/);
	assert.match(TAB_VIEW, /POST \/api\/v1\/cloudsync\/hash-pending-backfill/);
	assert.match(TAB, /startHashPendingBackfill/);
	assert.doesNotMatch(TAB_VIEW, /python -m/);
	const decision = view.hashBackfillStartDecision(
		{
			unsyncable_inferred: 0,
			hash_pending: 5,
			this_machine_can_hash: true,
			audio_holder_machine_names: ['spoke']
		},
		{
			path: '/x',
			file: { enabled: true, hub_url: 'http://hub:8686', machine_name: 'spoke' },
			effective: {
				configured: true,
				enabled: true,
				enabled_source: 'file',
				hub_url: 'http://hub:8686',
				hub_url_source: 'file',
				machine_name: 'spoke'
			}
		},
		null
	);
	assert.equal(decision.kind, 'post');
	assert.equal(decision.body.live, true);
	assert.equal(decision.body.hub_url, 'http://hub:8686');
});

/** [if] backfill runs [then] progress line renders from GET twin fields, [else stop] */
test('running backfill SSR-renders hashed vs remaining progress', () => {
	const progressLine = view.hashBackfillProgressNote({
		state: 'running',
		live: true,
		total: 10,
		processed: 4,
		remaining: 6,
		hashed: 3,
		resolvable: 3,
		unresolvable: 1,
		resolved_via_location: 2,
		resolved_via_track_path: 1,
		last_error: null
	});
	assert.match(progressLine, /3 hashed/);
	assert.match(progressLine, /6 remaining/);
	const { body } = ssr.render(ssr.CloudSyncStatusTabView, {
		props: {
			...baseViewProps(view.identityBacklogNote(10)),
			hashBackfillProgressLine: progressLine,
			showHashBackfillStart: false
		}
	});
	assert.match(body, /data-testid="cloudsync-hash-backfill-progress"/);
});

/** [if] this machine lacks audio [then] holders are named and start is hidden, [else stop] */
test('remote machines see holder names and no start control', () => {
	const holders = view.hashBackfillHolderNote(['nucbox', 'gig-laptop']);
	assert.match(holders, /nucbox/);
	assert.match(holders, /gig-laptop/);
	assert.doesNotMatch(holders, /python -m/);
	const hidden = view.hashBackfillStartDecision(
		{
			unsyncable_inferred: 0,
			hash_pending: 3,
			this_machine_can_hash: false,
			audio_holder_machine_names: ['nucbox']
		},
		null,
		null
	);
	assert.equal(hidden.kind, 'hidden');
	const { body } = ssr.render(ssr.CloudSyncStatusTabView, {
		props: {
			...baseViewProps(view.identityBacklogNote(3)),
			hashBackfillHoldersNote: holders,
			showHashBackfillStart: false
		}
	});
	assert.match(body, /data-testid="cloudsync-hash-backfill-holders"/);
	assert.doesNotMatch(body, /data-testid="cloudsync-hash-backfill-start"/);
});

/** [if] agents POST the backfill twin [then] route is shared typed client not UI-only, [else stop] */
test('hash backfill HTTP twin stays on api-cloudsync-ops for agent parity', () => {
	const ops = readFileSync(
		fileURLToPath(new URL('../../src/lib/api-cloudsync-ops.ts', import.meta.url)),
		'utf8'
	);
	assert.match(ops, /export async function startHashPendingBackfill/);
	assert.match(ops, /POST\('\/api\/v1\/cloudsync\/hash-pending-backfill'/);
});
