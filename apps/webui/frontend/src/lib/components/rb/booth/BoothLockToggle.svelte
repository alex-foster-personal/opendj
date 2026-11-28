<script lang="ts">
	/** "Lock my half on my turn" (this DJ's own setting) and the partner's, read only (B2BBOOTH-55). */
	import type { BoothScreen } from './booth-view';

	let { lock, ontoggle }: { lock: NonNullable<BoothScreen['lock']>; ontoggle: () => void } =
		$props();
</script>

<div class="line">
	<button
		type="button"
		class="rb-lit-button"
		aria-pressed={lock.on}
		disabled={lock.disabled !== null}
		title={lock.disabled === null ? lock.title : `${lock.title} (inert: ${lock.disabled})`}
		data-testid="booth-lock-half"
		onclick={ontoggle}>{lock.label}</button
	>
	<span class="partner" title={lock.partner.title} data-testid="booth-lock-partner"
		>{lock.partner.text}</span
	>
</div>

<style>
	.line {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}
	.partner {
		color: var(--rb-text-dim);
	}
</style>
