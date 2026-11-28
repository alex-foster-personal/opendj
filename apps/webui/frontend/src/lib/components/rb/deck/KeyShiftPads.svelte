<script lang="ts">
	// Key Shift pad mode (DECKUX-15649b): the cue bank's eight pads become key
	// shifts while the deck's pad mode is Key Shift. A-C shift down 3, 2, 1
	// semitones, D resets to the original key, E-H shift up 1 to 4, mimicking
	// rekordbox's KEY SHIFT pads. Each press sends the typed absolute
	// `key_shift` command; the lit pad comes from deck.key_shift_semitones,
	// so a shift made from the deck header or an agent lights the right pad.
	// Inert with a reason when no track is loaded.
	import {
		KEY_SHIFT_PADS,
		keyShiftPadCommand,
		keyShiftPadLabel,
		keyShiftPadLit
	} from '$lib/rb/key-shift-pads';
	import type { DeckState } from '$lib/rb/deck-state-types';
	import { selectorNode } from '$lib/keyboard/selector-register';
	import { deckPadSelId, padNumberForSlot } from './deck-pad-selector-ids';

	let {
		deck,
		pending,
		onPress
	}: {
		deck: DeckState;
		pending: boolean;
		onPress: (command: ReturnType<typeof keyShiftPadCommand>) => Promise<unknown>;
	} = $props();

	const blockedReason: string | null = $derived(
		pending ? 'deck command pending' : deck.stable_id === null ? 'no track loaded' : null
	);
</script>

<div class="key-shift-pads" role="group" aria-label={`key shift pads deck ${deck.deck_id}`}>
	{#each [KEY_SHIFT_PADS.slice(0, 4), KEY_SHIFT_PADS.slice(4, 8)] as column, columnIndex (columnIndex)}
		<div class="pad-col">
			{#each column as pad (pad.slot)}
				{@const lit = keyShiftPadLit(deck.key_shift_semitones, pad.semitones)}
				<button
					type="button"
					class="pad"
					class:lit
					disabled={blockedReason !== null}
					use:selectorNode={{
						id: deckPadSelId(deck.deck_id, padNumberForSlot(pad.slot)),
						kind: 'leaf',
						enabled: blockedReason === null
					}}
					aria-label={`key shift ${keyShiftPadLabel(pad.semitones)} deck ${deck.deck_id}`}
					aria-pressed={lit}
					data-testid={`key-shift-pad-${deck.deck_id}-${pad.slot}`}
					data-semitones={pad.semitones}
					data-performance-control="key-shift-pad"
					title={blockedReason ??
						(pad.semitones === 0
							? 'reset to the original key'
							: `shift the key ${keyShiftPadLabel(pad.semitones)} semitone${Math.abs(pad.semitones) === 1 ? '' : 's'}`)}
					onclick={() => void onPress(keyShiftPadCommand(deck.deck_id, pad.semitones))}
				>
					<span class="letter">{pad.slot}</span>
					<span class="beats">{keyShiftPadLabel(pad.semitones)}</span>
				</button>
			{/each}
		</div>
	{/each}
</div>

<style>
	.key-shift-pads {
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
	.pad.lit {
		background: var(--rb-accent-dim, rgba(255, 170, 0, 0.25));
		border-color: var(--rb-accent, #fa0);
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
