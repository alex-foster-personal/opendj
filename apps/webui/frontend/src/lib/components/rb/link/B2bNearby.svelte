<script lang="ts">
	/**
	 * B2BNEAR-02..04: Open DJs on this network, in the B2B partner tab. Each row offers "Ask to
	 * B2B" (the other DJ sees Accept / Decline), or "Reconnect" for the partner this laptop
	 * remembers (no code, no prompt on their side). Never this laptop, never a Link-only app.
	 * Opening this list is what lists THIS laptop for the others (GET /api/v1/b2b/nearby).
	 * Agents: `opendj b2b_nearby list|ask|cancel|reconnect|accepting`, MCP `b2b_nearby_*`.
	 */
	import { onDestroy, onMount } from 'svelte';
	import { ApiError } from '$lib/api/rb-http';
	import {
		askToB2b,
		cancelAsk,
		getNearby,
		reconnectPartner,
		setAccepting,
		type B2bNearby
	} from './b2b-nearby-api';
	import { nearbyRow, outgoingText } from './link-tabs';
	import { pathLabel } from './b2b-pairing-view';
	import type { LinkPanelCommand } from './link-commands';

	let { send, onPaired }: { send: (command: LinkPanelCommand) => unknown; onPaired?: () => void } =
		$props();

	const POLL_MS = 3000;

	let nearby = $state<B2bNearby | null>(null);
	let busy = $state<string | null>(null);
	let errorText = $state<string | null>(null);
	let joinedFor: string | null = null;
	const rows = $derived((nearby?.nearby ?? []).map(nearbyRow));
	const outgoing = $derived(nearby?.outgoing ?? null);

	function describe(err: unknown): string {
		if (err instanceof ApiError)
			return err.code === 'mdns_unavailable'
				? 'Nearby needs Bonjour, which this computer does not have. Use a code below.'
				: err.message;
		return err instanceof Error ? err.message : String(err);
	}

	async function joinB2b(): Promise<void> {
		// Starting or joining a B2B turns Link on (the maintainer, Sun 11 Oct 2026).
		await send({ type: 'link_session', enabled: true });
		onPaired?.();
	}

	async function refresh(): Promise<void> {
		try {
			nearby = await getNearby();
			errorText = null;
			const o = nearby.outgoing;
			if (o !== null && o.state === 'accepted' && joinedFor !== o.id) {
				joinedFor = o.id;
				await joinB2b();
			}
		} catch (err) {
			errorText = describe(err);
		}
	}

	async function act(id: string, action: () => Promise<unknown>): Promise<void> {
		busy = id;
		errorText = null;
		try {
			await action();
		} catch (err) {
			errorText = describe(err);
		} finally {
			busy = null;
			await refresh();
		}
	}

	const ask = (id: string) => act(id, async () => (nearby = await askToB2b(id)));
	const reconnect = (id: string) =>
		act(id, async () => {
			await reconnectPartner(id);
			await joinB2b();
		});
	const cancel = () => act('cancel', async () => (nearby = await cancelAsk()));
	const toggleAccepting = (on: boolean) =>
		act('accepting', async () => (nearby = await setAccepting(on)));

	let timer: ReturnType<typeof setInterval> | undefined;
	onMount(() => {
		void refresh();
		timer = setInterval(() => void refresh(), POLL_MS);
	});
	onDestroy(() => clearInterval(timer));
</script>

<section class="nearby" aria-label="Open DJs nearby" data-testid="b2b-nearby">
	<div class="head">
		<span
			class="cap"
			title="Open DJ laptops on this network (Wi-Fi, wired or a Thunderbolt cable). Link-only apps such as rekordbox are on the Link tab."
			>NEARBY</span
		>
		{#if nearby?.scanning}<span class="dim" title="Looking for Open DJs on this network"
				>searching...</span
			>{/if}
	</div>

	{#if outgoing !== null && outgoing.state !== 'cancelled'}
		<div
			class="outgoing state-{outgoing.state}"
			data-testid="b2b-nearby-outgoing"
			data-state={outgoing.state}
		>
			<span>{outgoingText(outgoing)}</span>
			{#if outgoing.state === 'pending'}
				<button
					type="button"
					class="rb-lit-button"
					disabled={busy !== null}
					data-testid="b2b-nearby-cancel"
					title="Stop asking"
					onclick={() => void cancel()}>Cancel</button
				>
			{/if}
		</div>
	{/if}

	{#if rows.length > 0}
		<ul class="rows">
			{#each rows as row (row.id)}
				{@const peer = nearby?.nearby.find((p) => p.id === row.id)}
				<li
					class="row"
					data-testid="b2b-nearby-row"
					data-remembered={peer?.remembered ? '' : undefined}
				>
					<span class="name" title={row.title}>{row.text}</span>
					<span
						class="path"
						title={peer?.via
							? `Network path to that laptop, through this laptop's ${peer.via} (cable bridge, wired or Wi-Fi)`
							: 'Network path to that laptop (cable bridge, wired or Wi-Fi)'}
						>{pathLabel(peer?.path ?? null)}</span
					>
					{#if row.action === 'reconnect'}
						<button
							type="button"
							class="rb-lit-button go"
							disabled={busy !== null}
							data-testid="b2b-nearby-reconnect"
							title={row.title}
							onclick={() => void reconnect(row.id)}
							>{busy === row.id ? '...' : row.actionLabel}</button
						>
					{:else if row.action === 'ask'}
						<button
							type="button"
							class="rb-lit-button"
							disabled={busy !== null || outgoing?.state === 'pending'}
							data-testid="b2b-nearby-ask"
							title={row.title}
							onclick={() => void ask(row.id)}>{busy === row.id ? '...' : row.actionLabel}</button
						>
					{:else}
						<span class="dim" title={row.title}>not accepting</span>
					{/if}
				</li>
			{/each}
		</ul>
	{:else if nearby !== null && !nearby.scanning && nearby.scan_error === null}
		<p class="dim" data-testid="b2b-nearby-empty">
			No other Open DJ found on this network yet. The other laptop needs this tab open too.
		</p>
	{/if}

	{#if nearby?.scan_error}
		<p
			class="err"
			data-testid="b2b-nearby-scan-error"
			title="The last search for Open DJs on this network did not finish"
		>
			Search failed: {nearby.scan_error}
		</p>
	{:else if nearby?.scan_note}
		<p
			class="dim"
			data-testid="b2b-nearby-scan-note"
			title="The last search finished, but may have missed someone"
		>
			{nearby.scan_note}
		</p>
	{/if}

	{#if nearby !== null}
		<label
			class="accepting"
			title="When on, Open DJs on this network can ask to B2B with you; you still Accept or Decline each one."
		>
			<input
				type="checkbox"
				checked={nearby.me.accepting}
				disabled={busy !== null}
				data-testid="b2b-nearby-accepting"
				onchange={(e) => void toggleAccepting(e.currentTarget.checked)}
			/>
			Let nearby Open DJs ask (listed as <strong>{nearby.me.label}</strong>)
		</label>
	{/if}
	{#if errorText}<p class="err" role="alert" data-testid="b2b-nearby-error">{errorText}</p>{/if}
</section>

<style>
	.nearby {
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.head {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
	}
	.cap {
		color: var(--rb-text-dim);
		letter-spacing: 0.08em;
	}
	.dim {
		margin: 0;
		color: var(--rb-text-dim);
		line-height: 1.35;
	}
	.rows {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	.row {
		display: grid;
		grid-template-columns: 1fr auto;
		grid-template-rows: auto auto;
		column-gap: 6px;
		row-gap: 1px;
		align-items: center;
		padding: 4px 6px;
		border: 1px solid var(--rb-border);
		border-radius: 3px;
	}
	.row[data-remembered] {
		border-color: var(--rb-link);
	}
	.name {
		font-size: var(--rb-fs-browser);
		font-weight: 600;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.path {
		grid-column: 1;
		grid-row: 2;
		color: var(--rb-text-dim);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.row > :global(button),
	.row > .dim {
		grid-column: 2;
		grid-row: 1 / 3;
	}
	.go {
		background: var(--rb-link);
		border-color: var(--rb-link);
		color: var(--rb-link-ink);
		font-weight: 700;
	}
	.outgoing {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 6px;
		padding: 4px 6px;
		border-left: 2px solid var(--rb-link);
		line-height: 1.35;
	}
	.outgoing.state-declined,
	.outgoing.state-expired,
	.outgoing.state-failed {
		border-left-color: var(--rb-link-warn);
	}
	.accepting {
		display: flex;
		align-items: center;
		gap: 6px;
		color: var(--rb-text-dim);
	}
	.err {
		margin: 0;
		border-left: 2px solid var(--rb-link-bad);
		padding-left: 5px;
		color: var(--rb-text);
	}
</style>
