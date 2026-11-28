<script lang="ts">
	/**
	 * LINK-29..31: the B2B shout button (a SHOUT text label) beside LINK, its
	 * preset menu, and the bubbles: an incoming shout drops out of the LINK area
	 * with YES / 1 SEC / NO text replies, and the sender sees the answer in a small bubble.
	 * Design audit item 15: no icons (the design system has none), and the
	 * "unanswered" pulse is an opacity ring, so the label itself never dims.
	 * LINK-34: while the sender waits, no bubble at all, only a pending dot on this button.
	 * Bubbles hang BELOW the top bar from this button, never over the decks'
	 * transport. Shown only while Link is joined and a peer URL is set.
	 * LINK-104: a statement shout ("That was siiick") has no reply buttons and closes
	 * itself 3 s after it is drawn, a 3, 2, 1 beside its x. LINK-105: the answer bubble
	 * quotes the reply ("1 sec") and closes itself the same way.
	 */
	import { onDestroy } from 'svelte';
	import { SvelteSet } from 'svelte/reactivity';
	import { linkSession } from '$lib/rb/link/link-session-state.svelte';
	import { linkPanelUi } from './link-panel-ui.svelte';
	import { linkDropBannerVisible } from '$lib/rb/link/link-drop.svelte';
	import {
		SHOUT_REPLY_BUTTONS,
		SHOUT_REPLY_LABEL,
		SHOUT_REPLY_TEXT,
		ageLabel,
		bubbleAutoDismisses,
		hiddenIncomingCount,
		latestOpenOutgoing,
		openIncoming,
		outgoingBubbleVisible,
		outgoingPending,
		outgoingStatus,
		peerDisplayName,
		peerProblem,
		shoutButtonVisible,
		shoutHistory,
		trackLine,
		trackTitle,
		eqHintReading,
		type ShoutReply
	} from '$lib/rb/link/b2b-shout';
	import {
		ackShout,
		replyToShout,
		sendFreeTextShout,
		sendShout,
		shoutStore,
		startShoutPolling,
		stopShoutPolling
	} from '$lib/rb/link/b2b-shout.svelte';
	import { mixerState } from '$lib/player/state.svelte';
	import { eqDbFromKnob, type DeckId } from '$lib/player/constants';
	import ShoutCountdown from './ShoutCountdown.svelte';

	let menuOpen = $state(false);
	let busy = $state(false);
	let actionError = $state<string | null>(null);
	let nowMs = $state(Date.now());

	$effect(() => {
		if (!linkSession.enabled) {
			stopShoutPolling();
			return undefined;
		}
		return startShoutPolling();
	});
	const clock = setInterval(() => (nowMs = Date.now()), 5000);
	onDestroy(() => {
		clearInterval(clock);
		stopShoutPolling();
	});

	const feed = $derived(shoutStore.feed);
	const visible = $derived(shoutButtonVisible(linkSession.enabled, feed));
	// LINK-104/103: a bubble whose countdown ran out leaves the screen at exactly 3 s, before the
	// dismiss / ack round trip and feed refresh land; a failed call puts it back with the error.
	const closedHere = new SvelteSet<string>();
	function closeAtZero(id: string, call: () => Promise<unknown>): void {
		closedHere.add(id);
		void run(async () => {
			try {
				await call();
			} catch (error) {
				closedHere.delete(id);
				throw error;
			}
		});
	}
	// The id is read once, up front: closing hides the bubble, so `outgoingShown` is null by the time the ack runs.
	function closeReplyAtZero(id: string): void {
		closeAtZero(id, () => ackShout(id));
	}
	const incoming = $derived(openIncoming(feed).filter((s) => !closedHere.has(s.id)));
	const hidden = $derived(hiddenIncomingCount(feed));
	const outgoing = $derived(latestOpenOutgoing(feed));
	const problem = $derived(peerProblem(feed));
	// LINK-34: never a raw hostname in copy; `outgoingStatus` maps the raw name itself.
	const rawPeerName = $derived(feed?.peer_machine ?? null);
	const peerName = $derived(peerDisplayName(rawPeerName));
	// LINK-34: a waiting shout draws no bubble (it covered "Mix out"); the
	// button shows a quiet pending dot until the answer opens the bubble.
	const pending = $derived(outgoingPending(outgoing));
	// Design audit P0-2: the answer bubble hid the B2B panel's header and ate
	// clicks on its close button, so it stays hidden while that panel is open.
	// LINK-60: no bubble while the connection-drop banner is up, which it would cover
	// (an open incoming shout keeps the button yellow and comes back with the connection).
	const outgoingShown = $derived(
		outgoingBubbleVisible(outgoing) &&
			outgoing !== null &&
			!closedHere.has(outgoing.id) &&
			!linkPanelUi.open &&
			!linkDropBannerVisible()
			? outgoing
			: null
	);
	const history = $derived(shoutHistory(feed));
	// LINK-86: EQ hints get their own menu section under the plain presets.
	const plainPresets = $derived(feed === null ? [] : feed.presets.filter((p) => p.eq_hint == null));
	const eqPresets = $derived(feed === null ? [] : feed.presets.filter((p) => p.eq_hint != null));
	function hintReading(hint: NonNullable<(typeof eqPresets)[number]['eq_hint']>): {
		text: string;
		title: string;
	} {
		const channel =
			hint.deck >= 1 && hint.deck <= 4 ? mixerState.channels[hint.deck as DeckId] : null;
		return eqHintReading(hint, channel ?? null, eqDbFromKnob);
	}
	// LINK-94, TEMPORARY R&D capture tool (the maintainer: "add a text entry for now ... we'll remove it later").
	let freeText = $state('');
	function sendFree(): void {
		const text = freeText.trim();
		if (text === '') return;
		void run(async () => {
			await sendFreeTextShout(text);
			freeText = '';
			menuOpen = false;
		});
	}

	async function run(action: () => Promise<unknown>): Promise<void> {
		busy = true;
		actionError = null;
		try {
			await action();
		} catch (error) {
			actionError = error instanceof Error ? error.message : String(error);
		} finally {
			busy = false;
		}
	}

	function send(presetId: string): void {
		void run(async () => {
			await sendShout(presetId);
			menuOpen = false;
		});
	}

	function reply(id: string, value: ShoutReply): void {
		void run(() => replyToShout(id, value));
	}

	function onWindowKey(event: KeyboardEvent): void {
		if (event.key === 'Escape') menuOpen = false;
	}

	// The top bar clips overflow, so the pop-ups are moved to <body> and pinned
	// under this button with fixed coordinates: they hang below the LINK area of
	// the top bar and never over the decks' transport.
	let buttonEl = $state<HTMLButtonElement | null>(null);
	let anchor = $state({ x: 0, y: 0 });
	const showingPop = $derived(
		menuOpen || (incoming.length > 0 && !linkDropBannerVisible()) || outgoingShown !== null
	);
	function measureAnchor(): void {
		if (buttonEl === null) return;
		const rect = buttonEl.getBoundingClientRect();
		anchor = { x: rect.left + rect.width / 2, y: rect.bottom + 8 };
	}
	$effect(() => {
		if (showingPop) measureAnchor();
	});
	// Design audit P0-1: mounted inside `.perf-root`, where the `--rb-*` skin
	// tokens are defined (theme.css scopes them there). On <body> no token
	// resolved and every skin got the hard-coded fallbacks. No fallback now:
	// a missing root is an error, not a silently unskinned bubble.
	function portal(node: HTMLElement): { destroy: () => void } {
		const root = buttonEl?.closest('.perf-root') ?? document.querySelector('.perf-root');
		if (root === null)
			throw new Error(
				'B2B shout pop-ups must mount inside .perf-root (the skin tokens live there)'
			);
		root.appendChild(node);
		return { destroy: () => node.remove() };
	}
</script>

<svelte:window onkeydown={onWindowKey} onresize={measureAnchor} />

{#if visible && feed}
	<div class="shout-anchor" data-testid="b2b-shout">
		<button
			bind:this={buttonEl}
			class="shout-btn"
			class:has-open={incoming.length > 0}
			class:degraded={problem !== null}
			class:pending
			aria-label={pending && outgoing
				? outgoingStatus(outgoing, rawPeerName)
				: 'Shout to the other DJ'}
			aria-expanded={menuOpen}
			title={problem !== null
				? `Shout: peer problem - ${problem}`
				: pending && outgoing
					? outgoingStatus(outgoing, rawPeerName)
					: `Shout to ${peerName}`}
			data-testid="b2b-shout-button"
			data-pending={pending ? 'true' : 'false'}
			onclick={() => (menuOpen = !menuOpen)}
		>
			<span class="shout-label">SHOUT</span>
			{#if pending}<span class="pending-dot" aria-hidden="true" data-testid="b2b-shout-pending"
				></span>{/if}
		</button>

		{#if menuOpen}
			<div
				class="shout-pop menu"
				role="menu"
				data-testid="b2b-shout-menu"
				use:portal
				style="left: {anchor.x}px; top: {anchor.y}px"
			>
				{#each plainPresets as preset (preset.id)}
					<button
						class="preset"
						role="menuitem"
						disabled={busy}
						title={preset.attaches_track
							? 'Sends the selected browser track (or a cued, stopped deck) with title, key and BPM'
							: preset.text}
						data-testid="b2b-shout-preset-{preset.id}"
						onclick={() => send(preset.id)}
					>
						{preset.text}{#if preset.attaches_track}<span class="tag">+ track</span>{/if}
					</button>
				{/each}
				{#if eqPresets.length > 0}
					<div class="mh" role="presentation">EQ HINT</div>
					{#each eqPresets as preset (preset.id)}
						<button
							class="preset"
							role="menuitem"
							disabled={busy}
							title={`A suggestion: the other DJ sees their own deck ${preset.eq_hint?.deck} ${preset.eq_hint?.band.toUpperCase()} reading and turns it themselves. Nothing is changed remotely.`}
							data-testid="b2b-shout-preset-{preset.id}"
							onclick={() => send(preset.id)}
						>
							{preset.text}<span class="hint"
								>shows them their deck {preset.eq_hint?.deck}
								{preset.eq_hint?.band.toUpperCase()} reading</span
							>
						</button>
					{/each}
				{/if}
				{#if feed.free_text}
					<!-- LINK-94 TEMPORARY: free text for capturing what else DJs need to say; remove with the R&D phase. -->
					<form
						class="free"
						data-testid="b2b-shout-free"
						onsubmit={(e) => {
							e.preventDefault();
							sendFree();
						}}
					>
						<input
							type="text"
							maxlength={feed.free_text.max_chars}
							placeholder="type a shout"
							aria-label="Free-text shout"
							title={`Temporary: say anything (up to ${feed.free_text.max_chars} characters); they answer YES / 1 SEC / NO. Helps find which shouts to add.`}
							bind:value={freeText}
							data-testid="b2b-shout-free-input"
						/>
						<button
							type="submit"
							class="preset send"
							disabled={busy || freeText.trim() === ''}
							data-testid="b2b-shout-free-send">SEND</button
						>
					</form>
				{/if}
				{#if problem !== null}
					<p class="warn" data-testid="b2b-shout-peer-problem">Peer: {problem}</p>
				{/if}
				{#if actionError !== null}
					<p class="warn" data-testid="b2b-shout-error">{actionError}</p>
				{/if}
				{#if history.length > 0}
					<div class="history" data-testid="b2b-shout-history">
						{#each history as item (`${item.direction}-${item.id}`)}
							<div class="hist-row" title={new Date(item.at_ms).toLocaleTimeString()}>
								<span class="dir">{item.direction === 'in' ? peerName : 'me'}</span>
								<span class="hist-text">{item.text}</span>
								<span
									class="hist-reply"
									title={item.reply ? SHOUT_REPLY_TEXT[item.reply] : 'no answer yet'}
									>{item.reply ? SHOUT_REPLY_LABEL[item.reply] : '--'}</span
								>
								<span class="hist-age">{ageLabel(item.at_ms, nowMs)}</span>
							</div>
						{/each}
					</div>
				{/if}
			</div>
		{:else if incoming.length > 0 && !linkDropBannerVisible()}
			<div class="shout-pop bubbles" use:portal style="left: {anchor.x}px; top: {anchor.y}px">
				{#each incoming as shout (shout.id)}
					<div class="bubble incoming" role="alert" data-testid="b2b-shout-incoming">
						<div class="bubble-head">
							<span class="who">{peerDisplayName(shout.from)}</span>
							<span class="close">
								{#if bubbleAutoDismisses(shout, 'in')}<ShoutCountdown
										what="shout"
										ondone={() => closeAtZero(shout.id, () => replyToShout(shout.id, 'dismiss'))}
									/>{/if}
								<button
									class="x"
									title="Dismiss"
									aria-label="Dismiss"
									disabled={busy}
									onclick={() => reply(shout.id, 'dismiss')}>x</button
								>
							</span>
						</div>
						<div class="text">{shout.text}</div>
						{#if shout.eq_hint}
							{@const reading = hintReading(shout.eq_hint)}
							<div class="track" title={reading.title} data-testid="b2b-shout-eq-reading">
								{reading.text}
							</div>
						{/if}
						{#if shout.track}
							<div class="track" title={trackTitle(shout.track)} data-testid="b2b-shout-track">
								{trackLine(shout.track)}
							</div>
						{/if}
						{#if shout.needs_reply}
							<div class="replies">
								{#each SHOUT_REPLY_BUTTONS as button (button.reply)}
									<button
										class="reply"
										title={button.title}
										disabled={busy}
										data-testid="b2b-shout-reply-{button.reply}"
										aria-label={button.title}
										onclick={() => reply(shout.id, button.reply)}>{button.label}</button
									>
								{/each}
							</div>
						{/if}
					</div>
				{/each}
				{#if hidden > 0}
					<div class="more" title="Older open shouts wait until these are answered">
						+{hidden} more
					</div>
				{/if}
				{#if actionError !== null}
					<p class="warn bubble-warn" data-testid="b2b-shout-error">{actionError}</p>
				{/if}
			</div>
		{:else if outgoingShown}
			<div class="shout-pop bubbles" use:portal style="left: {anchor.x}px; top: {anchor.y}px">
				<div class="bubble outgoing answered" data-testid="b2b-shout-outgoing">
					<span class="mini-text">{outgoingShown.text}</span>
					<span
						class="mini-status"
						title={outgoingStatus(outgoingShown, rawPeerName)}
						data-testid="b2b-shout-reply-text">{outgoingStatus(outgoingShown, rawPeerName)}</span
					>
					{#key outgoingShown.id}
						{#if bubbleAutoDismisses(outgoingShown, 'out')}<ShoutCountdown
								what="reply"
								ondone={() => closeReplyAtZero(outgoingShown.id)}
							/>{/if}
					{/key}
					<button
						class="x"
						title="Close"
						aria-label="Close"
						disabled={busy}
						onclick={() => void run(() => ackShout(outgoingShown.id))}>x</button
					>
				</div>
				{#if actionError !== null}
					<p class="warn bubble-warn" data-testid="b2b-shout-error">{actionError}</p>
				{/if}
			</div>
		{/if}
	</div>
{/if}

<style>
	.shout-anchor {
		position: relative;
		display: inline-flex;
		align-items: center;
		margin-left: 4px;
	}
	/* A perf-scale text button: 10 px label, 2 px radius, flat (design audit item 15). */
	.shout-btn {
		position: relative;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		background: var(--rb-panel-raised);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		padding: 2px 6px;
		cursor: pointer;
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: max(10px, var(--rb-fs-label));
		font-weight: 700;
		letter-spacing: 0.08em;
		line-height: 12px;
	}
	.shout-btn:hover {
		background: var(--rb-border);
	}
	/* LINK-34: quiet "sent, no answer yet" mark; the bubble only opens on the answer. */
	.pending-dot {
		position: absolute;
		top: 0;
		right: -1px;
		width: 5px;
		height: 5px;
		border-radius: 50%;
		background: var(--rb-text);
		opacity: 0.85;
		animation: shout-pending 1.6s ease-in-out infinite;
	}
	@keyframes shout-pending {
		0%,
		100% {
			opacity: 0.85;
		}
		50% {
			opacity: 0.25;
		}
	}
	.shout-btn.degraded {
		color: var(--rb-text-dim);
	}
	/* An unanswered shout: the label goes bubble yellow and a ring pulses in opacity; the label never dims. */
	.shout-btn.has-open {
		color: var(--rb-master-ink);
		background: var(--rb-yellow);
		border-color: var(--rb-yellow);
	}
	.shout-btn.has-open::after {
		content: '';
		position: absolute;
		inset: -3px;
		border: 1px solid var(--rb-yellow);
		border-radius: 3px;
		pointer-events: none;
		animation: shout-pulse 0.9s ease-in-out infinite alternate;
	}
	@keyframes shout-pulse {
		from {
			opacity: 1;
		}
		to {
			opacity: 0.45;
		}
	}
	.shout-pop {
		position: fixed;
		transform: translateX(-50%);
		z-index: 10000;
		font-family: var(--rb-font);
		font-size: 11px;
	}
	.menu {
		min-width: 240px;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 4px;
		padding: 4px;
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	.preset {
		text-align: left;
		background: none;
		border: 1px solid transparent;
		color: var(--rb-text);
		padding: 5px 8px;
		border-radius: 4px;
		cursor: pointer;
		font: inherit;
	}
	.preset:hover:not(:disabled) {
		border-color: var(--rb-link-onair);
	}
	.mh {
		padding: 6px 8px 2px;
		border-top: 1px solid var(--rb-border);
		color: var(--rb-text-dim);
		font-size: 10px;
		font-weight: 600;
		letter-spacing: 0.08em;
	}
	.hint {
		display: block;
		margin-top: 2px;
		font-size: 10px;
		color: var(--rb-text-dim);
	}
	.free {
		display: flex;
		gap: 4px;
		padding: 6px 4px 2px;
		border-top: 1px solid var(--rb-border);
	}
	.free input {
		flex: 1;
		min-width: 0;
		background: var(--rb-bg);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		padding: 4px 5px;
		font: inherit;
	}
	.free input::placeholder {
		color: var(--rb-text-dim);
		font-style: italic;
	}
	.preset.send {
		border-color: var(--rb-border);
		font-weight: 700;
		letter-spacing: 0.06em;
	}
	.tag {
		margin-left: 6px;
		font-size: max(10px, var(--rb-fs-label));
		color: var(--rb-text-dim);
	}
	.warn {
		margin: 4px 6px;
		color: var(--rb-link-bad);
		font-size: 10px;
	}
	.history {
		border-top: 1px solid var(--rb-border);
		margin-top: 4px;
		padding-top: 4px;
		max-height: 84px;
		overflow-y: auto;
	}
	.hist-row {
		display: grid;
		grid-template-columns: 70px 1fr auto auto;
		gap: 6px;
		padding: 1px 6px;
		color: var(--rb-text-dim);
		font-size: 10px;
	}
	.dir {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.hist-text {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.bubbles {
		display: flex;
		flex-direction: column;
		gap: 6px;
		width: max-content;
		max-width: 260px;
	}
	.bubble {
		position: relative;
		background: var(--rb-yellow);
		color: var(--rb-master-ink);
		border-radius: 4px;
		padding: 6px 8px;
	}
	.bubble:first-child::before {
		content: '';
		position: absolute;
		top: -7px;
		left: 50%;
		transform: translateX(-50%);
		border: 7px solid transparent;
		border-top: 0;
		border-bottom-color: var(--rb-yellow);
	}
	.bubble.outgoing {
		display: flex;
		gap: 8px;
		align-items: center;
		background: var(--rb-panel);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
		padding: 3px 6px;
		font-size: 10px;
	}
	.bubble.outgoing::before {
		border-bottom-color: var(--rb-border);
	}
	.bubble.outgoing.answered {
		border-color: var(--rb-link-ok);
	}
	.mini-text {
		color: var(--rb-text-dim);
		max-width: 120px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.mini-status {
		font-weight: 700;
		white-space: nowrap;
	}
	.bubble-head {
		display: flex;
		gap: 10px;
		justify-content: space-between;
		align-items: center;
		font-size: max(10px, var(--rb-fs-label));
		text-transform: uppercase;
		letter-spacing: 0.06em;
		opacity: 0.75;
	}
	.text {
		font-size: 13px;
		font-weight: 700;
		margin: 2px 0 4px;
	}
	.track {
		font-size: 10px;
		margin-bottom: 4px;
		opacity: 0.85;
	}
	.replies {
		display: flex;
		gap: 4px;
	}
	.reply {
		flex: 1;
		background: color-mix(in srgb, var(--rb-master-ink) 15%, transparent);
		border: 1px solid color-mix(in srgb, var(--rb-master-ink) 35%, transparent);
		border-radius: 4px;
		color: inherit;
		font: inherit;
		font-weight: 700;
		font-size: 13px;
		white-space: nowrap;
		padding: 3px 8px;
		cursor: pointer;
	}
	.reply:hover:not(:disabled) {
		background: color-mix(in srgb, var(--rb-master-ink) 30%, transparent);
	}
	.reply {
		display: inline-flex;
		align-items: center;
		justify-content: center;
	}
	.close {
		display: inline-flex;
		align-items: center;
		font-size: max(10px, var(--rb-fs-label));
	}
	.bubble-warn {
		background: var(--rb-panel);
		border: 1px solid var(--rb-link-bad);
		border-radius: 4px;
		padding: 3px 6px;
		margin: 0;
	}
	.x {
		background: none;
		border: none;
		color: inherit;
		cursor: pointer;
		font: inherit;
		padding: 0 2px;
	}
	.more {
		font-size: 10px;
		color: var(--rb-text-dim);
		text-align: center;
	}
	@media (prefers-reduced-motion: reduce) {
		.shout-btn.has-open::after,
		.pending-dot {
			animation: none;
		}
	}
</style>
