<script lang="ts">
	/**
	 * B2BMCAST-04: "this network is blocking Link" notice at the top of the B2B panel, on
	 * both tabs. Polls GET /api/v1/b2b/multicast every 5 s only while mounted (panel open).
	 * Shows the backend's message verbatim; nothing when it is null. A failed read shows
	 * nothing visible: an inert hidden marker carries the error, never a made-up state.
	 */
	import { onMount } from 'svelte';
	import {
		B2B_MULTICAST_POLL_MS,
		b2bMulticastNotice,
		type B2bMulticastNotice
	} from '$lib/rb/link/b2b-multicast-view';
	import { getB2bMulticast } from './b2b-multicast-api';

	let notice = $state<B2bMulticastNotice | null>(null);
	let readError = $state<string | null>(null);

	onMount(() => {
		let alive = true;
		let inFlight = false;
		async function refresh(): Promise<void> {
			if (inFlight) return; // the backend probe can take a while; never stack reads
			inFlight = true;
			try {
				const answer = await getB2bMulticast();
				if (!alive) return;
				notice = b2bMulticastNotice(answer);
				readError = null;
			} catch (error) {
				if (!alive) return;
				notice = null;
				readError = error instanceof Error ? error.message : String(error);
			} finally {
				inFlight = false;
			}
		}
		void refresh();
		const timer = setInterval(() => void refresh(), B2B_MULTICAST_POLL_MS);
		return () => {
			alive = false;
			clearInterval(timer);
		};
	});
</script>

{#if notice !== null}
	<section
		class="mcast sev-{notice.severity}"
		role="status"
		aria-label={notice.headline}
		title={notice.title}
		data-testid="b2b-multicast-notice"
		data-code={notice.code}
	>
		<strong class="headline">{notice.headline}</strong>
		<p class="text">{notice.text}</p>
		{#if notice.count !== null}
			<span class="count num" title={notice.count.title} data-testid="b2b-multicast-count"
				>{notice.count.text}</span
			>
		{/if}
		{#if notice.fixes.length > 0}
			<ul class="fixes">
				{#each notice.fixes as fix (fix)}
					<li>{fix}</li>
				{/each}
			</ul>
		{/if}
	</section>
{:else if readError !== null}
	<span hidden data-testid="b2b-multicast-error" data-error={readError}></span>
{/if}

<style>
	/* Same shape as the LINK PATHS warning rows (.t-warning): a 2 px left rule, warn in the Link warn color. */
	.mcast {
		display: flex;
		flex-direction: column;
		gap: 2px;
		padding: 3px 5px;
		border-left: 2px solid var(--rb-border);
		color: var(--rb-text);
		line-height: 1.35;
	}
	.mcast.sev-warn {
		border-left-color: var(--rb-link-warn);
	}
	.headline {
		font-weight: 600;
	}
	.mcast.sev-warn .headline {
		color: var(--rb-link-warn);
	}
	.text {
		margin: 0;
	}
	.count {
		color: var(--rb-text-dim);
		font-variant-numeric: tabular-nums;
	}
	.fixes {
		margin: 0;
		padding-left: 14px;
	}
</style>
