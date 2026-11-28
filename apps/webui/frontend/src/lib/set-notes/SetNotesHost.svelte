<script lang="ts">
	/**
	 * SETNOTE-6340/6340b: owns the right-Cmd tap for as long as it is mounted (the
	 * root layout mounts it once, after boot) and draws the pad while open.
	 * The pad, and the ProseMirror editor inside it, is imported the first time
	 * the pad opens, so a session that never opens it never downloads it.
	 * SETNOTE-16252: it also reports the pad to the engine and applies an agent's
	 * pad request (a `set_notes` change carrying PAD_EVENT_ID), open or closed.
	 */
	import { onMount, type Component } from 'svelte';
	import { subscribeKind } from '$lib/api/events-bus';
	import { installSetNotesHotkey } from './hotkey/install-hotkey';
	import {
		applySetNotesPadCommand,
		applySetNotesPadRequest,
		PAD_EVENT_ID,
		padUi,
		reportSetNotesPad,
		setNote,
		toggleSetNotes
	} from './store.svelte';
	import { defineSetNotesToggle } from './toggle-element';

	let { onError }: { onError: (error: unknown) => void } = $props();
	let Pad = $state<Component | null>(null);
	let importing = false;
	let lastPersistenceError = '';

	$effect(() => {
		const persistenceError = setNote.persistenceError;
		if (persistenceError === null) {
			lastPersistenceError = '';
			return;
		}
		const key = `${persistenceError.operation}:${persistenceError.message}`;
		if (key === lastPersistenceError) return;
		lastPersistenceError = key;
		onError(
			new Error(`Set notes ${persistenceError.operation} failed: ${persistenceError.message}`)
		);
	});

	onMount(() => {
		defineSetNotesToggle();
		void reportSetNotesPad();
		const stopPadRequests = subscribeKind('set_notes', (ids) => {
			if (ids.includes(PAD_EVENT_ID)) applySetNotesPadRequest().catch(onError);
		});
		const stopHotkey = installSetNotesHotkey(toggleSetNotes);
		return () => {
			stopPadRequests();
			stopHotkey();
		};
	});

	$effect(() => {
		if (!padUi.open || Pad !== null || importing) return;
		importing = true;
		import('./SetNotesPad.svelte')
			.then((m) => (Pad = m.default))
			.catch((error: unknown) => {
				importing = false;
				// Closed so the next tap retries instead of toggling an invisible pad.
				void applySetNotesPadCommand({ type: 'set-notes-pad-open', open: false }).catch(onError);
				onError(error);
			});
	});
</script>

{#if padUi.open && Pad}
	<Pad />
{/if}
