<script lang="ts">
	// PLNAME-16491: the in-theme name prompt for the browser's "Save as
	// playlist" actions. window.prompt is not implemented in Electron (it
	// returns nothing), so those buttons did nothing in the desktop app.
	// Enter saves, Esc or Cancel closes; an empty name stays open and says so.
	import { onMount } from 'svelte';

	let {
		title,
		initial,
		onsubmit,
		oncancel
	}: {
		title: string;
		initial: string;
		onsubmit: (name: string) => void;
		oncancel: () => void;
	} = $props();

	// The draft starts from the caller's suggestion and is the dialog's own from then on.
	let name = $state('');
	let status = $state('');
	let inputEl: HTMLInputElement | undefined = $state();

	onMount(() => {
		name = initial;
		inputEl?.focus();
		inputEl?.select();
	});

	function submit(): void {
		const trimmed = name.trim();
		if (trimmed === '') {
			status = 'Type a name for the playlist.';
			return;
		}
		onsubmit(trimmed);
	}

	function onkeydown(event: KeyboardEvent): void {
		if (event.key === 'Escape') {
			event.preventDefault();
			event.stopPropagation();
			oncancel();
		} else if (event.key === 'Enter') {
			event.preventDefault();
			submit();
		}
	}
</script>

<div class="backdrop" role="presentation" onpointerdown={oncancel}></div>
<div
	class="dialog"
	role="dialog"
	aria-modal="true"
	aria-label={title}
	tabindex="-1"
	data-testid="name-prompt-dialog"
	{onkeydown}
>
	<h3>{title}</h3>
	<input
		type="text"
		maxlength="120"
		aria-label="Playlist name"
		data-testid="name-prompt-input"
		bind:this={inputEl}
		bind:value={name}
	/>
	<p class="status" role="status">{status}</p>
	<div class="acts">
		<button type="button" onclick={oncancel}>Cancel</button>
		<button type="button" class="go" data-testid="name-prompt-save" onclick={submit}>Save</button>
	</div>
</div>

<style>
	.backdrop {
		position: fixed;
		inset: 0;
		z-index: 80;
		background: rgba(0, 0, 0, 0.35);
	}
	.dialog {
		position: fixed;
		top: 30%;
		left: 50%;
		z-index: 81;
		transform: translateX(-50%);
		box-sizing: border-box;
		width: min(360px, calc(100vw - 32px));
		display: grid;
		gap: 8px;
		padding: 12px 14px;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 4px;
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-browser);
	}
	h3 {
		margin: 0;
		font-size: 13px;
	}
	input {
		box-sizing: border-box;
		width: 100%;
		padding: 5px 7px;
		background: var(--rb-bg);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		font: inherit;
	}
	input:focus {
		outline: none;
		border-color: var(--rb-accent);
	}
	input:focus-visible,
	button:focus-visible {
		outline: 2px solid var(--rb-focus-ring);
		outline-offset: 2px;
	}
	.status {
		min-height: 1em;
		margin: 0;
		color: var(--rb-warn-text);
	}
	.acts {
		display: flex;
		justify-content: flex-end;
		gap: 6px;
	}
	button {
		padding: 4px 12px;
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		font: inherit;
		cursor: pointer;
	}
	button.go {
		background: var(--rb-accent);
		border-color: var(--rb-accent);
		color: var(--rb-on-accent);
	}
</style>
