<script lang="ts">
	/**
	 * The edit modal's stem rows (item 7, owner Mon 16 Nov 2026): this slot's four stems on or off,
	 * plus a reset back to the original mix (saved at once, not live). The EQ, filter and level moved to the channel strip
	 * (SampleMixStrip, EDGESAMP-16448); like it, every change goes to `onmove`, and the edit page
	 * applies it at once and saves it debounced (PATCH /slots/{id} `vector`, agent verb
	 * `sampler_slot_update vector=`). Stems only play on a track whose stem-set exists; otherwise
	 * the toggles are off limits and say why.
	 */
	import { stemOn, vectorWithStem } from '$lib/player/sampler/sample-mix';
	import type { LiveMix } from '$lib/player/sampler/sample-live-mix';
	import { VECTOR_STEM_PARTS, type VectorStemPart } from '$lib/player/sampler/sampler-stem-mix';
	import type { SamplerSlot } from '$lib/player/sampler/sampler-types';

	let {
		slot,
		mix,
		onmove,
		onreset
	}: {
		slot: SamplerSlot;
		mix: LiveMix;
		onmove: (mix: LiveMix) => void;
		/** save `vector: null`, so the slot answers its original mix again */
		onreset: () => void;
	} = $props();

	const STEM_TIP = 'Turn this part of the track on or off when the sample plays.';
	const NO_STEMS =
		'This track has no stems yet, so the sample plays the full mix. Separate the track on a deck to use stems here.';
	const RESET_TIP = 'Put the EQ, filter and stems back to how this sample was captured.';
	const LABEL: Record<VectorStemPart, string> = {
		vocals: 'Vocals',
		drums: 'Drums',
		bass: 'Bass',
		inst: 'Inst'
	};

	const stemsUsable = $derived(slot.stems_ready);
</script>

<div class="mix" data-testid="edit-sample-mix">
	<div class="stems">
		<span class="lbl" data-tip={stemsUsable ? STEM_TIP : NO_STEMS}>Stems</span>
		{#each VECTOR_STEM_PARTS as part (part)}
			<button
				type="button"
				class="stem"
				aria-pressed={stemOn(mix.vector, part)}
				disabled={!stemsUsable}
				data-part={part}
				data-tip={stemsUsable ? STEM_TIP : NO_STEMS}
				title={stemsUsable ? STEM_TIP : NO_STEMS}
				onclick={() =>
					onmove({ ...mix, vector: vectorWithStem(mix.vector, part, !stemOn(mix.vector, part)) })}
				>{LABEL[part]}</button
			>
		{/each}
		{#if mix.vector !== null}
			<button type="button" class="reset" data-tip={RESET_TIP} title={RESET_TIP} onclick={onreset}
				>Reset mix</button
			>
		{/if}
	</div>
	{#if !stemsUsable}
		<div class="note" data-testid="edit-sample-mix-no-stems">{NO_STEMS}</div>
	{/if}
</div>

<style>
	.mix {
		display: grid;
		gap: 8px;
	}
	.stems {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}
	.lbl {
		font: 13px var(--es-font-display);
		text-transform: uppercase;
		letter-spacing: 0.6px;
		color: var(--es-muted);
		min-width: 52px;
	}
	.stem,
	.reset {
		font: 13px var(--es-font-body);
		background: var(--es-raised);
		color: var(--es-muted);
		border: 1px solid var(--es-line);
		border-radius: 4px;
		padding: 3px 9px;
		cursor: pointer;
	}
	.stem[aria-pressed='true'] {
		background: var(--es-accent);
		color: var(--es-accent-ink);
		border-color: var(--es-accent);
	}
	.stem:disabled {
		background: transparent;
		color: var(--es-dim);
		cursor: not-allowed;
	}
	.reset {
		margin-left: auto;
		background: transparent;
	}
	.note {
		font: 12px var(--es-font-body);
		color: var(--es-dim);
	}
</style>
