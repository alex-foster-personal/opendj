<script lang="ts">
	/**
	 * B2BPAIR-01..03, simplified (the maintainer, Sat 10 Oct 2026): before linking, the B2B
	 * LINK panel shows two sections. INVITE: a code minted the moment the panel
	 * opens (re-minted quietly when it expires), large and mono, with COPY. JOIN:
	 * one input, "paste invite code here", and JOIN, which pairs with that code
	 * and joins the Link session in one step (b2b-join.ts, the same calls as
	 * `window.musicDjToolsB2b.join(code)`). Already paired: JOIN needs no code.
	 * When the other laptop accepts THIS laptop's code, this laptop joins Link too.
	 * Copy never shows a hostname, IP or port.
	 */
	import { copyText } from '$lib/clipboard';
	import { onDestroy, onMount } from 'svelte';
	import { ApiError } from '$lib/api/rb-http';
	import { forgetPairing, getPairing, type B2bPairing } from './b2b-pairing-api';
	import {
		codeComplete,
		errorCopy,
		formatTypedCode,
		isOwnInviteCode,
		pathLabel,
		peerStateLine
	} from './b2b-pairing-view';
	import { joinWithCode, readyInviteCode, type LinkSend } from './b2b-join';

	let { send }: { send: LinkSend } = $props();

	const POLL_MS = 2000;

	let pairing = $state<B2bPairing | null>(null);
	let inviteCode = $state<string | null>(null);
	let typed = $state('');
	let busy = $state<'mint' | 'join' | 'forget' | null>(null);
	let errorText = $state<string | null>(null);
	let copied = $state(false);
	const formatted = $derived(formatTypedCode(typed));
	const paired = $derived(pairing?.paired === true);
	const canJoin = $derived(busy === null && (paired || codeComplete(formatted)));
	// B2BREADDR-05: the partner stopped answering (searching) or was found at a new address.
	const peerLine = $derived(peerStateLine(pairing));

	function describe(err: unknown): string {
		if (err instanceof ApiError) return errorCopy(err.code, err.message);
		return err instanceof Error ? err.message : String(err);
	}

	async function mint(): Promise<void> {
		busy = 'mint';
		try {
			const ready = await readyInviteCode();
			inviteCode = ready?.code ?? null;
			copied = false;
		} catch (err) {
			errorText = describe(err);
		} finally {
			busy = null;
		}
	}

	async function refresh(): Promise<void> {
		try {
			const wasPaired = paired;
			pairing = await getPairing();
			// The other laptop accepted this laptop's code: join Link too (one step on both sides).
			if (!wasPaired && pairing.paired && inviteCode !== null) {
				inviteCode = null;
				await send({ type: 'link_session', enabled: true });
				return;
			}
			const open = pairing.invite?.open ? pairing.invite : null;
			if (open && open.code !== inviteCode) {
				inviteCode = open.code;
			} else if (!open && !pairing.paired && busy === null) {
				await mint();
			}
		} catch (err) {
			errorText = describe(err);
		}
	}

	async function join(): Promise<void> {
		// B2BPAIR-07: this laptop's own INVITE code is for the other DJ; say so without asking the engine.
		if (isOwnInviteCode(typed, inviteCode)) {
			errorText = errorCopy('own_invite_code', 'That is your own code.');
			return;
		}
		busy = 'join';
		errorText = null;
		try {
			pairing = await joinWithCode(paired && typed.trim() === '' ? null : formatted, send);
			typed = '';
		} catch (err) {
			errorText = describe(err);
		} finally {
			busy = null;
		}
	}

	async function forget(): Promise<void> {
		busy = 'forget';
		try {
			pairing = await forgetPairing();
		} catch (err) {
			errorText = describe(err);
		} finally {
			busy = null;
		}
		await refresh();
	}

	async function copyCode(): Promise<void> {
		if (!inviteCode) return;
		await copyText(inviteCode);
		copied = true;
	}

	let timer: ReturnType<typeof setInterval> | undefined;
	onMount(() => {
		void refresh();
		// Watch for the other laptop accepting. The code has no timer (B2BPAIR-08): refresh mints a
		// new one only once this one was used, cancelled or burned by wrong tries.
		timer = setInterval(() => void refresh(), POLL_MS);
	});
	onDestroy(() => clearInterval(timer));
</script>

<div class="sections" aria-label="Link with the other laptop">
	<section class="sec" data-testid="b2b-invite-section">
		<div class="label">INVITE</div>
		{#if paired}
			<div class="paired" data-testid="b2b-paired">
				<span class="dot" aria-hidden="true"></span>
				<span class="who"
					>Paired with <strong>{pairing?.peer_label || 'the other laptop'}</strong></span
				>
				<span
					class="path"
					title="Network path to the other laptop: the live route (LINK PATHS), else the path chosen when pairing. -- = not known"
					>{pathLabel(pairing?.path ?? pairing?.selected_path)}</span
				>
				<button
					class="btn quiet"
					onclick={() => void forget()}
					disabled={busy !== null}
					data-testid="b2b-forget"
					title="Forget the other laptop; the next link needs a new code"
				>
					{busy === 'forget' ? 'Forgetting...' : 'Forget'}
				</button>
			</div>
			{#if peerLine !== null}
				<p
					class="peer-state"
					data-testid="b2b-peer-state"
					data-peer-state={peerLine.tone}
					role="status"
					title={peerLine.title}
				>
					{peerLine.text}
					{#if peerLine.seconds !== null}<span class="peer-state-num" title={peerLine.secondsTitle}
							>{peerLine.seconds}</span
						>{/if}
				</p>
			{/if}
		{:else}
			<div class="code-row">
				<span
					class="code"
					data-testid="b2b-invite-code"
					aria-label="Invite code"
					title={inviteCode === null
						? 'Making a code...'
						: 'Read this code to the other DJ. It stays the same until it is used, cancelled, or burned by 5 wrong tries.'}
					>{inviteCode ?? '...'}</span
				>
				<button
					class="btn"
					onclick={() => void copyCode()}
					disabled={inviteCode === null}
					data-testid="b2b-copy-code"
					title="Copy the code to send it to the other DJ">{copied ? 'COPIED' : 'COPY'}</button
				>
			</div>
			<p class="hint">Give this code to the other DJ. Same Wi-Fi, LAN or cable.</p>
		{/if}
	</section>

	<form
		class="sec"
		data-testid="b2b-join-section"
		onsubmit={(event) => {
			event.preventDefault();
			if (canJoin) void join();
		}}
	>
		<label class="label" for="b2b-accept-code">JOIN</label>
		<div class="code-row">
			{#if !paired}
				<input
					id="b2b-accept-code"
					class="code-input"
					data-testid="b2b-accept-input"
					autocomplete="off"
					autocapitalize="characters"
					spellcheck="false"
					placeholder="paste invite code here"
					maxlength="9"
					value={typed === '' ? '' : formatted}
					oninput={(event) => (typed = event.currentTarget.value)}
				/>
			{/if}
			<button
				class="btn join"
				type="submit"
				disabled={!canJoin}
				data-testid="b2b-accept"
				title={paired
					? 'Join the Link session with the paired laptop'
					: 'Pair with this code and join the Link session, in one step'}
			>
				{busy === 'join' ? 'Joining...' : 'JOIN'}
			</button>
		</div>
		<p class="hint">
			{paired
				? 'Already paired: JOIN shares tempo and beat now.'
				: 'Type or paste the code the other laptop shows.'}
		</p>
	</form>

	{#if errorText}
		<p class="error" role="alert" data-testid="b2b-pairing-error">{errorText}</p>
	{/if}
</div>

<style>
	.sections {
		font-family: var(--rb-font);
		color: var(--rb-text);
		display: flex;
		flex-direction: column;
		gap: 8px;
		font-size: 11px;
	}
	.sec {
		display: flex;
		flex-direction: column;
		gap: 5px;
		padding: 8px;
		border: 1px solid var(--rb-border);
		border-radius: 3px;
	}
	.label {
		font-size: 10px;
		color: var(--rb-text-dim);
		letter-spacing: 0.08em;
	}
	.code-row {
		display: flex;
		gap: 4px;
		align-items: center;
	}
	.code,
	.code-input {
		font-family: ui-monospace, 'SF Mono', Menlo, monospace;
		font-size: 13px;
		letter-spacing: 0.12em;
	}
	.code {
		font-size: 20px;
		font-weight: 700;
		flex: 1;
		text-align: center;
		color: var(--rb-text);
		background: var(--rb-bg);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		padding: 3px 6px;
		user-select: all;
	}
	.code-input::placeholder {
		/* A format hint, not data: dim, regular case, no letter-spacing. */
		color: var(--rb-text-dim);
		text-transform: none;
		letter-spacing: 0;
		font-family: var(--rb-font);
		font-style: italic;
	}
	.code-input {
		width: 9ch;
		min-width: 0;
		flex: 1;
		color: var(--rb-text);
		background: var(--rb-bg);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		padding: 3px 6px;
		text-transform: uppercase;
	}
	.code-input:focus-visible {
		outline: 1px solid var(--rb-accent);
		outline-offset: 0;
	}
	.hint {
		margin: 0;
		font-size: 10px;
		color: var(--rb-text-dim);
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
		letter-spacing: 0.06em;
	}
	.btn.quiet {
		background: none;
	}
	.btn:disabled {
		opacity: 0.5;
		cursor: default;
	}
	.paired {
		display: flex;
		align-items: center;
		gap: 8px;
	}
	.peer-state {
		margin: 0;
		color: var(--rb-text-dim);
	}
	.peer-state[data-peer-state='searching'] {
		color: var(--rb-link-warn);
	}
	.peer-state-num {
		margin-left: 4px;
		font-variant-numeric: tabular-nums;
	}
	.dot {
		width: 6px;
		height: 6px;
		border-radius: 50%;
		background: var(--rb-green);
	}
	.who {
		flex: 1;
		min-width: 0;
	}
	.path {
		color: var(--rb-text-dim);
		font-size: 10px;
	}
	.error {
		margin: 0;
		font-size: 10px;
		color: var(--rb-text);
		border-left: 2px solid var(--rb-link-bad);
		padding-left: 5px;
	}
</style>
