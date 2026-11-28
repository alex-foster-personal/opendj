<script lang="ts">
	// Loop cluster container: reads the deck's interval-grid view state
	// (loop-interval-view, driven by typed commands from the UI and agents)
	// and the performance-hotkeys loop notes, and renders the props-only
	// LoopClusterView, which carries the markup and the Storybook story.
	import type { ComponentProps } from 'svelte';
	import { rustMode } from '$lib/audio-engine/rust-mode.svelte';
	import {
		armLoopHover,
		clearLoopHover,
		noteLoopInteraction
	} from '$lib/rb/performance-hotkeys';
	import {
		loopIntervalChoices,
		loopIntervalView,
		shiftedLoopIntervalBase
	} from '$lib/rb/loop-interval-view.svelte';
	import LoopClusterView from './LoopClusterView.svelte';

	type ViewProps = ComponentProps<typeof LoopClusterView>;
	type ContainerProps = Omit<
		ViewProps,
		| 'intervalGrid'
		| 'allowEstimate'
		| 'gridBase'
		| 'gridChoices'
		| 'prevGridBase'
		| 'nextGridBase'
		| 'onInteraction'
		| 'onHoverStart'
		| 'onHoverEnd'
	>;

	let { deckId, ...rest }: ContainerProps = $props();

	const intervalGrid: boolean = $derived(loopIntervalView[deckId].gridMode);
	const gridBase: number = $derived(loopIntervalView[deckId].gridBase);
	const gridChoices: number[] = $derived(loopIntervalChoices(gridBase));
	const prevGridBase: number = $derived(shiftedLoopIntervalBase(gridBase, -1));
	const nextGridBase: number = $derived(shiftedLoopIntervalBase(gridBase, 1));
</script>

<LoopClusterView
	{deckId}
	{...rest}
	allowEstimate={!rustMode.enabled}
	{intervalGrid}
	{gridBase}
	{gridChoices}
	{prevGridBase}
	{nextGridBase}
	onInteraction={() => noteLoopInteraction(deckId)}
	onHoverStart={() => armLoopHover(deckId)}
	onHoverEnd={() => clearLoopHover(deckId)}
/>
