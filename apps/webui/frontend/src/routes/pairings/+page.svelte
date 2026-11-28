<script lang="ts">
	import { onMount } from 'svelte';
	import { ApiError, createPairing, deletePairing, getTrack, listPairings, type Pairing } from '$lib/api';
	import { pushToast } from '$lib/stores.svelte';
	import { describeLoadError } from '$lib/route-load-state';

	let pairings = $state<Pairing[]>([]);
	let loading = $state(true);
	let loadError = $state<string | null>(null);
	let source = $state('');
	let fromId = $state('');
	let toId = $state('');
	let notes = $state('');
	// A filter change while a load is in flight must not let the older answer win.
	let loadSeq = 0;
	// "Artist - Title" per stable_id, so rows read as tracks rather than raw ids.
	// An id whose lookup fails stays shown as the id, with a tooltip saying why:
	// a 404 is remembered as "not in the library"; any other failure is kept
	// only until the next load, which retries it.
	let labels = $state<Record<string, string>>({});
	let missing = $state<Record<string, true>>({});
	let lookupErrors = $state<Record<string, string>>({});
	// One lookup per id at a time, so an older failure cannot land after a
	// newer success for the same track.
	const inflight = new Set<string>();

	async function resolveLabels(rows: Pairing[]): Promise<void> {
		const ids = new Set<string>();
		for (const p of rows) {
			ids.add(p.from_stable_id);
			ids.add(p.to_stable_id);
		}
		await Promise.all(
			[...ids]
				.filter((id) => !(id in labels) && !(id in missing) && !inflight.has(id))
				.map(async (id) => {
					inflight.add(id);
					try {
						const { track } = await getTrack(id);
						const name = track.title ?? id;
						labels[id] = track.artist ? `${track.artist} - ${name}` : name;
						delete lookupErrors[id];
					} catch (exc) {
						if (exc instanceof ApiError && exc.status === 404) missing[id] = true;
						else lookupErrors[id] = describeLoadError(exc);
					} finally {
						inflight.delete(id);
					}
				})
		);
	}

	async function load(): Promise<void> {
		const seq = ++loadSeq;
		loading = true;
		loadError = null;
		try {
			const next = await listPairings(source || undefined);
			if (seq !== loadSeq) return;
			pairings = next;
			void resolveLabels(next);
		} catch (exc) {
			if (seq !== loadSeq) return;
			pairings = [];
			loadError = describeLoadError(exc);
		} finally {
			if (seq === loadSeq) loading = false;
		}
	}

	async function create(): Promise<void> {
		if (!fromId || !toId) {
			pushToast('Both track IDs required', 'error');
			return;
		}
		try {
			await createPairing({ from_stable_id: fromId, to_stable_id: toId, notes });
		} catch (exc) {
			pushToast(`Add pairing failed: ${describeLoadError(exc)}`, 'error');
			return;
		}
		fromId = toId = notes = '';
		await load();
		pushToast('Pairing created');
	}

	async function remove(p: Pairing): Promise<void> {
		// Client-side etag computation mirrors server: sha1(pairing_id + ":" + updated_at)
		const etag = await sha1Etag(p.pairing_id, p.updated_at);
		try {
			await deletePairing(p.pairing_id, etag);
			await load();
			pushToast('Deleted');
		} catch (exc) {
			pushToast(`Delete failed: ${exc}`, 'error');
		}
	}

	async function sha1Etag(id: string, mtime: string): Promise<string> {
		const bytes = new TextEncoder().encode(`${id}:${mtime}`);
		const hash = await crypto.subtle.digest('SHA-1', bytes);
		const hex = Array.from(new Uint8Array(hash))
			.map((b) => b.toString(16).padStart(2, '0'))
			.join('');
		return `"${hex}"`;
	}

	onMount(() => {
		void load();
	});
</script>

{#snippet trackCell(id: string)}
	<td><a
		href={`/track/${id}`}
		title={missing[id]
			? `Track ${id} is not in the library`
			: lookupErrors[id]
				? `Could not look up track ${id}: ${lookupErrors[id]}`
				: id}>{labels[id] ?? id}</a></td>
{/snippet}

<header class="admin-page-head">
	<div>
		<h2>Pairings</h2>
		<p class="admin-lede">
			Tracks you know mix well into each other. Open DJ suggests the paired track when the first
			one is on a deck.
		</p>
	</div>
</header>
<form class="pair-form" onsubmit={(e) => { e.preventDefault(); create(); }}>
	<input placeholder="First track ID" aria-label="From track ID" title="The track ID shown in the track's page address (/track/ID)" bind:value={fromId} />
	<input placeholder="Next track ID" aria-label="To track ID" title="The track ID shown in the track's page address (/track/ID)" bind:value={toId} />
	<input placeholder="Notes (optional)" bind:value={notes} maxlength="1000" />
	<button class="primary" type="submit">Add pairing</button>
</form>

<div class="spaced">
	<label class="filter">Show <select bind:value={source} onchange={load}>
		<option value="">all</option>
		<option value="manual">added by you</option>
		<option value="learned">learned from your sets</option>
		<option value="ai">suggested by the assistant</option>
	</select></label>
</div>

{#if loadError !== null}
	<div class="load-error" role="alert">
		<p>Could not load pairings: {loadError}</p>
		<button type="button" onclick={() => void load()}>Retry</button>
	</div>
{:else if loading && pairings.length === 0}
	<p class="muted spaced">Loading pairings...</p>
{:else if pairings.length === 0}
	<p class="admin-empty" role="status">
		{source === ''
			? 'No pairings yet. Paste two track IDs above (each track page address ends in its ID), or load two tracks in Gig and press Create pairing.'
			: 'No pairings of this kind. Choose all to see every pairing.'}
	</p>
{:else}
	<table class="library spaced">
		<thead>
			<tr><th>From</th><th>&rarr;</th><th>To</th><th>Source</th><th>Notes</th><th></th></tr>
		</thead>
		<tbody>
			{#each pairings as p}
				<tr>
					{@render trackCell(p.from_stable_id)}
					<td>{p.direction}</td>
					{@render trackCell(p.to_stable_id)}
					<td>{p.source}</td>
					<td>{p.notes ?? ''}</td>
					<td><button onclick={() => remove(p)} title="Delete this pairing" aria-label="Delete this pairing">×</button></td>
				</tr>
			{/each}
		</tbody>
	</table>
{/if}

<style>
	.muted {
		color: var(--muted);
	}
	.spaced {
		margin-top: 12px;
	}
	.pair-form {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	.pair-form input {
		min-width: 200px;
	}
	.filter {
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
		text-transform: uppercase;
		letter-spacing: 0.05em;
	}
	.filter select {
		margin-left: 6px;
		text-transform: none;
		letter-spacing: 0;
	}
	.load-error {
		margin-top: 12px;
		display: flex;
		align-items: center;
		gap: 8px;
		color: var(--danger);
	}
	.load-error p {
		margin: 0;
	}
</style>
