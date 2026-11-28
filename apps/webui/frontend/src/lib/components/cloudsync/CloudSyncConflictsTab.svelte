<script lang="ts">
	/**
	 * /cloudsync Conflicts tab (issue #11304, parent #3868): quarantined
	 * identity conflicts and same-window LWW overwrites, each with both
	 * versions and Keep this one / Keep the other / Keep both.
	 *
	 * HTTP twins only (sibling #11303): GET /api/v1/cloudsync/conflicts and
	 * POST /api/v1/cloudsync/conflicts/{conflict_id}/resolve. The tab never
	 * writes the DB and never drops a row locally: after every resolve it
	 * re-reads the same list endpoint, so what it shows is what the backend says.
	 */
	import { onMount } from 'svelte';

	import {
		listCloudSyncConflicts,
		resolveCloudSyncConflict,
		type ConflictChoice,
		type ConflictOut
	} from '$lib/api-cloudsync';

	import { keepBothAllowed, resolveErrorSentence, unresolvedConflicts } from './cloudsync-view';
	import CloudSyncConflictsTabView from './CloudSyncConflictsTabView.svelte';

	let conflicts = $state<ConflictOut[] | null>(null);
	let loadError = $state<string | null>(null);
	let resolveError = $state<string | null>(null);
	let busyId = $state<string | null>(null);

	async function load(): Promise<void> {
		try {
			conflicts = unresolvedConflicts((await listCloudSyncConflicts()).conflicts);
			loadError = null;
		} catch (exc) {
			loadError = exc instanceof Error ? exc.message : String(exc);
		}
	}

	async function resolve(row: ConflictOut, choice: ConflictChoice): Promise<void> {
		if (choice === 'keep_both' && !keepBothAllowed(row.table)) return;
		busyId = row.conflict_id;
		resolveError = null;
		try {
			await resolveCloudSyncConflict(row.conflict_id, choice);
		} catch (exc) {
			resolveError = resolveErrorSentence(exc);
		} finally {
			busyId = null;
		}
		await load();
	}

	onMount(load);
</script>

<CloudSyncConflictsTabView
	{conflicts}
	{loadError}
	{resolveError}
	{busyId}
	onRefresh={() => void load()}
	onResolve={(row, choice) => void resolve(row, choice)}
/>
