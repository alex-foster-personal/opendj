<script lang="ts">
	/**
	 * B2BDEMO-01/05: "Try a demo". Starts the DEMO partner (a scripted demo DJ inside this
	 * laptop's engine, on simulated Link), then JOINs B2B Link through the same
	 * `link_session` command the panel's JOIN sends, so every real path runs. While it runs
	 * this card says DEMO, what the demo DJ is doing and what is next, and offers Exit demo,
	 * which restores the peer, shouts, role and Link join from before.
	 *
	 * Mounted by the B2B panel owner (`<B2BDemoButton {send} />`). Agents: `opendj b2b_demo`
	 * or the `b2b_demo_*` MCP tools.
	 */
	import { onDestroy } from 'svelte';
	import { ApiError } from '$lib/api/rb-http';
	import { b2bDemo, startB2bDemo, stopB2bDemo, watchB2bDemo } from '$lib/rb/link/b2b-demo.svelte';
	import type { LinkPanelCommand } from './link-commands';
	import { demoConflictLines, type ActiveThings } from './link-tabs';

	// B2BDEMO-06: `active` is the page's view of what is live (Link join, partner, session); the
	// engine's 409 `live_session` names it too, and either opens the "Leave and start demo" modal.
	let {
		send,
		active: activeNow = null
	}: { send: (command: LinkPanelCommand) => unknown; active?: ActiveThings | null } = $props();
	let conflict = $state<string[] | null>(null);

	const unwatch = watchB2bDemo();
	onDestroy(unwatch);

	let busy = $state(false);
	let errorText = $state<string | null>(null);
	let note = $state<string | null>(null);
	const status = $derived(b2bDemo.status);
	const active = $derived(status?.active === true);
	const nextIn = $derived(
		status?.next && status.script_s !== undefined && status.speed
			? Math.max(0, (status.next.at_s ?? 0) - status.script_s) / status.speed
			: null
	);

	function describe(err: unknown): string {
		if (err instanceof ApiError) return err.message;
		return err instanceof Error ? err.message : String(err);
	}

	async function run(action: () => Promise<void>): Promise<void> {
		busy = true;
		errorText = null;
		try {
			await action();
		} catch (err) {
			errorText = describe(err);
		} finally {
			busy = false;
		}
	}

	function activeFromError(err: unknown): ActiveThings | null {
		if (!(err instanceof ApiError) || err.code !== 'live_session') return null;
		const detail = (err.body as { detail?: { active?: ActiveThings } } | null)?.detail;
		return (
			detail?.active ?? { link_joined: true, link_peers: 0, paired_with: null, session_with: null }
		);
	}

	async function startDemo(leaveActive: boolean): Promise<void> {
		await startB2bDemo(undefined, leaveActive);
		// The real JOIN: the engine dials the demo's virtual Link while the demo runs.
		await send({ type: 'link_session', enabled: true });
	}

	const start = () =>
		run(async () => {
			note = null;
			const pageLines = activeNow === null ? [] : demoConflictLines(activeNow);
			if (pageLines.length > 0) {
				conflict = pageLines;
				return;
			}
			try {
				await startDemo(false);
			} catch (err) {
				const engineActive = activeFromError(err);
				if (engineActive === null) throw err;
				const lines = demoConflictLines(engineActive);
				conflict = lines.length > 0 ? lines : ['Link joined with another app'];
			}
		});

	const leaveAndStart = () =>
		run(async () => {
			conflict = null;
			await startDemo(true);
			note = 'Demo started: Exit demo puts back what was active.';
		});

	const stop = () =>
		run(async () => {
			const stopped = await stopB2bDemo();
			if (stopped.restored && !stopped.restored.link_joined)
				await send({ type: 'link_session', enabled: false });
			note = stopped.restore_error ?? 'Demo over: your own setup is back.';
		});
</script>

<div class="b2b-demo" data-testid="b2b-demo" data-demo-active={active}>
	{#if active && status}
		<div class="row">
			<span
				class="demo-tag"
				title="Everything from the other laptop right now is the scripted DEMO partner inside this laptop, not a real DJ."
				>DEMO</span
			>
			<span class="who">{status.machine}</span>
			<button
				type="button"
				class="rb-lit-button lit"
				data-testid="b2b-demo-stop"
				disabled={busy}
				title="Stop the demo and put back your peer, shouts, role and Link as they were"
				onclick={stop}>Exit demo</button
			>
		</div>
		<p class="line" data-testid="b2b-demo-now" title="What the demo DJ is doing now">
			{status.finished ? (status.summary ?? 'Demo over.') : (status.now?.detail ?? '')}
		</p>
		{#if status.next && nextIn !== null}
			<p class="line dim" title="The next step of the demo script and how many seconds until it">
				Next in <span title="Seconds until the next demo step (at this demo's speed)"
					>{nextIn.toFixed(0)} s</span
				>: {status.next.detail}
			</p>
		{/if}
		<p class="line dim" title={status.link_note ?? ''}>
			Link is simulated on this laptop for the demo; no Link apps on the network see it.
		</p>
	{:else}
		<button
			type="button"
			class="rb-lit-button"
			data-testid="b2b-demo-start"
			disabled={busy}
			title="Play a 2 minute B2B against a scripted DEMO partner on this laptop: its decks in the PEER row, shouts, turns and one connection drop. Nobody else needed."
			onclick={start}>Try a demo</button
		>
	{/if}
	{#if conflict !== null}
		<div class="scrim" role="presentation">
			<div
				class="modal"
				role="alertdialog"
				aria-modal="true"
				aria-labelledby="b2b-demo-clash-title"
				data-testid="b2b-demo-conflict"
			>
				<p class="m-title" id="b2b-demo-clash-title">Leave what is active to start the demo?</p>
				<ul class="m-list">
					{#each conflict as line (line)}<li data-testid="b2b-demo-conflict-item">{line}</li>{/each}
				</ul>
				<p class="line dim">
					The demo leaves these in this order, then starts. Exit demo puts them back exactly.
				</p>
				<div class="row m-actions">
					<!-- svelte-ignore a11y_autofocus -->
					<button
						type="button"
						class="rb-lit-button"
						autofocus
						data-testid="b2b-demo-conflict-cancel"
						title="Keep everything as it is; no demo"
						onclick={() => (conflict = null)}>Cancel</button
					>
					<button
						type="button"
						class="rb-lit-button lit"
						disabled={busy}
						data-testid="b2b-demo-conflict-leave"
						title="Disconnect the B2B session and Link (a pairing is kept, not forgotten), then start the demo"
						onclick={leaveAndStart}>Leave and start demo</button
					>
				</div>
			</div>
		</div>
	{/if}
	{#if note}<p class="line dim" data-testid="b2b-demo-note">{note}</p>{/if}
	{#if errorText}<p class="line err" role="alert" data-testid="b2b-demo-error">{errorText}</p>{/if}
</div>

<style>
	.b2b-demo {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		color: var(--rb-text);
	}
	.row {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	.demo-tag {
		padding: 1px 5px;
		border: 1px solid var(--rb-link-warn);
		border-radius: 3px;
		color: var(--rb-link-warn);
		font-weight: 700;
		letter-spacing: 0.06em;
	}
	.who {
		flex: 1;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.line {
		margin: 0;
		line-height: 1.3;
	}
	.dim {
		color: var(--rb-text-dim);
	}
	.scrim {
		position: fixed;
		inset: 0;
		z-index: 80;
		display: grid;
		place-items: center;
		background: color-mix(in srgb, var(--rb-bg) 60%, transparent);
	}
	.modal {
		width: min(320px, calc(100vw - 32px));
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding: 12px;
		background: var(--rb-panel);
		border: 1px solid var(--rb-link-warn);
		border-radius: 4px;
	}
	.m-title {
		margin: 0;
		font-size: var(--rb-fs-browser);
		font-weight: 700;
	}
	.m-list {
		margin: 0;
		padding-left: 16px;
		line-height: 1.4;
	}
	.m-actions {
		justify-content: flex-end;
	}
	.err {
		color: var(--rb-text);
		border-left: 2px solid var(--rb-link-bad);
		padding-left: 4px;
	}
</style>
