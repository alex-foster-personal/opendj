<script lang="ts">
	// LIBUX-16794: the Source cell. Service icon, then the source playlist's
	// name as a link to its page, then "+N" when the track has more sources
	// (all of them are in the hover text).
	import { sourceCellView, type TrackSourceWire } from '$lib/rb/source-cell';

	let { sources }: { sources: readonly TrackSourceWire[] | null | undefined } = $props();

	const view = $derived(sourceCellView({ sources }));
</script>

{#if view.first !== null}
	<span class="source-cell" title={view.title}>
		<svg
			class="source-icon"
			data-service={view.first.service}
			viewBox="0 0 16 16"
			width="12"
			height="12"
			aria-label={view.first.service}
			role="img"
		>
			{#if view.first.service === 'spotify'}
				<circle cx="8" cy="8" r="7" fill="#1ed760" />
				<path
					d="M3.9 6.2Q8 4.6 12.1 6.6"
					fill="none"
					stroke="#191414"
					stroke-width="1.4"
					stroke-linecap="round"
				/>
				<path
					d="M4.5 8.5Q8 7.3 11.3 8.9"
					fill="none"
					stroke="#191414"
					stroke-width="1.15"
					stroke-linecap="round"
				/>
				<path
					d="M5.1 10.7Q8 9.8 10.5 11"
					fill="none"
					stroke="#191414"
					stroke-width="0.95"
					stroke-linecap="round"
				/>
			{:else if view.first.service === 'soundcloud'}
				<path
					d="M.6 9.4h1V12h-1zm1.6-1h1V12h-1zm1.6-1h1V12h-1zm1.6-1h1V12h-1zM7 12V5.2A4 4 0 0 1 13 7.5a2.25 2.25 0 0 1 0 4.5z"
					fill="#ff5500"
				/>
			{:else if view.first.service === 'local'}
				<path
					d="M1.5 4.5h4.5l1.5 1.5h7v7.5h-13z"
					fill="none"
					stroke="currentColor"
					stroke-width="1.2"
				/>
			{:else}
				<!-- Beatport, Bandcamp, YouTube, iTunes, rekordbox: a brand-coloured disk with the initial. -->
				<circle
					cx="8"
					cy="8"
					r="7"
					fill={view.first.service === 'beatport'
						? '#01ff95'
						: view.first.service === 'bandcamp'
							? '#1da0c3'
							: view.first.service === 'youtube'
								? '#ff0000'
								: view.first.service === 'itunes'
									? '#fa2d48'
									: '#2a2a2a'}
				/>
				<text
					x="8"
					y="11.2"
					text-anchor="middle"
					font-size="8.5"
					font-weight="700"
					fill={view.first.service === 'beatport' ? '#111' : '#fff'}
					>{view.first.service === 'rekordbox' ? 'rb' : view.first.service[0].toUpperCase()}</text
				>
			{/if}
		</svg>
		{#if view.href !== null}
			<a
				class="source-name"
				href={view.href}
				target="_blank"
				rel="noopener noreferrer"
				onclick={(e) => e.stopPropagation()}
				ondblclick={(e) => e.stopPropagation()}>{view.first.name}</a
			>
		{:else}
			<span class="source-name">{view.first.name}</span>
		{/if}
		{#if view.extraCount > 0}
			<span class="source-more">+{view.extraCount}</span>
		{/if}
	</span>
{/if}

<style>
	.source-cell {
		display: flex;
		align-items: center;
		gap: 4px;
		min-width: 0;
		white-space: nowrap;
	}
	.source-icon {
		flex: none;
	}
	.source-name {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		color: inherit;
	}
	a.source-name {
		text-decoration: none;
	}
	a.source-name:hover {
		text-decoration: underline;
	}
	.source-more {
		flex: none;
		opacity: 0.65;
		font-variant-numeric: tabular-nums;
	}
</style>
