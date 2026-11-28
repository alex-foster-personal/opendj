<script lang="ts">
	/**
	 * B2BRELAY-08: "Link relay engaged" at the top of the B2B panel, on both tabs, with why (the
	 * engine's reason: the network blocks Link multicast), the relay ping round trip and since
	 * when. Polls GET /api/v1/link/relay every 2 s only while mounted (panel open). Not engaged:
	 * nothing visible, a hidden marker carries the state; a failed read is a hidden marker with the
	 * error, never a made-up state. Parity: `opendj link_relay`, MCP `link_relay`.
	 */
	import { onMount } from 'svelte';
	import { linkRelayLine, type LinkRelayLine } from '$lib/rb/link/link-relay-view';
	import { getLinkRelay } from './link-relay-api';

	const POLL_MS = 2000;

	let line = $state<LinkRelayLine | null>(null);
	let engaged = $state<boolean | null>(null);
	let reason = $state('');
	let readError = $state<string | null>(null);

	onMount(() => {
		let alive = true;
		let inFlight = false;
		async function refresh(): Promise<void> {
			if (inFlight) return;
			inFlight = true;
			try {
				const answer = await getLinkRelay();
				if (!alive) return;
				line = linkRelayLine(answer, Date.now());
				engaged = answer.engaged;
				reason = answer.reason;
				readError = null;
			} catch (error) {
				if (!alive) return;
				line = null;
				engaged = null;
				readError = error instanceof Error ? error.message : String(error);
			} finally {
				inFlight = false;
			}
		}
		void refresh();
		const timer = setInterval(() => void refresh(), POLL_MS);
		return () => {
			alive = false;
			clearInterval(timer);
		};
	});
</script>

{#if line !== null}
	<section
		class="relay"
		role="status"
		aria-label={line.headline}
		title={line.title}
		data-testid="link-relay-status"
		data-engaged="true"
	>
		<strong class="headline">{line.headline}</strong>
		<span class="why" data-testid="link-relay-why">{line.why}</span>
		<span class="nums">
			<span class="num" title={line.rtt.title} data-testid="link-relay-rtt"
				>RTT {line.rtt.text}</span
			>
			<span class="num" title={line.since.title} data-testid="link-relay-since"
				>for {line.since.text}</span
			>
		</span>
	</section>
{:else if readError !== null}
	<span hidden data-testid="link-relay-error" data-error={readError}></span>
{:else if engaged === false}
	<span hidden data-testid="link-relay-status" data-engaged="false" data-reason={reason}></span>
{/if}

<style>
	/* Same shape as the multicast notice above it: a 2 px left rule, here in the Link color. */
	.relay {
		display: flex;
		flex-wrap: wrap;
		gap: 2px 8px;
		align-items: baseline;
		padding: 3px 5px;
		border-left: 2px solid var(--rb-link);
		color: var(--rb-text);
		line-height: 1.35;
	}
	.headline {
		font-weight: 600;
		color: var(--rb-link);
	}
	.why {
		flex: 1 1 100%;
		color: var(--rb-text-dim);
		font-size: 10px;
	}
	.nums {
		display: flex;
		gap: 8px;
	}
	.num {
		font-variant-numeric: tabular-nums;
		font-size: 10px;
		color: var(--rb-text-dim);
	}
</style>
