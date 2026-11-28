<script lang="ts">
	/**
	 * One booth unit (a deck, a channel strip, the crossfader or the master): who holds it, GRAB or
	 * RELEASE, a pending grab (YIELD / REFUSE), the turn lock, the engine's refusal reason and, for a
	 * deck, its transfer state; dimmed while its shown playhead is stale (B2BBOOTH-52..57, 59).
	 * Renders `BoothUnitRowView` from booth-view.ts and decides nothing.
	 */
	import type { BoothActionKind, BoothUnitRowView } from './booth-view';

	let { row, onaction }: { row: BoothUnitRowView; onaction: (kind: BoothActionKind) => void } =
		$props();
	const chips = $derived(
		[row.pending, row.lock, row.outcome, row.note, row.transfer].filter((c) => c !== null)
	);
</script>

<li
	class="unit"
	class:dim={row.dim !== null}
	title={row.dim ?? undefined}
	data-testid="booth-unit"
	data-unit={row.unit}
>
	<span class="u-label" title={row.label.title}>{row.label.text}</span>
	<span
		class="u-holder"
		class:mine={row.holder.mine}
		class:free={row.holder.free}
		title={row.holder.title}
		data-testid="booth-unit-holder">{row.holder.text}</span
	>
	<span class="u-actions">
		{#each row.actions as action (action.kind)}
			<button
				type="button"
				class="rb-lit-button"
				disabled={action.disabled !== null}
				title={action.disabled === null
					? action.title
					: `${action.title} (inert: ${action.disabled})`}
				data-testid={`booth-${action.kind}`}
				onclick={() => onaction(action.kind)}>{action.label}</button
			>
		{/each}
	</span>
	{#if chips.length > 0}
		<span class="u-chips">
			{#if row.pending !== null}<span
					class="chip"
					title={row.pending.title}
					data-testid="booth-unit-pending">{row.pending.text}</span
				>{/if}
			{#if row.lock !== null}<span
					class="chip warn"
					title={row.lock.title}
					data-testid="booth-unit-lock">{row.lock.text}</span
				>{/if}
			{#if row.outcome !== null}<span
					class="chip bad"
					title={row.outcome.title}
					data-testid="booth-unit-outcome">{row.outcome.text}</span
				>{/if}
			{#if row.note !== null}<span
					class="chip bad"
					title={row.note.title}
					data-testid="booth-unit-note">{row.note.text}</span
				>{/if}
			{#if row.transfer !== null}<span
					class="chip num"
					title={row.transfer.title}
					data-testid="booth-unit-transfer">{row.transfer.text}</span
				>{/if}
		</span>
	{/if}
</li>

<style>
	.unit {
		display: grid;
		grid-template-columns: 54px 1fr auto;
		gap: 2px 6px;
		align-items: center;
	}
	.unit.dim {
		opacity: 0.5;
	}
	.u-label {
		color: var(--rb-text-dim);
		letter-spacing: 0.06em;
	}
	.u-holder {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.u-holder.mine {
		color: var(--rb-link-ok);
	}
	.u-holder.free {
		color: var(--rb-text-dim);
	}
	.u-actions {
		display: inline-flex;
		gap: 4px;
	}
	.u-chips {
		grid-column: 2 / -1;
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
	}
	.chip {
		padding: 1px 4px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		line-height: 1.2;
	}
	.chip.warn {
		border-color: var(--rb-link-warn);
	}
	.chip.bad {
		border-color: var(--rb-link-bad);
	}
	.num {
		font-variant-numeric: tabular-nums;
	}
</style>
