<script lang="ts">
	/**
	 * The OJ panel's Approvals button (OJ approval modes): a short list of tick boxes; a ticked
	 * kind of action runs without asking and still shows in the conversation as done. Anything
	 * that cannot be undone always asks. Agents: GET/PUT /api/v1/assistant/approval-modes.
	 */
	import type { ApprovalGroup } from '$lib/assistant/assistant-api';

	let {
		groups,
		error = null,
		onchange
	}: {
		/** null while the engine is asked. */
		groups: ApprovalGroup[] | null;
		error?: string | null;
		onchange: (preapproved: string[]) => void;
	} = $props();

	/** Hover help on the closed button only: open, it would cover the popover's heading (OJ visual F3). */
	const APPROVALS_TOOLTIP = 'Choose what OJ may do without asking';
	let open = $state(false);
	let root: HTMLDivElement | undefined = $state();

	const ticked = $derived(groups?.filter((g) => g.preapproved).length ?? 0);
	const label = $derived(
		ticked > 0 && groups ? `Approvals ${ticked}/${groups.length}` : 'Approvals'
	);

	function toggle(id: string, on: boolean): void {
		if (!groups) return;
		onchange(groups.filter((g) => (g.id === id ? on : g.preapproved)).map((g) => g.id));
	}

	function onWindowPointer(event: PointerEvent): void {
		if (open && root && !root.contains(event.target as Node)) open = false;
	}

	function onKey(event: KeyboardEvent): void {
		if (open && event.key === 'Escape') {
			event.stopPropagation();
			open = false;
		}
	}
</script>

<svelte:window onpointerdown={onWindowPointer} />

<div class="approvals" bind:this={root} onkeydown={onKey} role="presentation">
	<button
		type="button"
		class="icon approvals-button"
		aria-haspopup="true"
		aria-expanded={open}
		title={open ? undefined : APPROVALS_TOOLTIP}
		aria-label={APPROVALS_TOOLTIP}
		data-testid="oj-approvals-button"
		onclick={() => (open = !open)}>{label}</button
	>
	{#if open}
		<div class="menu" role="group" aria-label="Approval mode" data-testid="oj-approvals-menu">
			<p class="head">Run without asking</p>
			{#if groups === null}
				<p class="muted">{error ?? 'Reading...'}</p>
			{:else}
				{#each groups as group (group.id)}
					<label>
						<input
							type="checkbox"
							checked={group.preapproved}
							data-group={group.id}
							onchange={(event) => toggle(group.id, event.currentTarget.checked)}
						/>
						{group.label}
					</label>
				{/each}
				{#if error}<p class="error" role="alert">{error}</p>{/if}
			{/if}
			<p class="muted">OJ always asks before deleting tracks.</p>
		</div>
	{/if}
</div>

<style>
	.approvals {
		position: relative;
	}
	.approvals-button {
		font-size: 0.85em;
		white-space: nowrap;
	}
	.menu {
		position: absolute;
		right: 0;
		top: calc(100% + 4px);
		z-index: 2;
		min-width: 230px;
		display: flex;
		flex-direction: column;
		gap: 6px;
		padding: 10px 12px;
		background: var(--sb-bg);
		color: var(--sb-fg);
		border: 1px solid var(--sb-line);
		border-radius: 6px;
	}
	.head {
		margin: 0;
		font-weight: 600;
	}
	label {
		display: flex;
		align-items: center;
		gap: 8px;
		cursor: pointer;
	}
	.muted {
		margin: 4px 0 0;
		color: var(--sb-muted);
		font-size: 0.85em;
	}
	.error {
		margin: 0;
		color: var(--sb-danger);
		font-size: 0.85em;
	}
</style>
