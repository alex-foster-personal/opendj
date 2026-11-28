<script lang="ts">
	// LIBORG-16489: a library imported from rekordbox before folders were kept
	// holds every rekordbox folder as an empty flat list. When rekordbox has
	// folders this library does not show, one row offers to bring them in.
	import { onMount } from 'svelte';
	import {
		applyRekordboxFolders,
		getRekordboxFolderPlan,
		type RekordboxFolderPlan
	} from '$lib/rb/api-playlist-organization';
	import { undoSessionId } from '$lib/library/undo-session';
	import { pushToast } from '$lib/stores.svelte';

	let plan = $state<RekordboxFolderPlan | null>(null);
	let busy = $state(false);

	const folderCount = $derived(
		plan === null ? 0 : plan.moves.filter((m) => m.changes.kind === 'folder').length
	);
	const listCount = $derived(
		plan === null ? 0 : plan.moves.filter((m) => m.changes.parent_id !== undefined).length
	);

	onMount(() => {
		// No rekordbox on this machine (404) is the normal case for many users: no row, no toast.
		getRekordboxFolderPlan()
			.then((read) => (plan = read))
			.catch((exc: unknown) => {
				plan = null;
				const status = (exc as { status?: unknown }).status;
				if (status !== 404)
					pushToast(`rekordbox folders could not be read: ${String(exc)}`, 'error');
			});
	});

	async function bringIn(): Promise<void> {
		busy = true;
		try {
			const done = await applyRekordboxFolders(undoSessionId());
			const skipped =
				done.skipped.length > 0 ? `, ${done.skipped.length} left where they were` : '';
			pushToast(`rekordbox folders brought in: ${done.applied.length} changes${skipped}`, 'info');
			plan = await getRekordboxFolderPlan();
		} catch (exc) {
			pushToast(`rekordbox folders did not come in: ${String(exc)}`, 'error');
		} finally {
			busy = false;
		}
	}
</script>

{#if plan !== null && !plan.is_noop}
	<div class="offer" data-testid="rekordbox-folders-offer">
		<span class="text">
			rekordbox has {folderCount > 0 ? `${folderCount} folders` : 'folders'}{listCount > 0
				? ` (${listCount} lists)`
				: ''} not shown here
		</span>
		<button
			type="button"
			data-testid="rekordbox-folders-bring-in"
			disabled={busy}
			onclick={() => void bringIn()}>Bring in</button
		>
	</div>
{/if}

<style>
	.offer {
		display: flex;
		align-items: center;
		gap: 6px;
		min-height: 22px;
		padding: 2px 6px 2px 22px;
		color: var(--rb-text);
		font-size: 11px;
	}
	.text {
		flex: 1;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		opacity: 0.8;
	}
	button {
		flex: none;
		font: inherit;
		padding: 1px 8px;
		border-radius: 3px;
		border: 1px solid var(--rb-border, currentColor);
		background: transparent;
		color: inherit;
		cursor: pointer;
	}
	button:disabled {
		opacity: 0.5;
		cursor: default;
	}
</style>
