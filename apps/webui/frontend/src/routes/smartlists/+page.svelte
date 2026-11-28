<script lang="ts">
	import { goto } from '$app/navigation';
	import { onMount } from 'svelte';
	import { createSmartlist, listSmartlists, type SmartlistOut } from '$lib/smartlists/http';
	import { pushToast } from '$lib/stores.svelte';

	const STARTER_RULE = { field: 'rating', op: '>=', value: 0 } as const;

	let smartlists = $state<SmartlistOut[]>([]);
	let loading = $state(true);
	let newName = $state('');
	let creating = $state(false);
	let createError = $state<string | null>(null);

	async function create(): Promise<void> {
		const name = newName.trim();
		if (name.length === 0) {
			createError = 'Name a smartlist before creating it.';
			return;
		}
		creating = true;
		createError = null;
		try {
			const created = await createSmartlist({
				name,
				rule: { ...STARTER_RULE }
			});
			pushToast(`Created ${created.smartlist.name}.`);
			await goto(`/smartlists/${created.smartlist.id}`);
		} catch (exc) {
			createError = `${exc}`;
			pushToast(`Failed to create smartlist: ${exc}`, 'error');
		} finally {
			creating = false;
		}
	}

	onMount(async () => {
		try {
			smartlists = await listSmartlists();
		} catch (exc) {
			pushToast(`Failed to load smartlists: ${exc}`, 'error');
		} finally {
			loading = false;
		}
	});
</script>

<header class="admin-page-head">
	<div>
		<h2>Smartlists</h2>
		<p class="admin-lede">
			Playlists that fill themselves from rules, such as rating, BPM or genre. Name one to open its
			rule editor.
		</p>
	</div>
</header>

<form
	class="create-row"
	onsubmit={(event) => {
		event.preventDefault();
		void create();
	}}
>
	<label>
		Name
		<input bind:value={newName} placeholder="New smartlist" disabled={creating} />
	</label>
	<button class="primary" type="submit" disabled={creating || newName.trim().length === 0}>
		{creating ? 'Creating...' : 'Create smartlist'}
	</button>
	{#if createError}
		<p class="create-error" role="alert">{createError}</p>
	{/if}
</form>

{#if loading}
	<p class="admin-lede">Loading...</p>
{:else if smartlists.length === 0}
	<p class="admin-empty" role="status">
		No smartlists yet. Type a name above and press Create smartlist.
	</p>
{:else}
	<table class="library">
		<thead>
			<tr>
				<th>Name</th>
				<th>Order by</th>
				<th>Uses</th>
				<th>Last evaluated</th>
			</tr>
		</thead>
		<tbody>
			{#each smartlists as s (s.id)}
				<tr onclick={() => (window.location.href = `/smartlists/${s.id}`)}>
					<td><a href={`/smartlists/${s.id}`}>{s.name}</a></td>
					<td>{s.order_by}</td>
					<td>
						{#each s.referenced_fields as field (field)}
							<span class="chip">{field}</span>
						{/each}
					</td>
					<td>{s.last_evaluated_at ?? 'never'}</td>
				</tr>
			{/each}
		</tbody>
	</table>
{/if}

<style>
	.create-row {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		align-items: end;
		margin: 0 0 14px;
	}
	.create-row label {
		display: flex;
		flex-direction: column;
		gap: 3px;
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
		text-transform: uppercase;
		letter-spacing: 0.05em;
	}
	.create-error {
		color: var(--danger);
		flex-basis: 100%;
		margin: 0;
	}
</style>
