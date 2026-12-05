/**
 * Typed client for the CloudSync config router
 * (LANE config-ui -- apps/webui/server/routes/cloudsync.py, D5).
 *
 * `app.py` (the router-include hotspot) is owned by the sync-engine lane and
 * has not wired `cloudsync.router` in yet, so `/api/v1/cloudsync/*` is not
 * in the daemon's OpenAPI document and therefore not in the generated
 * `paths` type (`src/lib/api-types.ts`). This module declares its own path
 * table and views the ONE shared `api` client instance through it -- same
 * pattern, same rationale, as `routes/progress-tree/progress-api.ts`'s
 * `LedgerPaths` (see that file's docstring). Delete the local `CloudSyncPaths`
 * declaration once `pnpm api:gen` picks these routes up from a live daemon
 * that includes them.
 *
 * Deliberately its OWN module, not `lib/rb/api-rb.ts` (hotspot, not touched
 * by this lane) or `lib/rb/types.ts` (same).
 */

import type { Client } from 'openapi-fetch';

import { ApiError, api, unwrap } from './api/client';
import type { components } from './api-types';

// ----------------------------------------------------------- types

export const ASSET_KINDS = [
	'audio',
	'stem_bundle',
	'anlz_cache',
	'vocal_cache',
	'lyrics_cache',
	'karaoke_words'
] as const;
export type AssetKind = (typeof ASSET_KINDS)[number];

export const SYNC_MODES = ['pinned', 'cached', 'stream', 'excluded'] as const;
export type SyncMode = (typeof SYNC_MODES)[number];

export interface CloudMachine {
	machine_id: string;
	name: string;
	platform: 'macos' | 'windows' | 'linux';
	is_hub: boolean;
	data_root: string | null;
	first_seen: string;
	last_seen: string;
}

export interface SyncPolicy {
	machine_id: string;
	asset_kind: AssetKind;
	mode: SyncMode;
	cache_budget_mb: number | null;
	updated_at: string | null;
	origin_device_id: string | null;
}

export interface SyncPolicyPutBody {
	machine_id: string;
	asset_kind: AssetKind;
	mode: SyncMode;
	cache_budget_mb?: number | null;
}

export interface PlaylistPin {
	machine_id: string;
	playlist_id: string;
	playlist_name: string | null;
	mode: SyncMode;
	updated_at: string | null;
	origin_device_id: string | null;
}

export interface PlaylistPinPutBody {
	machine_id: string;
	playlist_id: string;
	mode: SyncMode;
}

export interface MachineOverview {
	machine_id: string;
	name: string;
	pinned_tracks: number;
	cached_tracks: number;
	stream_tracks: number;
	unhydrated_pinned_count: number;
	last_sync_at: string | null;
}

/**
 * Verdicts `FleetHealth.verdict` can take, worst first. `unknown` is a
 * first-class answer, not a fallback: watermarks with no recorded outcome
 * mean somebody synced before anything kept the result, and rendering that
 * as "converged" would be a verdict from an unmeasured subject.
 */
export const SYNC_VERDICTS = [
	'diverged',
	'failing',
	'never_synced',
	'unknown',
	'quarantined',
	'behind',
	'converged'
] as const;
export type SyncVerdict = (typeof SYNC_VERDICTS)[number];

export interface SyncPeer {
	peer: string;
	last_push_seq: number;
	last_pull_seq: number;
	last_sync_at: string | null;
	peer_generation: string | null;
	pending_push_rows: number;
	full_offer_pending: boolean;
}

export interface SyncRun {
	started_at: string;
	finished_at: string;
	outcome: string;
	hub_url: string;
	consecutive_failures: number;
	hub_machine_id: string | null;
	error_kind: string | null;
	error_message: string | null;
	pushed: number;
	accepted: number;
	rejected: number;
	pulled: number;
	applied: number;
	rounds: number;
	digest: string | null;
	hub_restore_detected: boolean;
	digest_inconclusive: boolean;
	hub_quarantined: number | null;
	quarantined_incoming: number;
}

export interface IncomingForecast {
	created_at: string;
	peer: string;
	generation: string | null;
	reason: 'first_sync' | 'stale_sync' | 'generation_reset' | 'unknown_age';
	previous_sync_at: string | null;
	source_pull_seq: number;
	observed_hub_seq: number;
	observed_end_seq: number;
	local_seq: number;
	status: 'complete' | 'moving' | 'incomplete';
	scope: 'incoming_pull_only';
	age_status: 'known' | 'unknown';
	adds: number;
	collapses: number;
	held: number;
	samples: Record<
		'adds' | 'collapses' | 'held',
		Array<{ stable_id: string; title: string; artists: string[] }>
	>;
}

export interface SyncHealth {
	verdict: SyncVerdict;
	local_seq: number;
	/** null, not 0, with no peer yet: this machine owes a hub it never met the whole library. */
	pending_push_rows: number | null;
	full_offer_pending: boolean;
	digest_mismatch: boolean;
	/** Rows on this machine that are NOT in the sync set: a stored stamp on them cannot be ordered. */
	quarantined_rows: number;
	peers: SyncPeer[];
	last_run: SyncRun | null;
	incoming_forecast?: IncomingForecast | null;
}

export interface CloudSyncOverview {
	total_tracks: number;
	machines: MachineOverview[];
	/** null ONLY on a pre-v7 DB, which has no sync tables at all. */
	sync: SyncHealth | null;
}

/**
 * Three verdicts, not two. `inconclusive` is a sync that COMPLETED while its
 * post-sync digest compare excluded rows on one side, so agreement was never
 * verified. Rendering it as `ok` would be a failed measurement shown as a
 * clean result; rendering it as `error` would claim a failure that did not
 * happen. See apps/sync_hub/status.py ResultStatus.
 *
 * `deferred` is a fourth: the scheduler refused the round before any hub I/O
 * (Gig posture, a playing deck, system pressure; message `deferred: <reason>`).
 * The wire has always carried it; this type had not.
 */
export type CloudSyncResultStatus = 'ok' | 'error' | 'inconclusive' | 'deferred';

export interface CloudSyncRecentResult {
	finished_at: string;
	status: CloudSyncResultStatus;
	message: string;
	pushed: number;
	pulled: number;
}

/** Which source decided a CloudSync config field; an env override wins over the file. */
export type CloudSyncConfigSource = 'env' | 'file' | 'default';

export interface CloudSyncUpdateRequired {
	code: 'SYNC_WIRE_VERSION';
	local_wire_version: number;
	peer_wire_version: number;
	action: string;
}

export interface CloudSyncStatus {
	/** configured AND running: true only while a scheduler heartbeat is fresh. */
	enabled: boolean;
	/** The effective config is on and names a hub (intent, not evidence). */
	configured: boolean;
	/** A scheduler heartbeat is fresh (evidence a loop is alive). */
	running: boolean;
	heartbeat_at: string | null;
	enabled_source: CloudSyncConfigSource;
	endpoint_source: CloudSyncConfigSource;
	reason: string | null;
	signed_in_as: string | null;
	last_push_at: string | null;
	last_pull_at: string | null;
	last_result: { status: CloudSyncResultStatus; message: string } | null;
	rows_pending: number | null;
	/** Live tracks offered as hash_pending while awaiting content_hash (ADR-0068). */
	hash_pending: number | null;
	/** Direct stamp faults and identity-dup losers only (CSSTATUS-07). */
	quarantined: number | null;
	/** Every row held outside the sync set, including transitive holds. */
	excluded_total: number | null;
	endpoint: string | null;
	recent_results: CloudSyncRecentResult[];
	incoming_forecast?: IncomingForecast | null;
	update_required: CloudSyncUpdateRequired | null;
	digest_diff?: Array<{
		table: string;
		stable_id: string;
		newer_side: string;
		stamp?: string;
	}> | null;
	credential_notice?: {
		verdict: string;
		action: string;
		hub_machine_id: string;
	} | null;
}

/**
 * Identity backlog counters from GET /api/v1/cloudsync/identity-backlog.
 * `hash_pending` rows travel to the hub and sync; `unsyncable_inferred` is
 * identity-dup losers only (CLOUDSYNC-16, ADR-0068). The Status tab uses
 * `this_machine_can_hash` and `audio_holder_machine_names` to start POST
 * hash-pending-backfill or name another fleet machine (CLOUDSYNC-14799).
 */
export interface CloudSyncIdentityBacklog {
	unsyncable_inferred: number;
	hash_pending: number;
	this_machine_can_hash: boolean;
	audio_holder_machine_names: string[];
}

/**
 * Conflict review (issue #11304, parent #3868). The HTTP twins come from
 * sibling #11303 and are not in the generated `paths` yet, so this is the
 * pinned contract the Conflicts tab is built against; swap these hand types
 * for the generated ones when #11303 lands:
 *
 *     GET  /api/v1/cloudsync/conflicts
 *          200 { conflicts: ConflictOut[] }
 *     POST /api/v1/cloudsync/conflicts/{conflict_id}/resolve
 *          body { choice: 'keep_this' | 'keep_other' | 'keep_both' }
 *          200 { conflict_id, choice, status: 'resolved' }
 *          409 CLOUDSYNC_KEEP_BOTH_REFUSED, 404 CLOUDSYNC_CONFLICT_UNKNOWN
 *
 * Local operator only, like the other ops routes. The browser never writes
 * the DB: these two calls are the whole surface.
 */
export const CONFLICT_KINDS = ['identity', 'lww_overwrite'] as const;
export type ConflictKind = (typeof CONFLICT_KINDS)[number];

export const CONFLICT_CHOICE_IDS = ['keep_this', 'keep_other', 'keep_both'] as const;
export type ConflictChoice = (typeof CONFLICT_CHOICE_IDS)[number];

export interface ConflictVersion {
	values: Record<string, unknown>;
	origin_device_id: string | null;
	updated_at: string | null;
}

export interface ConflictOut {
	conflict_id: string;
	kind: ConflictKind;
	table: string;
	primary_key: string[];
	status: 'unresolved' | 'resolved';
	/** The local or winning row. */
	this_version: ConflictVersion;
	/** The other machine's or losing row. */
	other_version: ConflictVersion;
}

export interface ConflictListOut {
	conflicts: ConflictOut[];
}

export interface ConflictResolveOut {
	conflict_id: string;
	choice: ConflictChoice;
	status: 'resolved';
}

/** The policy gate's verdict on a change set (generated from the daemon's OpenAPI). */
export type PolicyOutcome = components['schemas']['PolicyOutcomeOut'];
export type PolicyApplyBody = components['schemas']['PolicyApplyIn'];
export type PolicyChanges = components['schemas']['PolicyChangesIn'];

// ----------------------------------------------------------- local path table

type CloudSyncPaths = {
	'/api/v1/cloudsync/machines': {
		get: { responses: { 200: { content: { 'application/json': CloudMachine[] } } } };
	};
	'/api/v1/cloudsync/policies': {
		get: {
			parameters: { query?: { machine_id?: string } };
			responses: { 200: { content: { 'application/json': SyncPolicy[] } } };
		};
		put: {
			requestBody: { content: { 'application/json': SyncPolicyPutBody } };
			responses: { 200: { content: { 'application/json': SyncPolicy } } };
		};
	};
	'/api/v1/cloudsync/playlist-pins': {
		get: {
			parameters: { query?: { machine_id?: string } };
			responses: { 200: { content: { 'application/json': PlaylistPin[] } } };
		};
		put: {
			requestBody: { content: { 'application/json': PlaylistPinPutBody } };
			responses: { 200: { content: { 'application/json': PlaylistPin } } };
		};
	};
	'/api/v1/cloudsync/overview': {
		get: { responses: { 200: { content: { 'application/json': CloudSyncOverview } } } };
	};
	'/api/v1/cloudsync/status': {
		get: { responses: { 200: { content: { 'application/json': CloudSyncStatus } } } };
	};
	'/api/v1/cloudsync/identity-backlog': {
		get: { responses: { 200: { content: { 'application/json': CloudSyncIdentityBacklog } } } };
	};
	'/api/v1/cloudsync/conflicts': {
		get: { responses: { 200: { content: { 'application/json': ConflictListOut } } } };
	};
	'/api/v1/cloudsync/conflicts/{conflict_id}/resolve': {
		post: {
			parameters: { path: { conflict_id: string } };
			requestBody: { content: { 'application/json': { choice: ConflictChoice } } };
			responses: { 200: { content: { 'application/json': ConflictResolveOut } } };
		};
	};
};

const cloudSyncApi = api as unknown as Client<CloudSyncPaths>;

// ----------------------------------------------------------- fetchers

export async function listMachines(): Promise<CloudMachine[]> {
	return unwrap(cloudSyncApi.GET('/api/v1/cloudsync/machines', {}));
}

export async function listPolicies(machineId?: string): Promise<SyncPolicy[]> {
	return unwrap(
		cloudSyncApi.GET('/api/v1/cloudsync/policies', {
			params: { query: machineId ? { machine_id: machineId } : {} }
		})
	);
}

export async function putPolicy(body: SyncPolicyPutBody): Promise<SyncPolicy> {
	return unwrap(cloudSyncApi.PUT('/api/v1/cloudsync/policies', { body }));
}

/** One gate verdict from a 409 POLICY_VIOLATION body (`detail.outcome.violations`). */
interface PolicyViolation {
	subject: string;
	message: string;
	blocking: boolean;
}

/** A toast-ready message for a failed policy write. A 409 POLICY_VIOLATION
 * names each blocking violation (`subject: message`), so the user sees WHY the
 * gate refused; any other failure keeps the API's own message. */
export function policyErrorMessage(exc: unknown): string {
	if (!(exc instanceof ApiError)) return exc instanceof Error ? exc.message : String(exc);
	const body = exc.body as { detail?: { outcome?: { violations?: PolicyViolation[] } } } | null;
	const blocking = (body?.detail?.outcome?.violations ?? []).filter((v) => v.blocking);
	if (exc.code !== 'POLICY_VIOLATION' || blocking.length === 0) return exc.message;
	return blocking.map((v) => `${v.subject}: ${v.message}`).join('; ');
}

export async function listPlaylistPins(machineId?: string): Promise<PlaylistPin[]> {
	return unwrap(
		cloudSyncApi.GET('/api/v1/cloudsync/playlist-pins', {
			params: { query: machineId ? { machine_id: machineId } : {} }
		})
	);
}

export async function putPlaylistPin(body: PlaylistPinPutBody): Promise<PlaylistPin> {
	return unwrap(cloudSyncApi.PUT('/api/v1/cloudsync/playlist-pins', { body }));
}

export async function getOverview(): Promise<CloudSyncOverview> {
	return unwrap(cloudSyncApi.GET('/api/v1/cloudsync/overview', {}));
}

export async function getStatus(): Promise<CloudSyncStatus> {
	return unwrap(cloudSyncApi.GET('/api/v1/cloudsync/status', {}));
}

/** Scheduler last result on GET /api/v1/cloudsync/status (read-only admin panels). */
export function schedulerLastResult(
	status: CloudSyncStatus
): NonNullable<CloudSyncStatus['last_result']> | null {
	return status.last_result;
}

export async function getIdentityBacklog(): Promise<CloudSyncIdentityBacklog> {
	return unwrap(cloudSyncApi.GET('/api/v1/cloudsync/identity-backlog', {}));
}

/** Every quarantined identity conflict and same-window LWW overwrite (list twin). */
export async function listCloudSyncConflicts(): Promise<ConflictListOut> {
	return unwrap(cloudSyncApi.GET('/api/v1/cloudsync/conflicts', {}));
}

/** Resolve one conflict with the operator's choice (resolve twin). */
export async function resolveCloudSyncConflict(
	conflictId: string,
	choice: ConflictChoice
): Promise<ConflictResolveOut> {
	return unwrap(
		cloudSyncApi.POST('/api/v1/cloudsync/conflicts/{conflict_id}/resolve', {
			params: { path: { conflict_id: conflictId } },
			body: { choice }
		})
	);
}

/**
 * Clear one policy cell back to unset (`policy unset --live` twin):
 * DELETE /api/v1/cloudsync/policies/{machine_id}/{asset_kind}. The backend
 * writes a synced tombstone; an unset cell then means this machine keeps that
 * kind local-only (CLOUDSYNC-33). 404 MACHINE_NOT_FOUND / POLICY_NOT_FOUND,
 * 409 POLICY_VIOLATION when the gate blocks. Uses the generated `paths`.
 */
export async function deletePolicy(
	machineId: string,
	assetKind: AssetKind
): Promise<PolicyOutcome> {
	return unwrap(
		api.DELETE('/api/v1/cloudsync/policies/{machine_id}/{asset_kind}', {
			params: { path: { machine_id: machineId, asset_kind: assetKind } }
		})
	);
}

/** Gate and (unless dry_run) write one change set: POST /policies/apply. */
export async function applyPolicyChanges(body: PolicyApplyBody): Promise<PolicyOutcome> {
	return unwrap(api.POST('/api/v1/cloudsync/policies/apply', { body }));
}

/** A live change set that removes exactly one playlist pin and nothing else. */
export function pinRemovalBody(machineId: string, playlistId: string): PolicyApplyBody {
	return {
		changes: {
			defaults: [],
			excluded_tables: [],
			pins: [],
			policies: [],
			removed_pins: [{ machine_id: machineId, playlist_id: playlistId }],
			removed_policies: []
		},
		dry_run: false
	};
}

/**
 * Unpin one playlist on one machine (`policy` CLI twin via /policies/apply,
 * dry_run false). Throws unless the backend reports the change WRITTEN: a
 * 2xx that wrote nothing is not an unpin.
 */
export async function removePlaylistPin(
	machineId: string,
	playlistId: string
): Promise<PolicyOutcome> {
	const outcome = await applyPolicyChanges(pinRemovalBody(machineId, playlistId));
	if (!outcome.written) {
		throw new Error(
			`The pin for playlist ${playlistId} was not removed (the policy gate wrote nothing).`
		);
	}
	return outcome;
}
