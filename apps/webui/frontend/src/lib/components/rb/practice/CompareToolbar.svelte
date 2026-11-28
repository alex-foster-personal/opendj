<script lang="ts">
	import type { CompareCommand, CompareMode } from './practice-compare';

	interface Props {
		uiMode: CompareMode;
		opacityPct: number;
		pxPerMmText: string;
		dispatch: (cmd: CompareCommand) => unknown;
		onPickFile: (e: Event) => void;
	}

	let { uiMode, opacityPct, pxPerMmText, dispatch, onPickFile }: Props = $props();
</script>

<div class="toolbar">
	<div class="modes" title="How to view replica and reference">
		<button
			type="button"
			class:active={uiMode === 'split'}
			title="Side-by-side view"
			onclick={() => dispatch({ type: 'set_mode', mode: 'split' })}>Side by side</button
		>
		<button
			type="button"
			class:active={uiMode === 'overlay'}
			title="Overlay reference on replica with adjustable opacity"
			onclick={() => dispatch({ type: 'set_mode', mode: 'overlay' })}>Overlay</button
		>
		<button
			type="button"
			class:active={uiMode === 'blind'}
			title="Blind A/B crops of the same region"
			onclick={() => dispatch({ type: 'set_mode', mode: 'blind' })}>Blind</button
		>
	</div>
	<label class="file-row">
		<span title="Load a local image; refs are not committed">Reference file</span>
		<input
			type="file"
			accept="image/*"
			title="Pick a local reference image"
			onchange={onPickFile}
		/>
	</label>
	{#if uiMode === 'overlay'}
		<label class="opacity" title="Reference layer opacity in overlay mode">
			Opacity
			<input
				type="range"
				min="0"
				max="100"
				value={opacityPct}
				title="Drag to set reference layer opacity (0 to 100 percent)"
				oninput={(e) => dispatch({ type: 'set_opacity', pct: Number(e.currentTarget.value) })}
			/>
			<span title="Reference opacity as a percentage">{opacityPct}%</span>
		</label>
	{/if}
	<span
		class="readout"
		title="Calculated pixels per millimetre from reference width and panel width"
		data-testid="compare-px-per-mm"
	>
		px per mm: {pxPerMmText}
	</span>
</div>

<style>
	.toolbar {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 12px;
		margin-bottom: 12px;
		font-size: 12px;
	}
	.modes button {
		margin-right: 4px;
		padding: 4px 8px;
		cursor: pointer;
	}
	.modes button.active {
		background: #2b4a7a;
		color: #e8ebf0;
	}
	.file-row {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	.opacity {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	.readout {
		font-variant-numeric: tabular-nums;
	}
</style>
