<script lang="ts">
	// Keyboard pad mode (DECKUX-15649c): with no hot cue chosen the cue bank's
	// eight pads list the hot cues A-H to pick from (empty slots disabled);
	// once one is picked (`pad_keyboard_cue`), A-H play it at -3 to +4
	// semitones, mimicking rekordbox's KEYBOARD pads. A press sends key_shift
	// to the pad's offset, then hot_cue_trigger for the chosen slot. The
	// chosen cue lives in pad-mode-state, so the UI mirror reports it too.
	import {
		KEYBOARD_CUE_SLOTS,
		KEYBOARD_PADS,
		keyboardCueCommand,
		keyboardPadBlockedReason,
		keyboardPadLabel,
		playKeyboardPad,
		type KeyboardPadCommand
	} from '$lib/rb/keyboard-pads';
	import { keyboardCueFor } from '$lib/rb/pad-mode-state.svelte';
	import type { DeckState } from '$lib/rb/deck-state-types';
	import type { PerformanceCommand } from '$lib/rb/performance-ipc-types';
	import { selectorNode } from '$lib/keyboard/selector-register';
	import { deckPadSelId, padNumberForSlot } from './deck-pad-selector-ids';

	let {
		deck,
		pending,
		onPress
	}: {
		deck: DeckState;
		pending: boolean;
		onPress: (command: PerformanceCommand) => Promise<{ ok: boolean }>;
	} = $props();

	const chosen = $derived(keyboardCueFor(deck.deck_id));
	let picking = $state(false);
	const showPicker = $derived(picking || chosen === null);
	const blockedReason: string | null = $derived(
		pending
			? 'deck command pending'
			: deck.stable_id === null
				? 'no track loaded'
				: keyboardPadBlockedReason(deck.hot_cues, chosen)
	);
	const pads = $derived(
		showPicker
			? KEYBOARD_CUE_SLOTS.map((slot) => ({ slot, label: slot, semitones: 0 }))
			: KEYBOARD_PADS.map((pad) => ({ ...pad, label: keyboardPadLabel(pad.semitones) }))
	);

	function filled(slot: string): boolean {
		return deck.hot_cues.some((cue) => cue.slot === slot);
	}

	function disabledFor(slot: string): boolean {
		if (pending || deck.stable_id === null) return true;
		return showPicker ? !filled(slot) : blockedReason !== null;
	}

	async function press(pad: (typeof pads)[number]): Promise<void> {
		if (showPicker) {
			const pick = KEYBOARD_CUE_SLOTS.find((slot) => slot === pad.slot);
			if (pick === undefined) return;
			if ((await onPress(keyboardCueCommand(deck.deck_id, pick))).ok) picking = false;
			return;
		}
		if (chosen === null) return;
		await playKeyboardPad(
			(command: KeyboardPadCommand) => onPress(command),
			deck.deck_id,
			chosen,
			pad.semitones
		);
	}
</script>

<div class="keyboard-pads" role="group" aria-label={`keyboard pads deck ${deck.deck_id}`}>
	{#each [pads.slice(0, 4), pads.slice(4, 8)] as column, columnIndex (columnIndex)}
		<div class="pad-col">
			{#each column as pad (pad.slot)}
				<button
					type="button"
					class="pad"
					class:picker={showPicker}
					disabled={disabledFor(pad.slot)}
					use:selectorNode={{
						id: deckPadSelId(deck.deck_id, padNumberForSlot(pad.slot)),
						kind: 'leaf',
						enabled: !disabledFor(pad.slot)
					}}
					aria-label={showPicker
						? `keyboard pick hot cue ${pad.slot} deck ${deck.deck_id}`
						: `keyboard play hot cue ${chosen} at ${pad.label} deck ${deck.deck_id}`}
					data-testid={`keyboard-pad-${deck.deck_id}-${pad.slot}`}
					data-semitones={showPicker ? null : pad.semitones}
					data-performance-control="keyboard-pad"
					title={showPicker
						? filled(pad.slot)
							? `play hot cue ${pad.slot} on the keyboard pads`
							: `hot cue ${pad.slot} is empty`
						: (blockedReason ?? `play hot cue ${chosen} at ${pad.label} semitones`)}
					onclick={() => void press(pad)}
				>
					<span class="letter">{showPicker ? 'CUE' : pad.slot}</span>
					<span class="beats">{pad.label}</span>
				</button>
			{/each}
		</div>
	{/each}
	{#if chosen !== null}
		<button
			type="button"
			class="change"
			data-testid={`keyboard-cue-change-${deck.deck_id}`}
			aria-pressed={picking}
			title={picking ? 'keep the chosen hot cue' : 'pick another hot cue'}
			onclick={() => (picking = !picking)}>{chosen}</button
		>
	{/if}
</div>

<style>
	.keyboard-pads {
		display: flex;
		gap: 4px;
		width: 100%;
	}
	.pad-col {
		display: flex;
		flex-direction: column;
		gap: 3px;
		flex: 1 1 0;
	}
	.pad {
		display: flex;
		align-items: center;
		gap: 6px;
		height: 18px;
		box-sizing: border-box;
		padding: 0 6px;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		color: var(--rb-text);
		font-size: var(--rb-fs-label, 10px);
		cursor: pointer;
	}
	.pad:hover:not(:disabled) {
		background: rgba(255, 255, 255, 0.06);
	}
	.change {
		flex: 0 0 auto;
		padding: 0 4px;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		color: var(--rb-text);
		font-size: var(--rb-fs-label, 10px);
		cursor: pointer;
	}
	.pad.picker .letter {
		font-size: 8px;
	}
	.pad:disabled {
		opacity: 0.55;
		cursor: default;
	}
	.letter {
		color: var(--rb-text-dim);
	}
	.beats {
		font-variant-numeric: tabular-nums;
	}
</style>
