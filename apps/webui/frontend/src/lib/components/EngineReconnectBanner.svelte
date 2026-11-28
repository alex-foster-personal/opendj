<script lang="ts">
	/**
	 * "Backend restarting" strip (ENGINE-RECONNECT-WEBUI). Shown while the
	 * engine does not answer, from the desktop shell's supervisor state or the
	 * page's own health probe, plus how many comments wait in the outbox.
	 */
	import { onMount } from 'svelte';
	import { engineConnection } from '$lib/rb/engine-connection.svelte';
	import { feedbackState } from '$lib/rb/feedback-store.svelte';

	let now = $state(Date.now());
	onMount(() => {
		const id = setInterval(() => (now = Date.now()), 1_000);
		return () => clearInterval(id);
	});

	const visible = $derived(engineConnection.status === 'reconnecting' || feedbackState.queued > 0);
	const seconds = $derived(
		engineConnection.nextRetryAt === null
			? null
			: Math.max(0, Math.ceil((engineConnection.nextRetryAt - now) / 1000))
	);
</script>

{#if visible}
	<div
		class="engine-reconnect"
		role="status"
		aria-live="polite"
		data-testid="engine-reconnect-banner"
	>
		{#if engineConnection.status === 'reconnecting'}
			<strong>Backend restarting</strong>
			{#if engineConnection.attempt > 0}- attempt {engineConnection.attempt}{/if}{#if seconds !== null},
				next try in {seconds} s{/if}.
		{/if}
		{#if feedbackState.queued > 0}
			{feedbackState.queued} comment{feedbackState.queued === 1 ? '' : 's'} kept on this computer, sent
			when it is back.
		{:else if engineConnection.status === 'reconnecting'}
			Comments you save are kept and sent when it is back.
		{/if}
	</div>
{/if}

<style>
	.engine-reconnect {
		background: var(--warning);
		color: var(--on-danger);
		padding: 0.5rem 1rem;
		font-weight: 600;
		text-align: center;
	}
</style>
