<script lang="ts">
	// GIGLEAVE-16473: leaving Gig while a deck plays. Return is focused, so
	// Enter and Space keep the set; Esc does too. aria-modal keeps the page's
	// capture-phase hotkeys (Space is play) off keys typed in here (#14604).
	import { onMount } from 'svelte';
	import {
		gigLeaveStopNote,
		type GigLeaveChoice,
		type GigLeavePending
	} from '$lib/rb/gig-leave-guard.svelte';

	let {
		pending,
		onChoose
	}: { pending: GigLeavePending; onChoose: (choice: GigLeaveChoice) => void } = $props();

	let dialogEl: HTMLDivElement | undefined = $state();
	let returnEl: HTMLButtonElement | undefined = $state();

	onMount(() => returnEl?.focus());

	function onKeydown(event: KeyboardEvent): void {
		if (event.key !== 'Escape') return;
		event.preventDefault();
		event.stopPropagation();
		onChoose('return');
	}

	/** Focus stays in the modal, so a key can never reach the decks behind it. */
	function onFocusOut(event: FocusEvent): void {
		const next = event.relatedTarget;
		if (next instanceof Node && dialogEl?.contains(next)) return;
		queueMicrotask(() => returnEl?.focus());
	}
</script>

<div class="gig-leave-backdrop" role="presentation">
	<div
		bind:this={dialogEl}
		class="gig-leave"
		role="dialog"
		aria-modal="true"
		aria-labelledby="gig-leave-title"
		aria-describedby="gig-leave-note"
		data-testid="gig-leave-modal"
		tabindex="-1"
		onkeydown={onKeydown}
		onfocusout={onFocusOut}
	>
		<h2 id="gig-leave-title">The decks are playing</h2>
		<p id="gig-leave-note">{gigLeaveStopNote(pending)}</p>
		<div class="gig-leave-actions">
			<button
				bind:this={returnEl}
				class="primary"
				data-testid="gig-leave-return"
				title="Stay on Gig; the set keeps playing (Enter, Space or Esc)"
				onclick={() => onChoose('return')}>Return to Gig</button
			>
			<button
				data-testid="gig-leave-go"
				title={gigLeaveStopNote(pending)}
				onclick={() => onChoose('go')}>Go to {pending.label}</button
			>
			{#if pending.keep_allowed}
				<button
					data-testid="gig-leave-keep"
					title="The decks keep playing; a green RETURN TO GIG in the top bar brings you back"
					onclick={() => onChoose('keep')}>Go to {pending.label}, keep the set playing</button
				>
			{/if}
		</div>
	</div>
</div>

<style>
	.gig-leave-backdrop {
		position: fixed;
		inset: 0;
		z-index: 1000;
		display: grid;
		place-items: center;
		background: rgb(0 0 0 / 55%);
	}
	.gig-leave {
		max-width: 440px;
		padding: 16px 18px;
		border: 1px solid var(--rb-border);
		border-radius: 4px;
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		font-family: var(--rb-font);
	}
	h2 {
		margin: 0 0 8px;
		font-size: 14px;
	}
	p {
		margin: 0 0 14px;
		color: var(--rb-text-dim);
		line-height: 1.4;
	}
	.gig-leave-actions {
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	button {
		padding: 6px 10px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		background: var(--rb-panel);
		color: var(--rb-text);
		text-align: left;
		cursor: pointer;
	}
	button.primary {
		border-color: var(--rb-accent, #2b8cff);
		font-weight: 600;
	}
	button:focus-visible {
		outline: 2px solid var(--rb-accent, #2b8cff);
		outline-offset: 1px;
	}
</style>
