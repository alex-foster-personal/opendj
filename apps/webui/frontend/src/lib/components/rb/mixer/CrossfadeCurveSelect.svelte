<script lang="ts">
	import { plannedTitle } from '$lib/rb/planned-explainers';
	import { setCrossfadeCurve, uiPrefs, type CrossfadeCurve } from '$lib/rb/prefs.svelte';
	import { selectorNode } from '$lib/keyboard/selector-register';
	import { crossfadeCurveSelectorId } from './mixer-extra-selector-ids';

	const OPTIONS: { value: CrossfadeCurve; label: string; disabled?: boolean }[] = [
		{ value: 'magic', label: 'magic crossfader' },
		{ value: 'bass_swap', label: 'bass swap (tbd)', disabled: true },
		{ value: 'linear', label: 'linear' },
		{ value: 'sharp_cut', label: 'sharp cut' }
	];

	const selectedLabel = $derived(
		OPTIONS.find((option) => option.value === uiPrefs.crossfade_curve)?.label ?? 'magic crossfader'
	);

	function handleChange(event: Event): void {
		const value = (event.currentTarget as HTMLSelectElement).value as CrossfadeCurve;
		if (value !== 'bass_swap') setCrossfadeCurve(value);
	}
</script>

<select
	class="xf-curve"
	aria-label="crossfade curve"
	use:selectorNode={{ id: crossfadeCurveSelectorId(), kind: 'leaf', enabled: true }}
	title={`${selectedLabel}. ${plannedTitle('crossfade-curve')}`}
	value={uiPrefs.crossfade_curve}
	onchange={handleChange}
>
	{#each OPTIONS as option (option.value)}
		<option
			value={option.value}
			disabled={option.disabled}
			title={option.disabled ? `${option.label}: ${plannedTitle('crossfade-curve')}` : option.label}
		>
			{option.label}
		</option>
	{/each}
</select>

<style>
	.xf-curve {
		font: inherit;
		font-size: 7px;
		/* 72px clipped "magic crossfader" under the native chevron, so the
		   label ran into the arrow at every width (both skins, Tue 6 Oct
		   2026). It sizes to its widest option plus the chevron (no cap: the
		   gothic skin is monospace and wider still); the crossfader
		   beside it is flex: 1 and gives the width up. */
		flex: none;
		padding: 0 2px;
		align-self: center;
		max-height: 28px;
		background: var(--rb-panel-raised, #1a1e25);
		border: 1px solid var(--rb-border, #23282f);
		color: var(--rb-text-dim, #838990);
	}
</style>
