<script lang="ts">
	import { MAX_TOOL_ROUNDS, type DoneReason } from '$lib/assistant/agent-contract';
	import type { Item } from '$lib/assistant/agent-session';
	import {
		TIER_CHIP,
		KEYLESS_SETUP_DETAILS,
		availabilityNotice,
		hasOwnLabel,
		canRetryError,
		errorText,
		toolLabel,
		type Availability
	} from '$lib/assistant/agent-labels';
	import { plainDashes, renderMarkdown } from '$lib/assistant/markdown';
	import {
		OJ_BUTTON_IDLE,
		canPressOjButton,
		ojButtonStateWords,
		type OjReplyButtons
	} from '$lib/assistant/oj-buttons';
	import type { Snippet } from 'svelte';
	import { TOOL_STATUS_LABEL } from './agent-sidebar-view-constants';
	import { argSummary, pendingLabel, pretty, tierTitle } from './agent-sidebar-view-format';
	import type { Decision } from './AgentSidebarView.svelte';

	interface Props {
		items: Item[];
		/** Zero means there are no restored items to label. */
		restoredItemCount?: number;
		busy: boolean;
		done: DoneReason | null;
		availability: Availability;
		suggestions?: string[];
		/** OJ starter chips (#14040), drawn under the intro while the log is empty. */
		starters?: Snippet | undefined;
		decisions?: Record<string, Decision>;
		open: Record<string, boolean>;
		canAnswerHeld: boolean;
		nextHeld: Item | undefined;
		thinking: boolean;
		log?: HTMLDivElement | undefined;
		onscroll?: () => void;
		onsend: (text: string) => void;
		onapprove: (callId: string) => void;
		ondecline: (callId: string) => void;
		onalternative?: ((callId: string, alternativeId: string) => void) | undefined;
		ontoggle: (id: string) => void;
		/** Try again under the last error: resend the same history. */
		onretry?: (() => void) | undefined;
		/** Playback and levels is ticked: the keyless notice says instant commands run at once. */
		playbackPreapproved?: boolean;
		/** OJ3: the buttons under finished replies, keyed by each reply's last item. */
		replies?: OjReplyButtons | undefined;
		/** Show a button description beside the panel; null hides it. */
		onhoverdesc?: ((hint: { text: string; rect: DOMRect } | null) => void) | undefined;
	}

	let {
		items,
		restoredItemCount = 0,
		busy,
		done,
		availability,
		suggestions = [],
		starters,
		decisions = {},
		open,
		canAnswerHeld,
		nextHeld,
		thinking,
		log = $bindable(),
		onscroll,
		onsend,
		onapprove,
		ondecline,
		onalternative,
		ontoggle,
		onretry,
		playbackPreapproved = false,
		replies,
		onhoverdesc
	}: Props = $props();
</script>

<div class="log" role="log" aria-live="polite" aria-label="Conversation" bind:this={log} {onscroll}>
	{#if availability !== 'ready'}
		<p class="notice notice-{availability}" role="status">
			{availabilityNotice(availability, playbackPreapproved)}
		</p>
		{#if availability === 'keyless'}
			<details class="notice setup-details">
				<summary>For setup</summary>
				<p>{KEYLESS_SETUP_DETAILS}</p>
			</details>
		{/if}
	{:else if items.length === 0}
		<p class="muted intro">
			Ask about your library, or tell it what to do. Anything that changes a deck, your library or
			this computer waits for your OK first.
		</p>
		<div class="suggestions">
			{#each suggestions as suggestion (suggestion)}
				<button type="button" class="suggestion" onclick={() => onsend(suggestion)}
					>{suggestion}</button
				>
			{/each}
		</div>
		{@render starters?.()}
	{/if}

	{#snippet itemRange(start: number, end: number)}
		{#each items.slice(start, end) as item, offset (offset)}
			{@const index = start + offset}
			{#if item.kind === 'user'}
				<p class="user">{item.text}</p>
			{:else if item.kind === 'tier'}
				<span class="tier" title={tierTitle(item)}>
					<b data-testid="oj-tier-chip">{TIER_CHIP[item.tier]}</b>
				</span>
			{:else if item.kind === 'text' && item.summary !== undefined}
				<p class="reply-summary" data-testid="oj-reply-summary">{plainDashes(item.summary)}</p>
				<details class="reply-full">
					<summary>Full reply</summary>
					<div class="md">{@html renderMarkdown(item.text)}</div>
				</details>
			{:else if item.kind === 'text'}
				<div class="md" class:streaming={busy && index === items.length - 1}>
					{@html renderMarkdown(item.text)}
				</div>
			{:else if item.kind === 'tool' && item.call.name !== 'reply_buttons'}
				{@const id = item.call.id}
				{@const label = toolLabel(item.call.name, item.call.arguments, item.names)}
				{@const summary = argSummary(item.call.arguments)}
				{@const pending = item.status === 'held' ? pendingLabel(decisions[id]) : null}
				<section
					class="tool status-{item.status}"
					class:left-3={item.stepsLeft === 3}
					class:left-2={item.stepsLeft === 2}
					class:left-1={item.stepsLeft === 1}
					aria-label={label}
					data-call-id={id}
					data-steps-left={item.stepsLeft}
				>
					<button
						type="button"
						class="tool-row"
						aria-expanded={open[id] === true}
						title="Tool {item.call.name} - click for arguments and result"
						onclick={() => ontoggle(id)}
					>
						<svg class="chevron" class:open={open[id]} viewBox="0 0 16 16" aria-hidden="true"
							><path d="M6 4l4 4-4 4" /></svg
						>
						<span class="tool-name" title={label}>{label}</span>
						{#if !hasOwnLabel(item.call.name)}
							<span class="tool-arg" title={summary}>{summary}</span>
						{/if}
						{#if item.preapproved}
							<span
								class="tool-state preapproved"
								title="Ran without asking: ticked under Approvals">Pre-approved</span
							>
						{/if}
						{#if item.status === 'ok'}
							<svg class="tick" viewBox="0 0 16 16" role="img" aria-label="Done"
								><path d="M3.5 8.5l3 3 6-7" /></svg
							>
						{:else}
							<span class="tool-state">{pending ?? TOOL_STATUS_LABEL[item.status]}</span>
						{/if}
					</button>
					{#if open[id]}
						<div class="tool-body">
							<p class="body-label">Arguments</p>
							<pre>{pretty(item.call.arguments)}</pre>
							{#if item.status === 'ok' || item.status === 'failed' || item.status === 'declined'}
								<p class="body-label">Result</p>
								<pre>{pretty(item.error ?? item.result)}</pre>
							{/if}
						</div>
					{/if}
					{#if item.status === 'failed' && item.error}
						<p class="tool-error">{item.error.message}</p>
					{/if}
					{#if item.status === 'held' && !pending}
						{#if item.reason}<p class="tool-reason">{item.reason}</p>{/if}
						<div class="tool-actions">
							<button
								type="button"
								class="primary"
								data-testid="oj-approve"
								disabled={!canAnswerHeld}
								onclick={() => onapprove(id)}
							>
								Do it{#if nextHeld === item}<kbd>Enter</kbd>{/if}
							</button>
							{#each item.alternatives ?? [] as alternative (alternative.id)}
								<button
									type="button"
									class="alternative"
									data-testid="oj-alternative"
									data-alternative-id={alternative.id}
									disabled={!canAnswerHeld}
									onclick={() => onalternative?.(id, alternative.id)}
								>
									{alternative.label}
								</button>
							{/each}
							<button type="button" disabled={!canAnswerHeld} onclick={() => ondecline(id)}>
								Don't{#if nextHeld === item}<kbd>Esc</kbd>{/if}
							</button>
						</div>
					{/if}
				</section>
			{:else if item.kind === 'error'}
				<div class="notice danger" role="alert" data-testid="oj-error" data-code={item.code}>
					<p>{errorText(item.code, item.message)}</p>
					{#if onretry && !busy && item === items.at(-1) && canRetryError(item.code)}
						<button type="button" class="retry" data-testid="oj-retry" onclick={onretry}
							>Try again</button
						>
					{/if}
					<details class="agent-details-only">
						<summary>Details for agents</summary>
						<pre>{item.code}: {item.message}</pre>
					</details>
				</div>
			{/if}
			{@const row = replies?.rows.get(index)}
			{#if replies && row}
				<div
					class="reply-buttons"
					role="group"
					aria-label="Next steps"
					data-testid="oj-reply-buttons"
				>
					{#each row as button (button.id)}
						{@const state = replies.states[button.id] ?? OJ_BUTTON_IDLE}
						{@const words = button.work
							? state.status === 'running'
								? 'Checking'
								: null
							: ojButtonStateWords(state)}
						<button
							type="button"
							aria-label={button.work
								? `Check ${button.work.kind === 'duty' ? 'duty' : 'stems job'} ${button.work.id}`
								: undefined}
							class="reply-button status-{state.status}"
							data-button-id={button.id}
							data-button-status={state.status}
							data-has-description={button.description ? 'true' : undefined}
							aria-describedby={button.description && state.status === 'idle'
								? 'oj-reply-description'
								: undefined}
							disabled={!canPressOjButton(button, state)}
							onpointerenter={(event) => {
								if (!button.description) return;
								onhoverdesc?.({
									text: button.description,
									rect: event.currentTarget.getBoundingClientRect()
								});
							}}
							onpointerleave={() => onhoverdesc?.(null)}
							onfocus={(event) => {
								if (!button.description) return;
								onhoverdesc?.({
									text: button.description,
									rect: event.currentTarget.getBoundingClientRect()
								});
							}}
							onblur={() => onhoverdesc?.(null)}
							onclick={() => replies.onpress(button.id)}
							>{button.label}{#if words}<span class="reply-state">{words}</span>{/if}</button
						>
					{/each}
				</div>
			{/if}
			{#each replies?.answers?.get(index) ?? [] as answer (answer.id)}
				<p
					class="work-answer"
					class:tool-error={answer.failed}
					aria-live="polite"
					data-testid="oj-check-answer"
				>
					{answer.message}
				</p>
			{/each}
		{/each}
	{/snippet}

	{#if restoredItemCount > 0 && items.length > 0}
		<section class="history-region" aria-label="Earlier">
			<p class="history-marker">Earlier</p>
			{@render itemRange(0, restoredItemCount)}
		</section>
		{#if items.length > restoredItemCount}
			<p class="history-marker" data-testid="oj-history-now">Now</p>
		{/if}
	{/if}
	{@render itemRange(restoredItemCount, items.length)}

	{#if thinking}
		<p class="thinking">Working</p>
	{/if}
	{#if done === 'turn_cap'}
		<p class="notice">
			Stopped after
			<span class="num" title="Most model rounds one request may take before it stops and asks you"
				>{MAX_TOOL_ROUNDS}</span
			>
			rounds. Say "keep going" to continue.
		</p>
	{/if}
</div>

<style>
	/* OJ3: one row of reply buttons, inside the conversation scroll; its height is set so a press never reflows it. */
	.work-answer {
		margin: 4px 0 0;
		font-size: 0.85em;
		color: var(--sb-muted);
	}
	.reply-buttons {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		min-height: 28px;
	}
	.reply-button {
		min-height: 28px;
		padding: 3px 10px;
		gap: 6px;
	}
	.reply-state {
		color: var(--sb-muted);
		font-size: 0.85em;
	}
	.reply-button.status-failed .reply-state,
	.reply-button.status-gone .reply-state,
	.reply-button.status-confirm .reply-state {
		color: var(--sb-danger);
	}
	.log {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		display: flex;
		flex-direction: column;
		gap: 10px;
		padding: 10px 12px;
	}
	.log > :global(*) {
		animation: enter 180ms ease-out both;
	}
	.history-region {
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
	/* The label stays visible while scrolling earlier words; it cannot leave its region. */
	.history-marker {
		position: sticky;
		top: 0;
		z-index: 1;
		margin: 0;
		padding: 3px 0;
		color: var(--sb-muted);
		background: var(--sb-bg);
		font-size: 0.85em;
		animation: none;
	}
	.history-region {
		animation: none;
	}
	.muted {
		color: var(--sb-muted);
	}
	.intro {
		margin: 0;
	}
	.suggestions {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	.suggestion {
		background: transparent;
		border-color: transparent;
		color: var(--sb-muted);
		justify-content: flex-start;
		text-align: left;
		padding: 4px 6px;
	}
	.suggestion:hover:not(:disabled) {
		background: var(--sb-user-bg);
		color: var(--sb-fg);
	}
	.user {
		margin: 6px 0 0;
		padding: 8px 11px;
		border: 1px solid var(--sb-line);
		border-radius: 6px;
		background: var(--sb-user-bg);
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	.tier {
		align-self: flex-start;
		display: inline-flex;
		gap: 5px;
		font-size: 0.8em;
		color: var(--sb-muted);
		border: 1px solid var(--sb-line);
		border-radius: 99px;
		padding: 0 8px;
		cursor: help;
	}
	.tier b {
		font-weight: 600;
		color: var(--sb-fg);
	}
	.model {
		font-family: ui-monospace, monospace;
		opacity: 0.8;
	}

	/* ----- markdown */
	.md {
		overflow-wrap: anywhere;
	}
	.md :global(:first-child) {
		margin-top: 0;
	}
	.md :global(:last-child) {
		margin-bottom: 0;
	}
	.md :global(p),
	.md :global(ul),
	.md :global(ol),
	.md :global(pre),
	.md :global(blockquote),
	.md :global(table) {
		margin: 0 0 6px;
	}
	.md :global(ul),
	.md :global(ol) {
		padding-left: 20px;
	}
	.md :global(li + li) {
		margin-top: 2px;
	}
	.md :global(h1),
	.md :global(h2),
	.md :global(h3),
	.md :global(h4) {
		font-size: 1.04em;
		margin: 10px 0 4px;
	}
	.md :global(code) {
		font:
			0.92em ui-monospace,
			monospace;
		background: var(--sb-code-bg);
		border-radius: 4px;
		padding: 0 4px;
	}
	.md :global(pre) {
		background: var(--sb-input-bg);
		border: 1px solid var(--sb-line);
		border-radius: 6px;
		padding: 8px 10px;
		overflow-x: auto;
	}
	.md :global(pre code) {
		background: none;
		padding: 0;
	}
	.md :global(a) {
		color: var(--sb-fg);
		text-decoration: underline;
		text-decoration-color: var(--sb-muted);
	}
	.md :global(blockquote) {
		border-left: 2px solid var(--sb-line);
		padding-left: 10px;
		color: var(--sb-muted);
	}
	.md :global(table) {
		border-collapse: collapse;
		font-size: 0.92em;
	}
	.md :global(th),
	.md :global(td) {
		border: 1px solid var(--sb-line);
		padding: 2px 6px;
	}
	.md.streaming > :global(:last-child:not(ul, ol))::after,
	.md.streaming > :global(:is(ul, ol):last-child > li:last-child)::after,
	.thinking::after {
		content: '';
		display: inline-block;
		width: 0.5em;
		height: 1em;
		margin-left: 1px;
		vertical-align: -2px;
		background: var(--sb-fg);
		animation: blink 1s steps(1) infinite;
	}
	.thinking {
		margin: 0;
		color: var(--sb-muted);
	}

	/* ----- tool rows */
	.tool {
		display: flex;
		flex-direction: column;
		gap: 4px;
		border-radius: 6px;
		min-width: 0;
		max-width: 100%;
	}
	.tool-row {
		display: flex;
		align-items: center;
		gap: 6px;
		min-width: 0;
		overflow: hidden;
		background: transparent;
		border-color: transparent;
		color: var(--sb-muted);
		padding: 1px 3px;
		margin-left: -3px;
		width: calc(100% + 6px);
		text-align: left;
		white-space: nowrap;
	}
	.tool-row :global(svg) {
		flex: none;
	}
	.tool-row:hover:not(:disabled) {
		color: var(--sb-fg);
		background: var(--sb-user-bg);
	}
	.chevron {
		transition: transform 120ms;
	}
	.chevron.open {
		transform: rotate(90deg);
	}
	/* OJ visual F2: the sentence shrinks with an ellipsis so the state tag and tick stay
	 * inside the panel; the full sentence is the title, the arguments are in the body. */
	.tool-name {
		flex: 0 1 auto;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		/* Up to two lines before the ellipsis, so "on deck 2" survives a long title at panel width. */
		white-space: normal;
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		color: var(--sb-fg);
	}
	.tool-arg {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.tool-state {
		flex: none;
		font-size: 0.85em;
	}
	.tool-state.preapproved {
		color: var(--sb-muted);
	}
	/* OJ-16244: the last three steps of a reply, in his words: green, then orange, then red titles. */
	.left-3 .tool-name {
		color: #2e9d4f;
	}
	.left-2 .tool-name {
		color: #e08a1e;
	}
	.left-1 .tool-name {
		color: var(--sb-danger, #d23c3c);
	}
	.status-running .tool-name {
		background: linear-gradient(
				90deg,
				var(--sb-fg) 0 40%,
				var(--sb-muted) 50%,
				var(--sb-fg) 60% 100%
			)
			0 / 250% 100%;
		background-clip: text;
		-webkit-background-clip: text;
		color: transparent;
		animation: shimmer 1.2s linear infinite;
	}
	.tick {
		color: var(--sb-muted);
		stroke-width: 2;
		animation: pop 250ms ease-out both;
	}
	.status-held {
		padding: 8px 10px;
		border: 1px solid var(--sb-held-line);
		background: var(--sb-held-bg);
		animation:
			enter 180ms ease-out both,
			pulse 1.6s ease-in-out infinite;
	}
	.status-held .tool-state,
	.tool-reason {
		color: var(--sb-accent);
	}
	.status-failed .tool-state,
	.tool-error {
		color: var(--sb-danger);
	}
	.status-declined .tool-name {
		text-decoration: line-through;
		color: var(--sb-muted);
	}
	.tool-body {
		margin-left: 18px;
		border-left: 1px solid var(--sb-line);
		padding-left: 10px;
	}
	.body-label {
		margin: 3px 0 0;
		font-size: 0.82em;
		color: var(--sb-muted);
	}
	pre {
		margin: 2px 0 0;
		max-height: 12rem;
		overflow: auto;
		font-size: 0.85em;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	.tool-reason,
	.tool-error {
		margin: 0 0 4px 18px;
	}
	.tool-actions {
		display: flex;
		gap: 8px;
		margin-left: 18px;
	}
	kbd {
		font:
			0.82em ui-monospace,
			monospace;
		opacity: 0.7;
		border: 1px solid currentColor;
		border-radius: 4px;
		padding: 0 4px;
	}

	/* ----- notices */
	.notice {
		margin: 0;
		border: 1px solid var(--sb-line);
		border-radius: 6px;
		padding: 8px 11px;
		color: var(--sb-muted);
	}
	.notice p {
		margin: 0;
	}
	.setup-details {
		font-size: 0.85em;
		overflow-wrap: anywhere;
	}
	.setup-details summary {
		cursor: pointer;
	}
	.setup-details p {
		margin-top: 6px;
	}
	.notice.danger {
		color: var(--sb-danger);
		border-color: color-mix(in srgb, var(--sb-danger) 50%, var(--sb-line));
	}
	.notice .retry {
		margin-top: 6px;
	}
	.agent-details-only summary {
		cursor: pointer;
		color: var(--sb-muted);
		font-size: 0.85em;
	}
	.num {
		cursor: help;
		text-decoration: underline dotted;
	}

	@keyframes enter {
		from {
			opacity: 0;
			transform: translateY(6px);
		}
	}
	@keyframes shimmer {
		to {
			background-position: -250% 0;
		}
	}
	@keyframes pop {
		from {
			transform: scale(0.4);
			opacity: 0;
		}
	}
	@keyframes pulse {
		50% {
			box-shadow: 0 0 0 4px var(--sb-held-glow);
		}
	}
	@keyframes blink {
		50% {
			opacity: 0;
		}
	}

	@media (prefers-reduced-motion: reduce) {
		.log,
		.log :global(*),
		.log :global(*)::before,
		.log :global(*)::after {
			animation: none !important;
			transition: none !important;
		}
	}
	.reply-summary {
		margin: 0;
	}
	.reply-full > summary {
		cursor: pointer;
		color: var(--sb-muted);
		font-size: 0.85em;
	}
</style>
