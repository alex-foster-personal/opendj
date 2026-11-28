<script lang="ts">
	/**
	 * B2BNET-11: "Pair over the internet" in the B2B LINK panel. One DJ makes a code
	 * (`12-K7Q-4MX`, with the relay's 12 h countdown), the other types it; both pair through the
	 * relay, which only sees encrypted traffic. Every state is the engine's own `state`
	 * (b2b-internet-view.ts words it); every refusal shows its code. With no relay URL set the
	 * control is inert and its tooltip names MDT_B2B_RELAY_URL (no hidden default relay).
	 * Agent parity: the same routes as `opendj b2b_internet` and the MCP tools.
	 */
	import { copyText } from '$lib/clipboard';
	import { onDestroy, onMount } from 'svelte';
	import { ApiError } from '$lib/api/rb-http';
	import {
		acceptInternetCode,
		cancelInternetInvite,
		createInternetInvite,
		forgetInternetPairing,
		getInternet,
		type B2bInternet
	} from './b2b-internet-api';
	import {
		formatInternetCode,
		internetCard,
		internetCodeComplete,
		internetErrorText
	} from './b2b-internet-view';

	const POLL_OPEN_MS = 1000;

	let status = $state<B2bInternet | null>(null);
	let readError = $state<string | null>(null);
	let actionError = $state<string | null>(null);
	let open = $state(false);
	let busy = $state<'invite' | 'cancel' | 'join' | 'forget' | null>(null);
	let typed = $state('');
	let copied = $state(false);
	let now = $state(Date.now());
	const formatted = $derived(formatInternetCode(typed));
	const card = $derived(status === null ? null : internetCard(status, now));

	function describe(err: unknown): string {
		if (err instanceof ApiError) return internetErrorText(err.code, err.message);
		return err instanceof Error ? err.message : String(err);
	}

	async function refresh(): Promise<void> {
		try {
			status = await getInternet();
			readError = null;
		} catch (err) {
			readError = describe(err);
		}
		now = Date.now();
	}

	async function act(kind: NonNullable<typeof busy>, run: () => Promise<unknown>): Promise<void> {
		busy = kind;
		actionError = null;
		try {
			await run();
		} catch (err) {
			actionError = describe(err);
		} finally {
			busy = null;
		}
		await refresh();
	}

	const invite = () =>
		act('invite', async () => {
			copied = false;
			await createInternetInvite();
		});
	const cancel = () => act('cancel', cancelInternetInvite);
	const forget = () => act('forget', forgetInternetPairing);
	const join = () =>
		act('join', async () => {
			await acceptInternetCode(formatted);
			typed = '';
		});

	async function copyCode(code: string): Promise<void> {
		await copyText(code);
		copied = true;
	}

	let timer: ReturnType<typeof setInterval> | undefined;
	onMount(() => {
		void refresh();
		// Poll only while open: the countdown and the partner's arrival are live; collapsed, the
		// one read on mount is enough to know whether the control is inert.
		timer = setInterval(() => {
			if (open && busy === null) void refresh();
			else now = Date.now();
		}, POLL_OPEN_MS);
	});
	onDestroy(() => clearInterval(timer));
</script>

{#if card === null}
	<div
		class="way"
		data-testid="b2b-internet-loading"
		data-error={readError ?? ''}
		title={readError ?? 'Reading the internet pairing...'}
	>
		<span class="summary dim">Pair over the internet</span>
		{#if readError !== null}<p class="error" role="alert" data-testid="b2b-internet-read-error">
				{readError}
			</p>{/if}
	</div>
{:else if card.inert}
	<div
		class="way rb-inert"
		data-testid="b2b-internet-inert"
		data-state={card.state}
		title={card.title}
		aria-disabled="true"
	>
		<span class="summary dim">Pair over the internet</span>
	</div>
{:else}
	<details class="way" data-testid="b2b-internet-way" data-state={card.state} bind:open>
		<summary title={card.title}>Pair over the internet</summary>
		<div class="body">
			<p
				class="state tone-{card.tone}"
				role="status"
				data-testid="b2b-internet-state"
				data-state={card.state}
				title={card.title}
			>
				<span class="headline">{card.headline}</span>
				{#if card.since !== null}<span
						class="num"
						title={card.since.title}
						data-testid="b2b-internet-since">since {card.since.text}</span
					>{/if}
			</p>
			{#if card.detail !== null && card.tone !== 'idle'}
				<p class="detail" data-testid="b2b-internet-reason">{card.detail}</p>
			{/if}

			{#if card.code !== null}
				<div class="code-row">
					<span
						class="code"
						data-testid="b2b-internet-code"
						aria-label="Internet invite code"
						title={card.title}>{card.code}</span
					>
					<button
						class="btn"
						onclick={() => void copyCode(card.code ?? '')}
						data-testid="b2b-internet-copy"
						title="Copy the code to send it to the other DJ">{copied ? 'COPIED' : 'COPY'}</button
					>
				</div>
				{#if card.countdown !== null}
					<p class="hint">
						Expires in <span
							class="num"
							data-testid="b2b-internet-countdown"
							title={card.countdown.title}>{card.countdown.text}</span
						>
					</p>
				{/if}
			{/if}

			<div class="actions">
				{#if card.actions.invite}
					<button
						class="btn"
						onclick={() => void invite()}
						disabled={busy !== null}
						data-testid="b2b-internet-invite"
						title="Ask the relay for a code to give a DJ on another network"
					>
						{busy === 'invite'
							? 'Making a code...'
							: card.state === 'idle'
								? 'Make an internet code'
								: 'Make a new code'}
					</button>
				{/if}
				{#if card.actions.cancel}
					<button
						class="btn quiet"
						onclick={() => void cancel()}
						disabled={busy !== null}
						data-testid="b2b-internet-cancel"
						title="Close this code on the relay">Cancel code</button
					>
				{/if}
				{#if card.actions.forget}
					<button
						class="btn quiet"
						onclick={() => void forget()}
						disabled={busy !== null}
						data-testid="b2b-internet-forget"
						title="Forget the internet partner on this laptop; the next link needs a new code"
					>
						{busy === 'forget' ? 'Forgetting...' : 'Forget'}
					</button>
				{/if}
			</div>

			{#if card.actions.join}
				<form
					class="code-row"
					data-testid="b2b-internet-join"
					onsubmit={(event) => {
						event.preventDefault();
						if (busy === null && internetCodeComplete(formatted)) void join();
					}}
				>
					<input
						class="code-input"
						data-testid="b2b-internet-input"
						autocomplete="off"
						autocapitalize="characters"
						spellcheck="false"
						placeholder="their code, like 12-K7Q-4MX"
						maxlength="14"
						value={typed === '' ? '' : formatted}
						oninput={(event) => (typed = event.currentTarget.value)}
						aria-label="The other DJ's internet code"
					/>
					<button
						class="btn join"
						type="submit"
						disabled={busy !== null || !internetCodeComplete(formatted)}
						data-testid="b2b-internet-accept"
						title="Pair with this code through the relay"
					>
						{busy === 'join' ? 'Joining...' : 'JOIN'}
					</button>
				</form>
			{/if}

			{#if actionError !== null}<p class="error" role="alert" data-testid="b2b-internet-error">
					{actionError}
				</p>{/if}
			{#if readError !== null}<p class="error" role="alert" data-testid="b2b-internet-read-error">
					{readError}
				</p>{/if}
		</div>
	</details>
{/if}

<style>
	.way {
		font-family: var(--rb-font);
		color: var(--rb-text);
		font-size: 11px;
	}
	summary,
	.summary {
		cursor: pointer;
		color: var(--rb-text-dim);
		font-size: 10px;
		letter-spacing: 0.04em;
	}
	.rb-inert .summary {
		cursor: default;
		opacity: 0.5;
	}
	.body {
		display: flex;
		flex-direction: column;
		gap: 5px;
		padding: 6px 0 2px;
	}
	.state {
		margin: 0;
		display: flex;
		gap: 6px;
		align-items: baseline;
	}
	.headline {
		font-weight: 600;
	}
	.tone-ok .headline {
		color: var(--rb-green);
	}
	.tone-wait .headline {
		color: var(--rb-link-warn);
	}
	.tone-bad .headline {
		color: var(--rb-link-bad);
	}
	.detail,
	.hint {
		margin: 0;
		font-size: 10px;
		color: var(--rb-text-dim);
		overflow-wrap: anywhere;
	}
	.num {
		font-variant-numeric: tabular-nums;
		color: var(--rb-text-dim);
	}
	.code-row,
	.actions {
		display: flex;
		gap: 4px;
		align-items: center;
	}
	.code,
	.code-input {
		font-family: ui-monospace, 'SF Mono', Menlo, monospace;
		letter-spacing: 0.1em;
	}
	.code {
		flex: 1;
		font-size: 18px;
		font-weight: 700;
		text-align: center;
		background: var(--rb-bg);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		padding: 3px 6px;
		user-select: all;
	}
	.code-input {
		flex: 1;
		min-width: 0;
		font-size: 13px;
		color: var(--rb-text);
		background: var(--rb-bg);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		padding: 3px 6px;
		text-transform: uppercase;
	}
	.code-input::placeholder {
		color: var(--rb-text-dim);
		text-transform: none;
		letter-spacing: 0;
		font-family: var(--rb-font);
		font-style: italic;
	}
	.btn {
		font: inherit;
		font-size: 11px;
		border-radius: 2px;
		padding: 3px 8px;
		cursor: pointer;
		border: 1px solid var(--rb-border);
		background: var(--rb-panel-raised);
		color: var(--rb-text);
	}
	.btn.join {
		background: var(--rb-link);
		border-color: var(--rb-link);
		color: var(--rb-link-ink);
		font-weight: 700;
	}
	.btn.quiet {
		background: none;
	}
	.btn:disabled {
		opacity: 0.5;
		cursor: default;
	}
	.error {
		margin: 0;
		font-size: 10px;
		border-left: 2px solid var(--rb-link-bad);
		padding-left: 5px;
		overflow-wrap: anywhere;
	}
</style>
