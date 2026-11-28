<script lang="ts">
	// Issue #15756: crowd requests panel. Renders the crowd-requests store
	// snapshot; Load to a deck marks the request loaded only after the load
	// resolves (requests-panel-actions.ts). Not mounted yet (later wiring PR).
	import type {
		CrowdRequestRow,
		CrowdRequestsSnapshot,
		CrowdRequestsStore
	} from '$lib/rb/crowd-requests-store';
	import {
		REQUEST_DECKS,
		canLoadRequest,
		loadThenMark,
		type LoadToDeck,
		type RequestDeck
	} from './requests-panel-actions';

	let {
		store,
		loadToDeck,
		sessionOpen,
		setSessionOpen
	}: {
		store: CrowdRequestsStore;
		loadToDeck: LoadToDeck;
		sessionOpen: boolean;
		setSessionOpen: (open: boolean) => Promise<void>;
	} = $props();

	let snap = $state<CrowdRequestsSnapshot>(store.snapshot());
	let actionError = $state<string | null>(null);
	const shownError = $derived(snap.error ?? actionError);

	$effect(() =>
		store.subscribe((next) => {
			snap = next;
		})
	);

	function _errorMessage(err: unknown): string {
		return err instanceof Error ? err.message : String(err);
	}

	function toggleSession(): void {
		actionError = null;
		setSessionOpen(!sessionOpen).catch((err: unknown) => {
			actionError = `requests session toggle failed: ${_errorMessage(err)}`;
		});
	}

	function load(request: CrowdRequestRow, deck: RequestDeck): void {
		actionError = null;
		loadThenMark(store, loadToDeck, request, deck).catch((err: unknown) => {
			actionError = `load of request ${request.id} to deck ${deck} failed: ${_errorMessage(err)}`;
		});
	}
</script>

<section class="requests-panel" data-testid="requests-panel" aria-label="Requests">
	<header class="requests-header">
		<h2 class="requests-mark">Requests</h2>
		<span class="requests-badge" data-testid="requests-badge" aria-label="{snap.badge} new requests"
			>{snap.badge}</span
		>
		<button
			type="button"
			class="session-btn"
			data-testid="requests-session-toggle"
			aria-pressed={sessionOpen}
			onclick={toggleSession}>{sessionOpen ? 'Close' : 'Open'}</button
		>
	</header>
	{#if shownError !== null}
		<p class="requests-error" role="alert" data-testid="requests-error">{shownError}</p>
	{/if}
	{#if snap.requests.length === 0}
		<p class="requests-empty" data-testid="requests-empty">No requests</p>
	{:else}
		<ul class="requests-list">
			{#each snap.requests as request (request.id)}
				<li class="request-row" data-testid="request-row">
					<div class="request-info">
						<span class="request-name" data-testid="request-name">{request.requester_name}</span>
						{#if canLoadRequest(request)}
							<span class="request-title" data-testid="request-title">{request.title}</span>
							<span class="request-artist" data-testid="request-artist">{request.artist}</span>
						{:else}
							<span class="request-text" data-testid="request-text">{request.text}</span>
						{/if}
						<span class="request-votes" data-testid="request-votes">{request.votes}</span>
					</div>
					<div class="request-actions">
						{#if canLoadRequest(request)}
							{#each REQUEST_DECKS as deck (deck)}
								<button
									type="button"
									class="request-btn"
									data-testid="request-load"
									onclick={() => load(request, deck)}>Load to {deck}</button
								>
							{/each}
						{/if}
						<button
							type="button"
							class="request-btn"
							data-testid="request-dismiss"
							onclick={() => store.dismiss(request.id)}>Dismiss</button
						>
					</div>
				</li>
			{/each}
		</ul>
	{/if}
</section>

<style>
	.requests-panel {
		display: flex;
		flex-direction: column;
		min-height: 0;
		height: 100%;
		background: var(--rb-panel);
		color: var(--rb-text);
		font-size: var(--rb-fs-label);
	}
	.requests-header {
		display: flex;
		align-items: center;
		gap: 6px;
		min-height: 24px;
		padding: 0 6px;
		border-bottom: 1px solid var(--rb-border);
	}
	.requests-mark {
		margin: 0;
		font-size: inherit;
		font-weight: 600;
	}
	.requests-badge {
		min-width: 16px;
		padding: 0 4px;
		border-radius: 8px;
		background: var(--rb-accent);
		color: var(--rb-on-accent);
		text-align: center;
	}
	.session-btn,
	.request-btn {
		border: 1px solid var(--rb-border);
		background: transparent;
		color: var(--rb-text);
		font: inherit;
		cursor: pointer;
	}
	.session-btn {
		margin-left: auto;
	}
	.requests-error,
	.requests-empty {
		margin: 0;
		padding: 4px 6px;
		color: var(--rb-text-dim);
	}
	.requests-list {
		margin: 0;
		padding: 0;
		list-style: none;
		overflow-y: auto;
	}
	.request-row {
		display: flex;
		flex-direction: column;
		gap: 2px;
		padding: 4px 6px;
		border-bottom: 1px solid var(--rb-border);
	}
	.request-info,
	.request-actions {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	.request-name {
		font-weight: 600;
	}
	.request-artist {
		color: var(--rb-text-dim);
	}
	.request-votes {
		margin-left: auto;
	}
</style>
