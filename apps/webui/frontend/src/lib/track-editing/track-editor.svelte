<script module lang="ts">
	export type TrackEditorSaveResult =
		{ kind: 'unchanged' } | { kind: 'saved' } | { kind: 'failed'; message: string; draft: string };

	export async function runTrackEditorSave(
		draft: string,
		initial: string,
		save: (value: string) => Promise<void>
	): Promise<TrackEditorSaveResult> {
		if (draft === initial) return { kind: 'unchanged' };
		try {
			await save(draft);
			return { kind: 'saved' };
		} catch (exc) {
			const message = exc instanceof Error ? exc.message : String(exc);
			return { kind: 'failed', message, draft };
		}
	}
</script>

<script lang="ts">
	import { onMount, tick } from 'svelte';

	let {
		initial,
		ariaLabel,
		testId = 'track-editor',
		failurePreview = null,
		onsave,
		oncancel,
		onsuccess = undefined
	}: {
		initial: string;
		ariaLabel: string;
		testId?: string;
		/** Storybook/SSR contract only: shows recoverable-failure chrome without a live save. */
		failurePreview?: string | null;
		onsave: (value: string) => Promise<void>;
		oncancel: () => void;
		/** Pass `undefined` explicitly when absent; `exactOptionalPropertyTypes`. */
		onsuccess: (() => void) | undefined;
	} = $props();

	// Seed from props for SSR; $effect.pre keeps client mounts aligned with `initial`.
	let draft = $state(initial);
	let error = $state<string | null>(failurePreview);
	let saving = $state(false);
	let inputEl = $state<HTMLInputElement | null>(null);
	// Enter then the blur it causes must save once; Escape then its blur must not save.
	let settled = $state(false);

	$effect.pre(() => {
		if (settled || saving || error !== null) return;
		draft = initial;
	});

	onMount(() => {
		void (async () => {
			await tick();
			inputEl?.focus();
			inputEl?.select();
		})();
	});

	async function commit(): Promise<void> {
		if (settled || saving) return;
		const result = await runTrackEditorSave(draft, initial, onsave);
		if (result.kind === 'unchanged') {
			settled = true;
			oncancel();
			return;
		}
		if (result.kind === 'saved') {
			settled = true;
			error = null;
			onsuccess?.();
			return;
		}
		error = result.message;
		draft = result.draft;
	}

	function cancel(): void {
		if (settled) return;
		settled = true;
		error = null;
		oncancel();
	}

	function onKeydown(event: KeyboardEvent): void {
		event.stopPropagation();
		if (event.key === 'Enter') {
			event.preventDefault();
			void commit();
		} else if (event.key === 'Escape') {
			event.preventDefault();
			cancel();
		}
	}

	function onBlur(): void {
		void commit();
	}
</script>

<span class="track-editor" data-testid="track-editor-wrap">
	<input
		bind:this={inputEl}
		bind:value={draft}
		class="track-editor-input"
		type="text"
		aria-label={ariaLabel}
		aria-invalid={error !== null ? 'true' : undefined}
		aria-describedby={error !== null ? `${testId}-error` : undefined}
		data-testid={testId}
		spellcheck="false"
		disabled={saving}
		onkeydown={onKeydown}
		onblur={onBlur}
		onclick={(e) => e.stopPropagation()}
		ondblclick={(e) => e.stopPropagation()}
		onpointerdown={(e) => e.stopPropagation()}
		ondragstart={(e) => {
			e.preventDefault();
			e.stopPropagation();
		}}
	/>
	{#if error !== null}
		<span
			id="{testId}-error"
			class="track-editor-error"
			role="alert"
			data-testid="track-editor-error"
			title="Save failed: {error}. Edit and press Enter, click away, or press Retry to try again."
			>{error}</span
		>
		<button
			type="button"
			class="track-editor-retry"
			data-testid="track-editor-retry"
			disabled={saving}
			title="Try saving this edit again"
			onclick={() => void commit()}
			onpointerdown={(e) => e.stopPropagation()}
		>
			Retry
		</button>
	{/if}
</span>

<style>
	.track-editor {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px;
		width: 100%;
		height: 100%;
	}

	.track-editor-input {
		box-sizing: border-box;
		flex: 1 1 120px;
		min-width: 0;
		height: 100%;
		min-height: 18px;
		margin: 0;
		padding: 0 4px;
		font: inherit;
		color: var(--rb-text);
		background: var(--rb-panel);
		border: 1px solid var(--rb-accent);
		border-radius: 2px;
		outline: none;
	}

	.track-editor-input:focus-visible {
		outline: 2px solid var(--rb-focus-ring);
		outline-offset: 2px;
	}

	.track-editor-error {
		flex: 1 1 100%;
		font-size: 11px;
		line-height: 1.2;
		color: var(--rb-danger, #f66);
	}

	.track-editor-retry {
		font: inherit;
		font-size: 11px;
		padding: 0 6px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		cursor: pointer;
	}
</style>
