<script lang="ts">
	/**
	 * This laptop's master (the Speakers switch, B2BROOM-01) as a readout, with the reminder on the
	 * control laptop that its headphone cue is independent (B2BBOOTH-58). The switch itself stays
	 * where it is (LinkRoomOutput at the top of the panel): one control, never a second copy.
	 */
	import type { BoothScreen } from './booth-view';

	let { master }: { master: NonNullable<BoothScreen['master']> } = $props();
</script>

<div class="line">
	<span title={master.title} data-testid="booth-master">{master.text}</span>
	{#if master.hint !== null}<span class="hint" title={master.hint} data-testid="booth-cue-hint"
			>{master.hint}</span
		>{/if}
</div>

<style>
	.line {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	.hint {
		color: var(--rb-text-dim);
		line-height: 1.35;
	}
</style>
