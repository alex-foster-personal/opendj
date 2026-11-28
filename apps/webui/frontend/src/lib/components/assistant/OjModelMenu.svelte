<script lang="ts">
	/**
	 * The OJ panel's Model menu (OJ backlog B8): which model answers, from a short list, with what
	 * each costs and what the last message cost. Presentational: the sidebar reads and writes the
	 * route. Agents: GET/PUT /api/v1/assistant/model, `opendj oj model`, MCP assistant_model.
	 */
	import type { ModelState } from '$lib/assistant/assistant-api';
	import { modelButtonLabel } from '$lib/assistant/oj-model-label';

	let {
		model,
		lastCost = null,
		error = null,
		onopen,
		onchange
	}: {
		/** null while the engine is asked. */
		model: ModelState | null;
		/** The last message's provider cost in USD, null when unknown. */
		lastCost?: number | null;
		error?: string | null;
		onopen: () => void;
		onchange: (id: string) => void;
	} = $props();

	let open = $state(false);
	let root: HTMLDivElement | undefined = $state();

	function toggle(): void {
		open = !open;
		if (open) onopen();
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

<div class="model" bind:this={root} onkeydown={onKey} role="presentation">
	<button
		type="button"
		class="icon model-button"
		aria-haspopup="true"
		aria-expanded={open}
		aria-label="Choose OJ's model"
		title={open ? undefined : "Choose OJ's model"}
		data-testid="oj-model-button"
		onclick={toggle}>{modelButtonLabel(model)}</button
	>
	{#if open}
		<div class="menu" role="radiogroup" aria-label="OJ's model" data-testid="oj-model-menu">
			<p class="head">Model</p>
			{#if model === null}
				<p class="muted">{error ?? 'Reading...'}</p>
			{:else}
				{#each model.choices as choice (choice.id)}
					<label>
						<input
							type="radio"
							name="oj-model"
							checked={model.model === choice.id}
							disabled={Boolean(model.env_override)}
							onchange={() => onchange(choice.id)}
						/>
						<span>{choice.label} <span class="muted">{choice.note}</span></span>
					</label>
				{/each}
				<p class="muted id">{model.model}</p>
				{#if lastCost !== null}<p class="muted" data-testid="oj-model-cost">
						Last message: ${lastCost.toFixed(4)}
					</p>{/if}
				{#if model.env_override}<p class="muted">
						Set by MDT_ASSISTANT_MODEL on this computer.
					</p>{/if}
				{#if error}<p class="error" role="alert">{error}</p>{/if}
			{/if}
		</div>
	{/if}
</div>

<style>
	.model {
		position: relative;
	}
	.model-button {
		font-size: 0.85em;
		white-space: nowrap;
	}
	.menu {
		position: absolute;
		right: 0;
		top: calc(100% + 4px);
		z-index: 2;
		min-width: 250px;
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
		color: var(--sb-muted);
		font-size: 0.85em;
	}
	.id {
		margin: 0;
	}
	.error {
		margin: 0;
		color: var(--sb-danger);
		font-size: 0.85em;
	}
</style>
