<script lang="ts">
	// Beat Loop / Roll is a momentary bank: the parent wires this presentational
	// bank to the shared runtime, which owns the per-deck stack for screen and MIDI.
	import { onDestroy } from 'svelte';
	import {
		BEAT_LOOP_ROLL_PADS,
		beatLoopRollPadLabel,
		type RollPadHoldKey
	} from '$lib/rb/beat-loop-roll-pads';
	import type { DeckState } from '$lib/rb/deck-state-types';
	import { selectorNode } from '$lib/keyboard/selector-register';
	import { deckPadSelId, padNumberForSlot } from './deck-pad-selector-ids';

	let {
		deck,
		rollBeats,
		rollStackFull,
		onPress,
		onRelease,
		onReleaseSource
	}: {
		deck: DeckState;
		/** Active roll length from the performance snapshot, null when no roll is held. */
		rollBeats: number | null;
		/** True when the deck roll stack is at ROLL_STACK_MAX. */
		rollStackFull: boolean;
		/** Starts a hold; returns whether the runtime accepted it. */
		onPress: (key: RollPadHoldKey, beats: number, pressT0Ms: number | undefined) => boolean;
		onRelease: (key: RollPadHoldKey, pressT0Ms: number | undefined) => void;
		/** Releases every hold this bank owns (load change, blur, destroy). */
		onReleaseSource: (sourceKey: string) => void;
	} = $props();
	let heldIdentities = $state(new Set<string>());
	let observedGeneration = $state<number | null>(null);
	const heldPads: Set<number> = $derived(
		new Set(
			[...heldIdentities]
				.map((identity) => Number(identity.split(':').at(-1)))
				.filter((pad) => Number.isInteger(pad))
		)
	);
	const sourceKey = (): string => `screen:beat-loop:${deck.deck_id}`;
	const baseBlockedReason: string | null = $derived(
		deck.stable_id === null
			? 'no track loaded'
			: deck.processor_error !== null
				? `audio engine unavailable - ${deck.processor_error}`
				: !deck.playing
					? 'deck is paused - roll unavailable'
					: (deck.anlz?.beatgrid.beats ?? []).length < 2
						? 'track has no usable beatgrid - roll unavailable'
						: null
	);
	const blockedReason: string | null = $derived(
		rollStackFull ? 'roll stack is full - release a held pad first' : baseBlockedReason
	);

	function holdIdentity(pad: number, identity: string): string {
		return `${identity}:${pad}`;
	}

	function markHeld(pad: number, identity: string): void {
		heldIdentities = new Set(heldIdentities).add(holdIdentity(pad, identity));
	}

	function markReleased(pad: number, identity: string): void {
		const next = new Set(heldIdentities);
		next.delete(holdIdentity(pad, identity));
		heldIdentities = next;
	}

	function pressPointer(event: PointerEvent, pad: number, beats: number): void {
		if (blockedReason !== null) return;
		event.preventDefault();
		const accepted = onPress(
			{ source: sourceKey(), pad, identity: `pointer:${event.pointerId}` },
			beats,
			event.timeStamp
		);
		if (accepted) markHeld(pad, `pointer:${event.pointerId}`);
	}

	function releasePointer(event: PointerEvent, pad: number): void {
		onRelease(
			{ source: sourceKey(), pad, identity: `pointer:${event.pointerId}` },
			event.timeStamp
		);
		markReleased(pad, `pointer:${event.pointerId}`);
	}

	function pressKey(event: KeyboardEvent, pad: number, beats: number): void {
		if (event.repeat || (event.key !== 'Enter' && event.key !== ' ')) return;
		if (blockedReason !== null) return;
		event.preventDefault();
		const accepted = onPress(
			{ source: sourceKey(), pad, identity: `key:${event.key}` },
			beats,
			event.timeStamp
		);
		if (accepted) markHeld(pad, `key:${event.key}`);
	}

	function releaseKey(event: KeyboardEvent, pad: number): void {
		if (event.key !== 'Enter' && event.key !== ' ') return;
		event.preventDefault();
		onRelease({ source: sourceKey(), pad, identity: `key:${event.key}` }, event.timeStamp);
		markReleased(pad, `key:${event.key}`);
	}

	function releaseKeyHolds(pad: number): void {
		for (const key of ['Enter', ' ']) {
			onRelease({ source: sourceKey(), pad, identity: `key:${key}` }, undefined);
			markReleased(pad, `key:${key}`);
		}
	}

	function releaseScreenHolds(): void {
		onReleaseSource(sourceKey());
		heldIdentities = new Set();
	}

	$effect(() => {
		const generation = deck.load_generation;
		if (observedGeneration === null) {
			observedGeneration = generation;
			return;
		}
		if (generation === observedGeneration) return;
		releaseScreenHolds();
		observedGeneration = generation;
	});

	onDestroy(releaseScreenHolds);
</script>

<svelte:window onblur={releaseScreenHolds} />

<div class="beat-loop-pads" role="group" aria-label={`beat loop roll pads deck ${deck.deck_id}`}>
	{#each [BEAT_LOOP_ROLL_PADS.slice(0, 4), BEAT_LOOP_ROLL_PADS.slice(4, 8)] as column, columnIndex (columnIndex)}
		<div class="pad-col">
			{#each column as pad (pad.slot)}
				{@const lit = rollBeats === pad.beats}
				{@const disabled = blockedReason !== null && !heldPads.has(pad.pad)}
				<button
					type="button"
					class="pad"
					class:lit
					{disabled}
					use:selectorNode={{
						id: deckPadSelId(deck.deck_id, padNumberForSlot(pad.slot)),
						kind: 'leaf',
						enabled: !disabled
					}}
					aria-label={`beat roll ${beatLoopRollPadLabel(pad.beats)} deck ${deck.deck_id}`}
					aria-pressed={lit}
					data-testid={`beat-loop-pad-${deck.deck_id}-${pad.slot}`}
					data-beats={pad.beats}
					data-performance-control="beat-loop-roll-pad"
					title={blockedReason ?? `hold for a ${beatLoopRollPadLabel(pad.beats)} beat roll`}
					onpointerdown={(event) => pressPointer(event, pad.pad, pad.beats)}
					onpointerup={(event) => releasePointer(event, pad.pad)}
					onpointercancel={(event) => releasePointer(event, pad.pad)}
					onpointerleave={(event) => releasePointer(event, pad.pad)}
					onlostpointercapture={(event) => releasePointer(event, pad.pad)}
					onkeydown={(event) => pressKey(event, pad.pad, pad.beats)}
					onkeyup={(event) => releaseKey(event, pad.pad)}
					onblur={() => releaseKeyHolds(pad.pad)}
				>
					<span class="letter">{pad.slot}</span>
					<span class="beats">{beatLoopRollPadLabel(pad.beats)}</span>
				</button>
			{/each}
		</div>
	{/each}
</div>

<style>
	.beat-loop-pads {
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
		touch-action: none;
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
