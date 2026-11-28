<script lang="ts">
	/**
	 * Props-only half of CloudSyncStatusTab: the /cloudsync Status tab's
	 * status panel, recent results and config form. The container loads
	 * status and config, makes every request and holds the notice; this file
	 * draws them. The two presenters it calls per row arrive as props, and
	 * the labels too, because cloudsync-view.ts reaches the backend; only its
	 * types are imported here. The form is bindable: its fields bind straight
	 * into the container's form state.
	 */
	import type { CloudSyncStatus } from '$lib/api-cloudsync';
	import type { CloudSyncConfigOut } from '$lib/api-cloudsync-ops';
	import type {
		ConfigFormFields,
		SyncNowDecision,
		envOverrideNotes as EnvOverrideNotes,
		presentCloudSyncResultError as PresentCloudSyncResultError
	} from './cloudsync-view';

	interface Notice {
		kind: 'ok' | 'error';
		text: string;
		/** Hover explanation, required whenever the text carries counts. */
		title?: string;
		/** Raw error text for the technical-details disclosure only. */
		details?: string;
	}

	let {
		status,
		config,
		loadError,
		notice,
		form = $bindable(),
		saving,
		syncing,
		syncDecision,
		forceSyncDecision,
		showForceSync,
		backlogNote,
		hashBackfillHoldersNote,
		hashBackfillProgressLine,
		showHashBackfillStart,
		hashBackfillStarting,
		startHashBackfill,
		technicalDetailsLabel,
		forceSyncLabel,
		presentCloudSyncResultError,
		envOverrideNotes,
		syncNow,
		forceSyncNow,
		refresh,
		saveConfig
	}: {
		status: CloudSyncStatus | null;
		config: CloudSyncConfigOut | null;
		loadError: string | null;
		notice: Notice | null;
		form: ConfigFormFields;
		saving: boolean;
		syncing: boolean;
		syncDecision: SyncNowDecision;
		forceSyncDecision: SyncNowDecision;
		showForceSync: boolean;
		backlogNote: string | null;
		hashBackfillHoldersNote: string | null;
		hashBackfillProgressLine: string | null;
		showHashBackfillStart: boolean;
		hashBackfillStarting: boolean;
		startHashBackfill: () => unknown;
		technicalDetailsLabel: string;
		forceSyncLabel: string;
		presentCloudSyncResultError: typeof PresentCloudSyncResultError;
		envOverrideNotes: typeof EnvOverrideNotes;
		syncNow: () => unknown;
		forceSyncNow: () => unknown;
		refresh: () => unknown;
		saveConfig: () => Promise<void>;
	} = $props();

	function yesNo(value: boolean): string {
		return value ? 'yes' : 'no';
	}
</script>

<section aria-label="CloudSync status" class="status-tab">
	{#if loadError !== null}
		<p class="err" role="alert">Failed to load CloudSync status: {loadError}</p>
	{/if}
	{#if notice !== null}
		<div
			class:err={notice.kind === 'error'}
			class:ok={notice.kind === 'ok'}
			role="status"
			title={notice.title}
			data-testid="cloudsync-notice"
		>
			<p class="notice-text">{notice.text}</p>
			{#if notice.details !== undefined}
				<details data-testid="cloudsync-notice-details">
					<summary>{technicalDetailsLabel}</summary>
					<pre class="technical-details">{notice.details}</pre>
				</details>
			{/if}
		</div>
	{/if}

	<div class="panel" data-testid="cloudsync-status-panel">
		<h3>Status</h3>
		{#if status === null}
			<p class="muted">Loading status...</p>
		{:else}
			{#if backlogNote !== null}
				<div class="secondary-item" data-testid="cloudsync-hash-backfill-secondary">
					<p
						class="secondary-copy"
						data-testid="cloudsync-identity-backlog-note"
						title="apps/sync_hub/sync_set.py::count_hash_pending, live tracks offered as hash_pending on the hub"
					>
						{backlogNote}
					</p>
					{#if hashBackfillHoldersNote !== null}
						<p
							class="secondary-copy"
							data-testid="cloudsync-hash-backfill-holders"
							title="Fleet machines that hold audio for hub hash_pending rows (GET identity-backlog)"
						>
							{hashBackfillHoldersNote}
						</p>
					{/if}
					{#if hashBackfillProgressLine !== null}
						<p
							class="secondary-copy"
							data-testid="cloudsync-hash-backfill-progress"
							title="Progress from GET /api/v1/cloudsync/hash-pending-backfill"
						>
							{hashBackfillProgressLine}
						</p>
					{/if}
					{#if showHashBackfillStart}
						<button
							type="button"
							class="hash-backfill-start"
							data-testid="cloudsync-hash-backfill-start"
							disabled={hashBackfillStarting}
							title="POST /api/v1/cloudsync/hash-pending-backfill (live hub backfill twin)"
							onclick={() => startHashBackfill()}
						>
							{hashBackfillStarting ? 'Starting fingerprinting...' : 'Start fingerprinting'}
						</button>
					{/if}
				</div>
			{/if}
			<details class="tech-detail">
				<summary>Technical detail</summary>
				<dl>
					<dt>Configured</dt>
					<dd
						data-testid="cloudsync-status-configured"
						title={`Intent only: enabled from ${status.enabled_source}, hub URL from ${status.endpoint_source}`}
					>
						{yesNo(status.configured)}
					</dd>
					<dt>Running</dt>
					<dd
						data-testid="cloudsync-status-running"
						title="Evidence: true only while the background scheduler's heartbeat file is fresh"
					>
						{yesNo(status.running)}
					</dd>
					<dt>Heartbeat</dt>
					<dd title="UTC time of the last scheduler beat, fresh or stale">
						{status.heartbeat_at ?? 'none'}
					</dd>
					<dt>Hub</dt>
					<dd title={`Effective hub URL, from ${status.endpoint_source}`}>
						{status.endpoint ?? 'none'}
					</dd>
					<dt>Last result</dt>
					<dd data-testid="cloudsync-status-last-result">
						{#if status.last_result === null}
							none yet
						{:else if status.last_result.status === 'error'}
							{status.last_result.status}:
							{presentCloudSyncResultError(status.last_result, status.update_required).summary}
							<details data-testid="cloudsync-last-result-details">
								<summary>{technicalDetailsLabel}</summary>
								<pre class="technical-details">{status.last_result.message}</pre>
							</details>
						{:else}
							{status.last_result.status}: {status.last_result.message}
						{/if}
					</dd>
					<dt>Rows pending</dt>
					<dd title="Local changelog rows not yet pushed to the hub; blank when not measured">
						{status.rows_pending ?? 'not measured'}
					</dd>
					<dt>Hash pending</dt>
					<dd
						data-testid="cloudsync-status-hash-pending"
						title="Live tracks offered as hash_pending while awaiting content_hash (ADR-0068)"
					>
						{status.hash_pending ?? 'not measured'}
					</dd>
					<dt>Quarantined</dt>
					<dd
						data-testid="cloudsync-status-quarantined"
						title="Direct stamp faults and identity-dup losers only"
					>
						{status.quarantined ?? 'not measured'}
					</dd>
					<dt>Excluded total</dt>
					<dd
						data-testid="cloudsync-status-excluded-total"
						title="Every row held outside the sync set, including transitive parent and membership holds"
					>
						{status.excluded_total ?? 'not measured'}
					</dd>
					<dt>Signed in as</dt>
					<dd>{status.signed_in_as ?? 'nobody'}</dd>
				</dl>
				{#if status.reason}
					<p class="muted" data-testid="cloudsync-status-reason">{status.reason}</p>
				{/if}
			</details>
		{/if}
		<div class="actions">
			<button
				type="button"
				data-testid="cloudsync-sync-now"
				disabled={syncing || syncDecision.kind === 'refuse'}
				title={syncDecision.kind === 'refuse'
					? syncDecision.reason
					: `Run one push and pull against ${syncDecision.body.hub_url} now (POST /api/v1/cloudsync/sync)`}
				onclick={() => syncNow()}
			>
				{syncing ? 'Syncing...' : 'Sync now'}
			</button>
			{#if showForceSync}
				<button
					type="button"
					data-testid="cloudsync-force-sync"
					disabled={syncing || forceSyncDecision.kind === 'refuse'}
					title={`${forceSyncLabel} (POST /api/v1/cloudsync/sync with force=true)`}
					onclick={() => forceSyncNow()}
				>
					{syncing ? 'Syncing...' : forceSyncLabel}
				</button>
			{/if}
			<button
				type="button"
				title="Re-read status and config from the daemon"
				onclick={() => refresh()}
			>
				Refresh
			</button>
		</div>
	</div>

	<div class="panel">
		<h3>Recent results</h3>
		{#if status === null || status.recent_results.length === 0}
			<p class="muted">No sync attempts have completed yet.</p>
		{:else}
			<table class="library">
				<thead>
					<tr>
						<th>Finished (UTC)</th>
						<th>Status</th>
						<th>Pushed</th>
						<th>Pulled</th>
						<th>Message</th>
					</tr>
				</thead>
				<tbody>
					{#each status.recent_results as row (row.finished_at + row.status)}
						<tr data-testid="cloudsync-journal-row" data-status={row.status}>
							<td>{row.finished_at}</td>
							<td>{row.status}</td>
							<td title="Rows this attempt pushed to the hub">{row.pushed}</td>
							<td title="Rows this attempt pulled from the hub">{row.pulled}</td>
							<td>
								{#if row.status === 'error'}
									{presentCloudSyncResultError(row).summary}
									<details>
										<summary>{technicalDetailsLabel}</summary>
										<pre class="technical-details">{row.message}</pre>
									</details>
								{:else}
									{row.message}
								{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		{/if}
	</div>

	<form
		class="panel"
		data-testid="cloudsync-config-form"
		onsubmit={(e) => {
			e.preventDefault();
			void saveConfig();
		}}
	>
		<h3>Config (this machine)</h3>
		<label>
			<input type="checkbox" bind:checked={form.enabled} data-testid="cloudsync-config-enabled" />
			Enabled (the background scheduler syncs on its own)
		</label>
		<label>
			Hub URL
			<input
				type="url"
				placeholder="http://hub.tailnet:8686"
				bind:value={form.hubUrl}
				data-testid="cloudsync-config-hub-url"
			/>
		</label>
		<label>
			Machine name
			<input
				type="text"
				placeholder="hostname when blank"
				bind:value={form.machineName}
				data-testid="cloudsync-config-machine-name"
			/>
		</label>
		{#if config !== null}
			{#each envOverrideNotes(config) as note (note)}
				<p class="warn">{note}</p>
			{/each}
			<p class="muted" title="The file PUT /api/v1/cloudsync/config writes">{config.path}</p>
		{/if}
		<button type="submit" disabled={saving} data-testid="cloudsync-config-save">
			{saving ? 'Saving...' : 'Save config'}
		</button>
	</form>
</section>

<style>
	.status-tab {
		display: grid;
		gap: 1rem;
	}
	.panel {
		border: 1px solid var(--border);
		border-radius: 8px;
		padding: 0.75rem;
		background: var(--surface);
	}
	h3 {
		margin: 0 0 0.5rem;
		font-size: 12px;
	}
	dl {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 4px 12px;
		margin: 0.5rem 0 0;
		font-size: 11px;
	}
	.secondary-item {
		margin: 0.35rem 0 0.6rem;
		padding: 0.5rem 0.65rem;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--bg);
	}
	.secondary-copy {
		margin: 0;
		font-size: 11px;
		font-weight: 400;
		color: var(--muted);
		line-height: 1.45;
	}
	.secondary-copy + .secondary-copy {
		margin-top: 0.45rem;
	}
	.hash-backfill-start {
		margin-top: 0.55rem;
	}
	.headline {
		margin: 0;
		font-size: 12px;
		font-weight: 600;
		color: var(--fg);
	}
	.headline.ok {
		color: var(--accent);
	}
	.headline.warn {
		color: var(--warning, #b8860b);
	}
	.headline.err {
		color: var(--danger);
	}
	.tech-detail {
		margin-top: 0.6rem;
	}
	.tech-detail summary {
		cursor: pointer;
		color: var(--muted);
		font-size: 11px;
	}
	dt {
		color: var(--muted);
	}
	dd {
		margin: 0;
	}
	.actions {
		display: flex;
		gap: 8px;
		margin-top: 0.75rem;
	}
	form label {
		display: flex;
		align-items: center;
		gap: 8px;
		margin: 0.35rem 0;
		font-size: 11px;
	}
	form input[type='url'],
	form input[type='text'] {
		flex: 1;
		max-width: 28rem;
	}
	input,
	button {
		background: var(--bg);
		color: var(--fg);
		border: 1px solid var(--border);
		border-radius: 6px;
		padding: 4px 8px;
		font-size: 11px;
	}
	button {
		cursor: pointer;
	}
	button:disabled {
		opacity: 0.5;
		cursor: default;
	}
	.muted {
		color: var(--muted);
		font-size: 11px;
	}
	.warn {
		color: var(--warning, #b8860b);
		font-size: 11px;
	}
	.ok {
		color: var(--accent);
	}
	.err {
		color: var(--danger);
	}
	.notice-text {
		margin: 0;
	}
	.technical-details {
		margin: 0.35rem 0 0;
		white-space: pre-wrap;
		word-break: break-word;
		font-size: 10px;
		color: var(--muted);
	}
</style>
