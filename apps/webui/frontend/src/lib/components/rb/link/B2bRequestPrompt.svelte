<script lang="ts">
	/**
	 * B2BNEAR-03: the Accept / Decline prompt for a nearby Open DJ's "Ask to B2B". A banner under
	 * the top bar with the asker's name and the seconds left; Accept pairs both laptops (the same
	 * record the invite code makes) and joins Link, Decline tells the asker only "declined".
	 * Agents: `opendj b2b_nearby accept|decline <request_id>`, MCP `b2b_nearby_accept|decline`.
	 */
	import { ApiError } from '$lib/api/rb-http';
	import { pushToast } from '$lib/stores.svelte';
	import { acceptRequest, declineRequest } from './b2b-nearby-api';
	import { b2bRequests, refreshB2bRequests } from './b2b-requests.svelte';
	import { requestPromptText } from './link-tabs';
	import type { LinkPanelCommand } from './link-commands';

	let { send }: { send: (command: LinkPanelCommand) => unknown } = $props();

	let busy = $state<string | null>(null);
	let errorText = $state<string | null>(null);

	async function answer(id: string, accept: boolean, from: string): Promise<void> {
		busy = id;
		errorText = null;
		try {
			if (accept) {
				const pairing = await acceptRequest(id);
				// Starting a B2B turns Link on (the maintainer, Sun 11 Oct 2026).
				await send({ type: 'link_session', enabled: true });
				pushToast(`Paired with ${pairing.peer_label ?? from}: B2B on.`, 'info');
			} else {
				await declineRequest(id);
			}
		} catch (err) {
			errorText =
				err instanceof ApiError
					? `${err.message} (${err.code})`
					: err instanceof Error
						? err.message
						: String(err);
		} finally {
			busy = null;
			await refreshB2bRequests();
		}
	}
</script>

{#if b2bRequests.list.length > 0}
	<div class="b2b-requests" role="alert" aria-live="assertive" data-testid="b2b-request-prompt">
		{#each b2bRequests.list as request (request.id)}
			{@const copy = requestPromptText(request)}
			<div class="req" data-request-id={request.id}>
				<span class="who" data-testid="b2b-request-from">{copy.text}</span>
				<span class="left num" title="Seconds before this request expires unanswered"
					>{Math.ceil(request.expires_in_s)} s</span
				>
				{#if copy.note}<span class="note">{copy.note}</span>{/if}
				<span class="actions">
					<button
						type="button"
						class="rb-lit-button"
						disabled={busy !== null}
						data-testid="b2b-request-decline"
						title={`Decline: ${request.from_label} sees only "declined"`}
						onclick={() => void answer(request.id, false, request.from_label)}>Decline</button
					>
					<button
						type="button"
						class="rb-lit-button accept"
						disabled={busy !== null}
						data-testid="b2b-request-accept"
						title={`Pair with ${request.from_label} and start the B2B (turns Link on)`}
						onclick={() => void answer(request.id, true, request.from_label)}
						>{busy === request.id ? 'Pairing...' : 'Accept'}</button
					>
				</span>
			</div>
		{/each}
		{#if errorText}<p class="err" data-testid="b2b-request-error">{errorText}</p>{/if}
	</div>
{/if}

<style>
	.b2b-requests {
		position: fixed;
		top: 44px;
		left: 50%;
		transform: translateX(-50%);
		z-index: 70;
		display: flex;
		flex-direction: column;
		gap: 6px;
		width: min(420px, calc(100vw - 32px));
		padding: 8px 10px;
		background: var(--rb-panel);
		border: 1px solid var(--rb-link);
		border-radius: 4px;
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
	}
	.req {
		display: grid;
		grid-template-columns: 1fr auto;
		gap: 4px 8px;
		align-items: center;
	}
	.who {
		font-size: var(--rb-fs-browser);
		font-weight: 700;
	}
	.left {
		color: var(--rb-text-dim);
		font-variant-numeric: tabular-nums;
	}
	.note {
		grid-column: 1 / 3;
		color: var(--rb-text-dim);
	}
	.actions {
		grid-column: 1 / 3;
		display: flex;
		justify-content: flex-end;
		gap: 6px;
	}
	.accept {
		background: var(--rb-link);
		border-color: var(--rb-link);
		color: var(--rb-link-ink);
		font-weight: 700;
	}
	.err {
		margin: 0;
		border-left: 2px solid var(--rb-link-bad);
		padding-left: 5px;
	}
</style>
