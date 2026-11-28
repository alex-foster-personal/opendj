<script lang="ts">
	/**
	 * Props-only half of CloudSyncConflictsTab: one row per open conflict with
	 * both versions and the three choices. The container owns the list fetch,
	 * the resolve call and the re-list; this file draws the states and reports
	 * each choice as a callback. Visual arrangement of the two versions stays
	 * on parent issue #3868.
	 */
	import type { ConflictChoice, ConflictOut } from '$lib/api-cloudsync';

	import {
		CONFLICT_CHOICES,
		KEEP_BOTH_REFUSED_TITLE,
		conflictKindLabel,
		conflictVersionLines,
		keepBothAllowed
	} from './cloudsync-view';

	let {
		conflicts,
		loadError,
		resolveError,
		busyId,
		onRefresh,
		onResolve
	}: {
		conflicts: ConflictOut[] | null;
		loadError: string | null;
		resolveError: string | null;
		/** The conflict whose resolve is in flight; its buttons are disabled. */
		busyId: string | null;
		onRefresh: () => void;
		onResolve: (row: ConflictOut, choice: ConflictChoice) => void;
	} = $props();

	function choiceDisabled(row: ConflictOut, choice: ConflictChoice): boolean {
		if (busyId === row.conflict_id) return true;
		return choice === 'keep_both' && !keepBothAllowed(row.table);
	}

	function choiceTitle(row: ConflictOut, choice: ConflictChoice, title: string): string {
		return choice === 'keep_both' && !keepBothAllowed(row.table) ? KEEP_BOTH_REFUSED_TITLE : title;
	}
</script>

<section aria-label="CloudSync conflicts" data-testid="cloudsync-conflicts">
	<div class="head">
		<button type="button" title="Re-read the conflict list" onclick={() => onRefresh()}>
			Refresh
		</button>
	</div>
	{#if resolveError !== null}
		<p class="err" role="alert" data-testid="cloudsync-conflict-error">{resolveError}</p>
	{/if}
	{#if loadError !== null}
		<p class="err" role="alert">Failed to load conflicts: {loadError}</p>
	{:else if conflicts === null}
		<p class="muted">Loading conflicts...</p>
	{:else if conflicts.length === 0}
		<p class="muted">No conflicts to review.</p>
	{:else}
		{#each conflicts as row (row.conflict_id)}
			<article
				class="conflict"
				data-testid="cloudsync-conflict-row"
				data-conflict-id={row.conflict_id}
				data-table={row.table}
			>
				<h3>
					{row.table}
					<span class="muted">{row.primary_key.join(', ')}</span>
					<span class="muted">{conflictKindLabel(row.kind)}</span>
				</h3>
				<div class="versions">
					<div data-testid="conflict-this-version">
						<h4>This one</h4>
						<ul>
							{#each conflictVersionLines(row.this_version) as line}
								<li>{line}</li>
							{/each}
						</ul>
					</div>
					<div data-testid="conflict-other-version">
						<h4>The other</h4>
						<ul>
							{#each conflictVersionLines(row.other_version) as line}
								<li>{line}</li>
							{/each}
						</ul>
					</div>
				</div>
				<div class="choices">
					{#each CONFLICT_CHOICES as choice (choice.id)}
						<button
							type="button"
							data-testid={`conflict-${choice.id.replace('_', '-')}`}
							title={choiceTitle(row, choice.id, choice.title)}
							disabled={choiceDisabled(row, choice.id)}
							onclick={() => onResolve(row, choice.id)}
						>
							{choice.label}
						</button>
					{/each}
				</div>
			</article>
		{/each}
	{/if}
</section>

<style>
	.head {
		display: flex;
		justify-content: flex-end;
		margin-bottom: 0.5rem;
	}
	.conflict {
		border-top: 1px solid var(--border);
		padding: 0.5rem 0;
	}
	.conflict h3 {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin: 0 0 0.25rem;
		font-size: 12px;
	}
	.conflict h4 {
		margin: 0;
		font-size: 11px;
	}
	.versions {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 12px;
	}
	.versions ul {
		margin: 0;
		padding-left: 1rem;
		font-size: 11px;
		word-break: break-all;
	}
	.choices {
		display: flex;
		gap: 8px;
		margin-top: 0.5rem;
	}
	button {
		background: var(--bg);
		color: var(--fg);
		border: 1px solid var(--border);
		border-radius: 6px;
		padding: 4px 8px;
		cursor: pointer;
	}
	button:disabled {
		cursor: not-allowed;
		opacity: 0.5;
	}
	.muted {
		color: var(--muted);
	}
	.err {
		color: var(--danger);
	}
</style>
