<script lang="ts">
	/**
	 * Bindings table for one device's map (#10080), modelled on the rekordbox
	 * MIDI window. An installed map lists its bindings with a Delete per row,
	 * saved with PUT /api/v1/midi/maps/{id}; a built-in map is read-only here
	 * and offers Copy to installed map, which saves an installed copy under
	 * the id MIDI Learn would give the device. The table logic lives in
	 * midi-map-editor.ts; this file renders it and saves what it returns.
	 */
	import { RB_API_BASE } from '$lib/rb/api-rb';
	import { loadInstalledDeviceMaps, type InstalledMapDoc } from '$lib/rb/midi/installed-maps';
	import type { DeviceMap } from '$lib/rb/midi/midi-types';
	import { guidedSetupMapId } from './midi-learn-wizard';
	import { copyBuiltin, deleteBinding, editorRows, filterRows } from './midi-map-editor';

	let {
		deviceName,
		installedId,
		builtin,
		onclose
	}: {
		deviceName: string;
		/** The installed map's id, or null when the device runs a built-in map. */
		installedId: string | null;
		/** The built-in map, used only when `installedId` is null. */
		builtin: DeviceMap | null;
		onclose: () => void;
	} = $props();

	let doc = $state<InstalledMapDoc | null>(null);
	let query = $state('');
	let busy = $state(false);
	let error = $state<string | null>(null);

	const draft: InstalledMapDoc | null = $derived(
		installedId === null && builtin !== null
			? copyBuiltin(builtin, { id: guidedSetupMapId(deviceName), model: deviceName })
			: null
	);
	const shown: InstalledMapDoc | null = $derived(doc ?? draft);
	const rows = $derived(shown === null ? [] : filterRows(editorRows(shown), query));

	function _mapUrl(id: string): string {
		return `${RB_API_BASE}/api/v1/midi/maps/${encodeURIComponent(id)}`;
	}

	async function _load(id: string): Promise<void> {
		const r = await fetch(_mapUrl(id), { headers: { Accept: 'application/json' } });
		if (!r.ok) throw new Error(`loading map ${id} failed (HTTP ${r.status})`);
		doc = (await r.json()) as InstalledMapDoc;
	}

	async function _save(next: InstalledMapDoc): Promise<void> {
		busy = true;
		error = null;
		try {
			const r = await fetch(_mapUrl(next.id), {
				method: 'PUT',
				headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
				body: JSON.stringify(next)
			});
			if (!r.ok) throw new Error(`saving map ${next.id} failed (HTTP ${r.status})`);
			await loadInstalledDeviceMaps();
			await _load(next.id);
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		} finally {
			busy = false;
		}
	}

	function removeRow(index: number): void {
		if (doc !== null) void _save(deleteBinding(doc, index));
	}

	function copyToInstalled(): void {
		if (draft !== null) void _save(draft);
	}

	$effect(() => {
		if (installedId !== null) {
			_load(installedId).catch((e: unknown) => {
				error = e instanceof Error ? e.message : String(e);
			});
		}
	});
</script>

<div class="map-editor">
	<div class="map-editor-bar">
		<input class="filter" type="search" placeholder="Filter bindings" bind:value={query} />
		{#if doc === null && draft !== null}
			<button class="action" disabled={busy} onclick={copyToInstalled}>Copy to installed map</button
			>
		{/if}
		<button class="action" onclick={onclose}>Close</button>
	</div>
	{#if error !== null}
		<p class="error">{error}</p>
	{/if}
	<table>
		<thead>
			<tr><th>Source</th><th>Action</th><th>Flags</th><th>Provenance</th><th></th></tr>
		</thead>
		<tbody>
			{#each rows as row (row.index)}
				<tr>
					<td>{row.source}</td>
					<td>{row.shift ? `SHIFT + ${row.label}` : row.label}</td>
					<td>{row.flags.join(', ')}</td>
					<td><span class="chip" class:chip-dim={!row.chip.verified}>{row.chip.text}</span></td>
					<td>
						{#if doc !== null}
							<button class="action" disabled={busy} onclick={() => removeRow(row.index)}
								>Delete</button
							>
						{/if}
					</td>
				</tr>
			{/each}
		</tbody>
	</table>
</div>

<style>
	.map-editor {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-size: var(--rb-fs-label);
	}
	.map-editor-bar {
		display: flex;
		gap: 6px;
		align-items: center;
	}
	.filter {
		flex: 1 1 auto;
		min-width: 0;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		color: var(--rb-text);
		font-size: var(--rb-fs-label);
	}
	.action {
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		padding: 2px 8px;
		cursor: pointer;
	}
	.action:disabled {
		opacity: 0.45;
		cursor: default;
	}
	.error {
		margin: 0;
		color: var(--rb-red);
	}
	table {
		border-collapse: collapse;
		width: 100%;
	}
	th,
	td {
		text-align: left;
		padding: 1px 4px;
		border-bottom: 1px solid var(--rb-border);
		color: var(--rb-text);
	}
	.chip {
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		padding: 0 4px;
	}
	.chip-dim {
		color: var(--rb-text-dim);
	}
</style>
