<script lang="ts">
	// Issue #10405: a small read-only Camelot wheel for one track (Mixed In Key and rekordbox
	// key-display wheels, orientation mimicked from the library key wheel). The track's key is
	// current, its compatible keys are lit and the rest dim; picking a segment hands its key to
	// `onpick`. A track with no key shows an inert wheel titled "No key".
	import { inspectorKeyWheelModel } from '$lib/rb/library-key-filter';

	let {
		trackKey = null,
		size = 120,
		onpick
	}: {
		trackKey?: string | null;
		size?: number;
		onpick?: (key: string) => void;
	} = $props();

	const model = $derived(inspectorKeyWheelModel(trackKey, size, onpick));

	function onSegmentKeydown(event: KeyboardEvent, activate: () => void): void {
		if (event.key !== 'Enter' && event.key !== ' ') return;
		event.preventDefault();
		activate();
	}
</script>

<svg
	class="inspector-key-wheel"
	width={size}
	height={size}
	viewBox="0 0 {size} {size}"
	role="group"
	aria-label={model.title}
	data-testid="inspector-key-wheel"
>
	<title>{model.title}</title>
	{#each model.segments as segment (segment.code)}
		{#if segment.activate}
			{@const activate = segment.activate}
			<g
				class="segment interactive"
				class:current={segment.state === 'current'}
				data-camelot-key={segment.code}
				data-state={segment.state}
				role="button"
				tabindex="0"
				aria-label={segment.code}
				opacity={segment.opacity}
				onclick={activate}
				onkeydown={(e) => onSegmentKeydown(e, activate)}
			>
				<path
					d={segment.path}
					style:fill={segment.fill}
					stroke={segment.state === 'current' ? '#fff' : 'var(--rb-border-subtle, #333)'}
					stroke-width={segment.state === 'current' ? 1.5 : 0.75}
				/>
			</g>
		{:else}
			<g
				class="segment"
				data-camelot-key={segment.code}
				data-state={segment.state}
				opacity={segment.opacity}
			>
				<path
					d={segment.path}
					style:fill={segment.fill}
					stroke="var(--rb-border-subtle, #333)"
					stroke-width="0.75"
				/>
			</g>
		{/if}
	{/each}
</svg>

<style>
	.inspector-key-wheel {
		display: block;
	}

	.segment.interactive {
		cursor: pointer;
	}

	.segment.interactive:hover path,
	.segment.interactive:focus-visible path {
		stroke: var(--rb-focus-ring);
		stroke-width: 2;
	}

	.segment:focus-visible {
		outline: 2px solid var(--rb-focus-ring);
		outline-offset: 0;
	}
</style>
