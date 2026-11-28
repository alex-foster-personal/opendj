<script lang="ts">
	/**
	 * LIBUX-06: a skill-tree-style radial explorer of the real library.
	 * Rings are a plain SVG sunburst (family, then genre, then one wedge per
	 * track) with mechanical proportions only -- no hand-tuned spacing or
	 * animation. All state routes through GET /api/v1/library/wheel for
	 * agent parity (same endpoint the CLI at `python -m apps.library_wheel`
	 * calls).
	 */
	import { onMount } from 'svelte';
	import { fetchLibraryWheel } from './wheel-api';
	import { buildWheelLayout, wedgePath, type WheelWedge } from './wheel-layout';
	import { type AxisKey, type LibraryWheelResponse } from './types';
	import { wheelEmptyState } from '$lib/shell/admin-empty-states';
	import ReportPageHeader from '$lib/components/ReportPageHeader.svelte';

	const VIEWBOX_SIZE = 420;
	const CENTER = VIEWBOX_SIZE / 2;
	const RADIUS_SCALE = CENTER - 20;

	let data = $state<LibraryWheelResponse | null>(null);
	let error = $state<string | null>(null);
	let loading = $state(true);
	let axis = $state<AxisKey>('play_count');
	let requestRevision = 0;

	async function load(): Promise<void> {
		const revision = ++requestRevision;
		loading = true;
		try {
			const response = await fetchLibraryWheel(axis);
			if (revision === requestRevision) {
				data = response;
				error = null;
			}
		} catch (caught) {
			if (revision === requestRevision) {
				error = caught instanceof Error ? caught.message : String(caught);
			}
		} finally {
			if (revision === requestRevision) loading = false;
		}
	}

	function applyAxis(event: Event): void {
		axis = (event.currentTarget as HTMLSelectElement).value as AxisKey;
		void load();
	}

	function wedgeTooltip(wedge: WheelWedge): string {
		if (!wedge.track) return wedge.title;
		const { title, artist, genre, axis_title: axisTitle } = wedge.track;
		const parts = [title ?? wedge.track.stable_id, artist ? `by ${artist}` : null, genre];
		const label = parts.filter((part): part is string => Boolean(part)).join(', ');
		return axisTitle ? `${label} (${axisTitle})` : label;
	}

	const layout = $derived(data ? buildWheelLayout(data) : null);
	const emptyState = $derived(
		data
			? wheelEmptyState({ total_tracks: data.total_tracks, family_count: data.families.length })
			: null
	);

	onMount(() => void load());
</script>

<svelte:head>
	<title>Library wheel</title>
</svelte:head>

<section class="wheel-page">
	<ReportPageHeader
		title="Library wheel"
		subtitle="Your library as a wheel: genre families, then genres, then tracks."
		controlMinWidth="170px"
	>
		{#snippet controls()}
			<label>
				<span>Axis</span>
				<select value={axis} onchange={applyAxis} aria-label="Wheel axis">
					{#each data?.axes ?? [] as axisOption (axisOption.key)}
						<option
							value={axisOption.key}
							disabled={!axisOption.enabled}
							title={axisOption.reason ?? undefined}
						>
							{axisOption.label}{axisOption.enabled ? '' : ' (disabled)'}
						</option>
					{/each}
				</select>
			</label>
		{/snippet}
	</ReportPageHeader>

	{#if error}
		<div class="error" role="alert" title="not implemented - see PARITY-TODO (library unavailable)">
			Library wheel unavailable: {error}
		</div>
	{/if}

	{#if data && layout}
		{@const currentData = data}
		{#if !currentData.selected_axis_enabled}
			<p class="axis-note" title={currentData.selected_axis_reason ?? undefined}>
				{currentData.axes.find((a) => a.key === currentData.axis)?.label ?? currentData.axis} is disabled:
				{currentData.selected_axis_reason}
			</p>
		{/if}
		<div class="admin-tiles" aria-label="Library summary">
			<div title="Tracks in the library from state.db">
				<strong>{data.total_tracks}</strong><span>tracks</span>
			</div>
			<div title="Genre families with at least one classified track">
				<strong>{data.families.length}</strong><span>families</span>
			</div>
			<div title="Tracks whose genre matches no known family, or with no rekordbox mapping at all">
				<strong>{data.unclassified_track_count}</strong><span>unclassified</span>
			</div>
		</div>

		{#if emptyState}
			<div class="admin-empty" role="status" data-empty={emptyState.kind}>
				<strong>{emptyState.title}</strong>
				<p>{emptyState.line}</p>
				<p><a href="/">{emptyState.action}</a></p>
			</div>
		{:else}
			<svg
				class="wheel"
				viewBox={`0 0 ${VIEWBOX_SIZE} ${VIEWBOX_SIZE}`}
				role="img"
				aria-label="Radial library explorer"
			>
				<g transform={`translate(${CENTER} ${CENTER}) scale(${RADIUS_SCALE})`}>
					{#each layout.families as wedge (wedge.title)}
						<path
							d={wedgePath(wedge)}
							fill={wedge.color}
							fill-opacity="0.85"
							stroke="var(--surface)"
							stroke-width="0.004"
							vector-effect="non-scaling-stroke"><title>{wedgeTooltip(wedge)}</title></path
						>
					{/each}
					{#each layout.genres as wedge, i (i)}
						<path
							d={wedgePath(wedge)}
							fill={wedge.color}
							fill-opacity="0.6"
							stroke="var(--surface)"
							stroke-width="0.004"
							vector-effect="non-scaling-stroke"><title>{wedgeTooltip(wedge)}</title></path
						>
					{/each}
					{#each layout.tracks as wedge (wedge.stableId)}
						<path
							d={wedgePath(wedge)}
							fill={wedge.color}
							fill-opacity="0.4"
							stroke="var(--surface)"
							stroke-width="0.004"
							vector-effect="non-scaling-stroke"><title>{wedgeTooltip(wedge)}</title></path
						>
					{/each}
				</g>
			</svg>
		{/if}
	{:else if loading && !error}
		<p class="admin-lede">Loading library...</p>
	{/if}
</section>

<style>
	.wheel-page {
		max-width: 1180px;
	}
	.error {
		padding: 8px 12px;
		margin-bottom: 12px;
		border: 1px solid var(--danger);
		color: var(--rb-text);
	}
	.axis-note {
		margin: 0 0 12px;
		color: var(--rb-text-dim);
	}
	.wheel {
		display: block;
		width: 100%;
		max-width: 620px;
		margin: 0 auto;
	}
</style>
